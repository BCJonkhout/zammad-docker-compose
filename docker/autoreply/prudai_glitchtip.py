#!/usr/bin/env python3
"""Eén opschoner en verzender voor GlitchTip (errors.prudai.com) buiten de grote producten.

Canonieke versie: Prudai/vps-utils `lib/prudai_glitchtip.py`. De kopieën in de kleine
Python-diensten (enrichment, log-drain, zammad-autoreply, mailroute) zijn byte-gelijk;
wijzig hier en kopieer, nooit daar.

Twee ingangen, dezelfde opschoning (`schoon`):
- `init_sdk(dienst)` + `rapporteer(fout, plek)`: sentry_sdk in een dienst (SENTRY_DSN,
  SENTRY_ENVIRONMENT, GIT_SHA);
- `meld(...)` / `meld_uitvoer(...)`: alleen stdlib, voor crons en host-scripts.

De foutTEKST blijft behouden (Beau 07-12-2026); wat klantdata kan zijn wordt gemaskeerd:
e-mail, tokens, bedragen, IBAN, lange cijferreeksen, bestandsnamen van documenten,
waarden tussen aanhalingstekens die geen technische naam zijn, en reeksen
hoofdletterwoorden, initialen met achternaam, bedrijfsnamen en onbekende domeinen.
Grens: patronen vangen geen losse achternaam zonder aanwijzing ("Pietersen niet
gevonden"). Verzenden mag een aanroeper nooit laten falen.

CLI: prudai_glitchtip.py cron --naam N --rc C --uitvoer BESTAND [--script PAD]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

LIMIET = 2000
LIVE_MAP = Path("/root/bin")
DSN_BESTAND = "/root/glitchtip/dsns.env"

_TECHNISCH = {
    "Internal", "Server", "Error", "Bad", "Gateway", "Request", "Not", "Found", "Service",
    "Unavailable", "Connection", "Refused", "Reset", "Unauthorized", "Forbidden", "Timeout",
    "Time", "Out", "Traceback", "File", "Too", "Many", "Requests", "Method", "Allowed",
    "Conflict", "Payload", "Large", "No", "Such", "Or", "Directory", "Permission", "Denied",
    "Read", "Only", "System", "Broken", "Pipe", "Name", "Resolution", "Temporary", "Failure",
    "Docker", "Compose", "Python", "OpenBao", "GlitchTip", "Microsoft", "Graph", "Slack",
    "Cloudflare", "Hetzner", "Vercel", "Zammad", "Keycloak", "Twenty", "Postgres", "Redis",
    "Prudai", "Client", "Unprocessable", "Entity", "Content", "Unsupported", "Media", "Type", "Moved", "Permanently", "Moneybird", "Stripe", "SendGrid", "Lettermint", "Vertex", "Google", "Exact",
}
_NAAMWOORD = r"[A-ZÀ-Þ][a-zß-ÿ]+(?:-[A-ZÀ-Þ][a-zß-ÿ]+)?"
_TUSSEN = r"(?:(?:van|de|der|den|ten|ter|te|en|&)\s+){0,3}"
_NAAM = re.compile(rf"\b{_NAAMWOORD}(?:[ \t]+{_TUSSEN}{_NAAMWOORD})+\b")
_TECHWAARDE = re.compile(r"[a-z0-9_.:\-]{1,48}|[A-Z0-9_]{1,48}")

# Hosts die geen klant verraden; elk ander domein in een URL of los in de tekst wordt gemaskeerd.
_BEKENDE_HOSTS = re.compile(
    r"(?:^|\.)(?:prudai\.(?:com|nl)|googleapis\.com|google\.com|microsoft\.com|microsoftonline\.com|exactonline\.nl|"
    r"loket\.nl|github\.com|githubusercontent\.com|slack\.com|stripe\.com|sendgrid\.(?:com|net)|lettermint\.co|"
    r"hetzner\.(?:com|cloud)|your-objectstorage\.com|vercel\.(?:com|app)|transip\.nl|moneybird\.com|kvk\.nl|tavily\.com|"
    r"overheid\.nl|rechtspraak\.nl|europa\.eu|pypi\.org|npmjs\.org|docker\.io|ubuntu\.com|debian\.org|pydantic\.dev|anthropic\.com|openai\.com|azure\.com|"
    r"cloudflare\.com|amazonaws\.com|login\.windows\.net|mollie\.com|office\.com|office365\.com|mistral\.ai)$", re.I)
_URL = re.compile(r"\b([a-z][a-z0-9+.\-]*://)([^/\s\"'<>?#]+)([^\s\"'<>]*)", re.I)
_KAAL_DOMEIN = re.compile(r"(?<![\w@/.\-\]])(?:[a-z0-9\-]+\.)+(?:nl|be|de|eu|com|org|net|io|law|legal)(?![\w\-/]|\.\w)", re.I)
_DUIZEND = re.compile(r"(?<![\w.:\-])\d{1,3}(?:\.\d{3})+(?:,\d+)?(?![\w\-]|\.\d)")


def _url(m: re.Match[str]) -> str:
    host = m.group(2).rsplit("@", 1)[-1].split(":")[0]
    if "." not in host or re.fullmatch(r"[\d.]+", host) or _BEKENDE_HOSTS.search(host):
        return m.group(0)
    return f"{m.group(1)}[domein]/[pad]"


# Een naam gaat er in zijn geheel uit, inclusief tussenvoegsels en volgende hoofdletterwoorden.
_TV = r"(?:(?:van|de|der|den|ten|ter|te|en|&)[ \t]+){0,3}"
_DEEL = r"[A-ZÀ-Þ][a-zß-ÿ'\-]+"
_VOLNAAM = rf"{_TV}{_DEEL}(?:[ \t]+{_TV}{_DEEL})*"
# Namen die op een geheim lijken maar het niet zijn.
_ONGEHEIM = re.compile(r"(?:passed|bypass|(?:primary|sort|foreign|partition)_?key)$", re.I)
_IPV4 = re.compile(r"(?<![\w.\-])(?:\d{1,3}\.){3}\d{1,3}(?![\w\-]|\.\d)")


def _sleutel(m: re.Match[str]) -> str:
    naam = m.group(1)[:-1]
    telling = re.fullmatch(r"\d+(?:\.\d+)?", m.group(2)) and not re.search(r"secret|passw|pwd|credential|pass$", naam, re.I)
    return m.group(0) if telling or _ONGEHEIM.search(naam) else f"{m.group(1)}[geheim]"


def _aanspreking(m: re.Match[str]) -> str:
    woorden = re.findall(_DEEL, m.group(2))
    return m.group(0) if all(w in _TECHNISCH for w in woorden) else f"{m.group(1)}[naam]"


def _ip(m: re.Match[str]) -> str:
    """Publieke adressen kunnen van een bezoeker zijn; eigen netten blijven leesbaar."""
    try:
        return "[ip]" if ipaddress.ip_address(m.group(0)).is_global else m.group(0)
    except ValueError:  # stille-catch: ok — geen geldig IP-adres: tekst blijft staan
        return m.group(0)


_MASKERS: list[tuple[re.Pattern[str], object]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "[sleutel]"),
    (re.compile(r"\b([A-Za-z0-9_.\-]*(?:secret|key|passw(?:or)?d|pass|token|pwd|credential)[A-Za-z0-9_.\-]*=)(?!\[)"
                r"[\"']?([^\s\"',;&}]+)[\"']?", re.I), _sleutel),
    (re.compile(r"\b((?:set-)?cookie[\"']?[ \t]*:[ \t]*)(?!\[)(?=[^\n]*=)[^\n]+", re.I), r"\1[geheim]"),
    (re.compile(r"((?:^|\s)(?:-u|--user)\s+[^\s:]+:)\S+"), r"\1[geheim]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}|\bAIza[A-Za-z0-9_\-]{10,}|\bAKIA[0-9A-Z]{12,}"), "[token]"),
    (re.compile(r"(Key \([^)\n]*\)=\()[^\n]*?\)(?=\s|$|\.)"), r"\1[waarde])"),
    (re.compile(r"(Failing row contains \()[^\n]*"), r"\1[waarde])"),
    (re.compile(r"(/(?:orgs?|organi[sz]ations?|dossiers?|klanten|clients?|cases?|zaken|tenants?|uploads|documents?|documenten)/)"
                r"(?<!api\.cloudflare\.com/client/)[^\s\"']+", re.I), r"\1[pad]"),
    (re.compile(r"\b(?:[A-ZÀ-Þ][\w'&.\-]*[ \t]+(?:(?:van|de|der|den|en|&)[ \t]+)*){1,6}"
                r"(?:B\.V\.|BV\b|N\.V\.|NV\b|V\.O\.F\.|VOF\b|HOLDING\b|Holding\b)(?:[ \t]+(?:B\.V\.|BV\b))?"), "[bedrijf]"),
    (re.compile(r"(?:\b(?:mr|dhr|mevr|mw|drs|ir|dr|prof)\.?[ \t]+)?\b(?:[A-Z]\.[ \t]?){1,4}[ \t]?"
                + _VOLNAAM), "[naam]"),
    (re.compile(r"\b((?:[Cc]li[eë]nt|[Kk]lant|[Rr]elatie|[Pp]ati[eë]nt|[Dd]hr\.?|[Mm]evr\.?|[Dd]e heer|[Mm]evrouw)[ \t]+)"
                rf"({_VOLNAAM})"), _aanspreking),
    (re.compile(r"-?\b\d[\d.]*(?:,\d+)?[ \t]*(?:euro|eur)\b", re.I), "[bedrag]"),
    (re.compile(r"\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=\-]{8,}", re.I), r"\1 [token]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*"), "[token]"),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]+|\bSG\.[A-Za-z0-9_\-.]+|\bya29\.[A-Za-z0-9_\-.]+"
                r"|\bhv[sb]\.[A-Za-z0-9_\-]+|\bxox[abprs]-[A-Za-z0-9\-]+|\bgh[pousr]_[A-Za-z0-9]+"), "[token]"),
    (re.compile(r"((?:pass(?:word|wd)?|secret|token|api[_-]?key|client[_-]?secret|authorization|cookie)"
                r"[\"']?\s*[=:]\s*)(?!\[)[\"']?[^\s\"',;&}]+[\"']?", re.I), r"\1[geheim]"),
    (re.compile(r"([a-z][a-z0-9+.\-]*://)[^/\s:@]+:[^/\s@]+@", re.I), r"\1[geheim]@"),
    (re.compile(r"(https?://[^\s?#\"'<>]+)[?#][^\s\"'<>)]*"), r"\1?[query]"),
    (re.compile(r"[A-Z0-9._%+\-]+(?:@|%40)[A-Z0-9.\-]+\.[A-Z]{2,}", re.I), "[email]"),
    (re.compile(r"\b[A-Z]{2}\d{2}[ ]?[A-Z]{4}[ ]?(?:\d[ ]?){7,}\d\b"), "[iban]"),
    (re.compile(r"(?:€|\bEUR\b)\s?-?\d[\d.,]*|-?\b\d{1,3}(?:\.\d{3})*,\d{2}\b"), "[bedrag]"),
    (re.compile(r"[^\s\"'/\\]+(?:[ ][^\s\"'/\\]+){0,6}\.(?:pdf|docx?|xlsx?|pptx?|eml|msg|rtf|odt|csv|zip|jpe?g|png|m4a|webm|vtt)\b", re.I), "[bestand]"),
]
_LANG_GEHEIM = re.compile(r"\b[A-Za-z0-9_+/=]{28,}\b")
_CIJFERS = re.compile(r"(?<![\w.\-:/])\+?\d[\d \-]{5,}\d(?![\w.\-:/])")
_QUOTED = re.compile(r"(?<![A-Za-z])([\"'])((?:(?!\1)[^\n]){1,400})\1(?![A-Za-z])")


# Zo citeert httpx: status en adres. Het adres is dan al door de URL-maskers gegaan.
_STATUS_OF_URL = re.compile(r"[1-5]\d\d (?:Bad|Not|Internal|Service|Gateway|Unauthorized|Forbidden|Conflict|Too|Method|"
                            r"Request|Unprocessable|Unsupported|Moved|Payment|Payload|Precondition|Gone)[A-Za-z \-]{0,30}|https?://[^\s?#&]+(?:\?\[query\])?")


def _quoted(m: re.Match[str]) -> str:
    waarde = m.group(2)
    if _TECHWAARDE.fullmatch(waarde) or _STATUS_OF_URL.fullmatch(waarde):
        return m.group(0)
    return f"{m.group(1)}…{m.group(1)}"


def _naam(m: re.Match[str]) -> str:
    woorden = re.findall(_NAAMWOORD, m.group(0))
    return m.group(0) if all(w in _TECHNISCH for w in woorden) else "[naam]"


_ANTWOORD = re.compile(r"\b((?:HTTP|status(?: code)?)\s+\d{3})\s*:\s*(?=[\{\[<])(.*)", re.I | re.S)
_CODEVELD = re.compile(r"\"(?:code|type|status|error_code|errorCode)\"\s*:\s*\"?([A-Za-z0-9_.\-]{1,60})")


def _antwoord(m: re.Match[str]) -> str:
    """Een antwoordbody van een API kan klantinhoud bevatten: alleen status en foutcodes blijven."""
    codes = " ".join(dict.fromkeys(_CODEVELD.findall(m.group(2))))
    return f"{m.group(1)}: [antwoordbody{' ' + codes if codes else ''}]"


def schoon(tekst: object, limiet: int = LIMIET) -> str:
    """Foutmelding behouden, klantdata en geheimen eruit. Eerst maskeren, dan afkappen."""
    s = _ANTWOORD.sub(_antwoord, str(tekst)[: limiet * 3])
    for patroon, vervanging in _MASKERS:
        s = patroon.sub(vervanging, s)
    s = _URL.sub(_url, s)
    s = _KAAL_DOMEIN.sub(lambda m: m.group(0) if _BEKENDE_HOSTS.search(m.group(0)) else "[domein]", s)
    s = _DUIZEND.sub(lambda m: m.group(0) if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", m.group(0)) else "[bedrag]", s)
    s = _IPV4.sub(_ip, s)
    s = _LANG_GEHEIM.sub(
        lambda m: "[token]" if re.search(r"\d", m.group(0)) and re.search(r"[A-Za-z]", m.group(0)) else m.group(0), s)
    s = _QUOTED.sub(_quoted, s)
    s = _CIJFERS.sub(lambda m: m.group(0) if re.match(r"\d{4}-\d\d-\d\d", m.group(0)) else "[nummer]", s)
    s = _NAAM.sub(_naam, s)
    return s[:limiet]


# --- sentry_sdk in diensten ------------------------------------------------------------

def before_send(event, hint=None):
    for waarde in ((event.get("exception") or {}).get("values") or []):
        if waarde.get("value"):
            waarde["value"] = schoon(waarde["value"])
        for frame in ((waarde.get("stacktrace") or {}).get("frames") or []):
            frame.pop("vars", None)
    for sleutel in ("logentry",):
        blok = event.get(sleutel)
        if isinstance(blok, dict):
            if blok.get("params") and blok.get("message"):
                try:
                    params = blok["params"]
                    blok["message"] = blok["message"] % (params if isinstance(params, dict) else tuple(params))
                except (TypeError, ValueError, KeyError):  # stille-catch: ok — niet te formatteren: het ruwe logbericht blijft staan
                    pass
            blok.pop("params", None)
            for k in ("message", "formatted"):
                if blok.get(k):
                    blok[k] = schoon(blok[k])
    if event.get("message"):
        event["message"] = schoon(event["message"])
    verzoek = event.get("request")
    if isinstance(verzoek, dict):
        url = str(verzoek.get("url") or "").split("?")[0].split("#")[0]
        event["request"] = {"method": verzoek.get("method"), "url": schoon(url, 300)}
    for sleutel in ("extra", "breadcrumbs", "user"):
        event.pop(sleutel, None)
    return event


def init_sdk(dienst: str, **opties) -> bool:
    """sentry_sdk starten. Zonder SENTRY_DSN: uit, en dat staat letterlijk in het log."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        print(f"{dienst}: GlitchTip uit (geen SENTRY_DSN)", file=sys.stderr, flush=True)
        return False
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn,
            environment=os.environ.get("SENTRY_ENVIRONMENT") or "production",
            release=f"{dienst}@{os.environ.get('GIT_SHA') or 'onbekend'}",
            before_send=before_send,
            include_local_variables=False,
            send_default_pii=False,
            max_request_body_size="never",
            max_breadcrumbs=0,
            traces_sample_rate=0.0,
            **opties,
        )
    except Exception as e:  # rapportage mag de dienst nooit tegenhouden; stille-catch: ok — melden zelf niet te starten; reden op stderr
        print(f"{dienst}: GlitchTip niet gestart: {type(e).__name__}: {schoon(e, 300)}", file=sys.stderr, flush=True)
        return False
    return True


def rapporteer(fout: BaseException, plek: str) -> None:
    """In een except die bewust doorgaat: de fout toch naar GlitchTip, één issue per plek en klasse."""
    try:
        import sentry_sdk
    except ImportError:
        return
    try:
        with sentry_sdk.new_scope() as scope:
            scope.fingerprint = [plek, type(fout).__name__]
            scope.set_tag("plek", plek)
            sentry_sdk.capture_exception(fout)
    except Exception as e:  # rapporteren mag het vangnet eromheen nooit breken; stille-catch: ok — melden zelf mislukt; reden op stderr
        print(f"glitchtip: {plek} niet gemeld: {type(e).__name__}", file=sys.stderr, flush=True)


# --- stdlib-verzender voor host-scripts ------------------------------------------------

def dsn_voor(sleutel: str = "HOST_CRONS_SENTRY_DSN") -> str:
    """DSN uit de omgeving of het register. Een kopie buiten /root/bin (worktree, test,
    CI) leest het register alleen als GLITCHTIP_DSN_FILE bewust is gezet."""
    if os.environ.get("GLITCHTIP_UIT"):
        return ""
    if os.environ.get(sleutel):
        return os.environ[sleutel]
    pad = os.environ.get("GLITCHTIP_DSN_FILE")
    if not pad:
        if Path(__file__).resolve().parent.parent != LIVE_MAP:
            return ""
        pad = DSN_BESTAND
    try:
        for regel in Path(pad).read_text().splitlines():
            naam, sep, waarde = regel.strip().partition("=")
            if sep and naam == sleutel:
                return waarde.strip().strip("\"'")
    except (OSError, UnicodeError) as e:  # stille-catch: ok — reden op stderr; zonder DSN valt er niets te melden
        print(f"glitchtip: DSN-bestand niet leesbaar: {type(e).__name__}", file=sys.stderr, flush=True)
    return ""


def git_sha(map_: str | Path | None = None) -> str:
    try:
        r = subprocess.run(
            ["git", "-C", str(map_ or Path(__file__).resolve().parent), "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False)
        return r.stdout.strip() or "onbekend"
    except (OSError, subprocess.TimeoutExpired):  # stille-catch: ok — geen git: release wordt 'onbekend'
        return "onbekend"


def klasse_uit(soort: str, tekst: str) -> str:
    """Stabiele sleutel per foutklasse: cijfers, id's en maskers genormaliseerd."""
    eerste = next((r.strip() for r in tekst.splitlines() if r.strip()), "")
    eerste = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "ID", eerste, flags=re.I)
    eerste = re.sub(r"\b[0-9a-f]{7,}\b|\d+", "N", eerste)
    return f"{soort}:{eerste[:100]}"


def meld(dsn: str, *, dienst: str, soort: str, tekst: str, release: str, frames: list[dict] | None = None,
         fingerprint: list[str] | None = None, level: str = "error", environment: str = "production",
         tags: dict[str, str] | None = None, platform: str = "python", timeout: float = 4.0) -> str | None:
    """Eén event naar GlitchTip. Geeft het event-id terug, of None met de reden op stderr."""
    if not dsn:
        return None
    try:
        u = urllib.parse.urlsplit(dsn)
        basis = f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")
        project = u.path.strip("/")
        veilig = schoon(tekst)
        eid = uuid.uuid4().hex
        event = {
            "event_id": eid,
            "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "platform": platform,
            "level": level,
            "logger": dienst,
            "release": release,
            "environment": environment,
            "server_name": socket.gethostname(),
            "fingerprint": fingerprint or [dienst, klasse_uit(soort, veilig)],
            "tags": {"dienst": dienst, **(tags or {})},
            "exception": {"values": [{
                "type": soort[:120], "value": veilig,
                "stacktrace": {"frames": frames or [{"filename": dienst, "function": dienst, "in_app": True}]},
            }]},
        }
        req = urllib.request.Request(
            f"{basis}/api/{project}/store/", data=json.dumps(event).encode(),
            headers={"Content-Type": "application/json",
                     "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_key={u.username}, sentry_client=prudai-host/1"})
        with urllib.request.urlopen(req, timeout=timeout) as antwoord:
            antwoord.read()
        return eid
    except Exception as e:  # melden mag de job nooit laten falen; de reden blijft zichtbaar; stille-catch: ok — melden zelf mislukt; reden op stderr
        print(f"glitchtip: event van {dienst} niet bezorgd: {type(e).__name__}: {schoon(e, 200)}",
              file=sys.stderr, flush=True)
        return None


_PY_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)')
_JS_FRAME = re.compile(r"^\s*at (?:(\S+) \()?((?:file://)?/[^\s():]+):(\d+):(\d+)\)?")
_PY_SLOT = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit|Warning)|KeyError|StopIteration)(?::\s*(.*))?$")
_FOUTREGEL = re.compile(r"error|exception|fout|fail|mislukt|fatal|denied|refused|timeout|timed out|niet |kan geen|"
                        r"no such|not found|unauthori|forbidden|traceback|geweigerd|ontbreekt|❌", re.I)


def ontleed_uitvoer(uitvoer: str, rc: int) -> tuple[str, str, list[dict]]:
    """(soort, tekst, frames) uit de uitvoer van een mislukt commando."""
    regels = [r.rstrip() for r in uitvoer.splitlines() if r.strip()][-200:]
    frames: list[dict] = []
    for r in regels:
        if m := _PY_FRAME.match(r):
            frames.append({"filename": m[1], "lineno": int(m[2]), "function": m[3], "in_app": True})
        elif m := _JS_FRAME.match(r):
            frames.append({"filename": m[2], "lineno": int(m[3]), "colno": int(m[4]),
                           "function": m[1] or "?", "in_app": "node_modules" not in m[2]})
    for r in reversed(regels):
        if m := _PY_SLOT.match(r.strip()):
            return m[1], m[2] or m[1], frames[-30:]
    fout = [r for r in regels if _FOUTREGEL.search(r) and not _PY_FRAME.match(r)]
    gekozen = (fout or regels)[-8:]
    tekst = "\n".join(gekozen) if gekozen else f"geen uitvoer; exitcode {rc}"
    return f"exit-{rc}", tekst, frames[-30:]


def schoon_regels(tekst: str) -> str:
    """Meerregelige uitvoer regel voor regel opschonen, zonder af te kappen."""
    sleutelblok, vervanging = _MASKERS[0]
    return "\n".join(schoon(r, 1000) for r in sleutelblok.sub(vervanging, tekst).splitlines())


def foutregels(uitvoer: str, rc: int, limiet: int = 500) -> str:
    """Opgeschoonde fouttekst voor in een alarm: bewust kort, hooguit de laatste drie foutregels."""
    soort, tekst, _ = ontleed_uitvoer(uitvoer, rc)
    tekst = "\n".join(tekst.splitlines()[-3:])
    return schoon(tekst if soort.startswith("exit-") else f"{soort}: {tekst}", limiet)


def meld_uitvoer(naam: str, rc: int, uitvoer: str, script: str = "") -> str | None:
    """Een mislukte cron/job met de fouttekst en (als die er is) de stack naar host-crons."""
    dsn = dsn_voor()
    if not dsn:
        return None
    soort, tekst, frames = ontleed_uitvoer(uitvoer, rc)
    if not frames:
        frames = [{"filename": script or naam, "function": naam, "in_app": True}]
    return meld(dsn, dienst=naam, soort=soort, tekst=tekst, frames=frames,
                release=f"vps-utils@{git_sha()}", tags={"exit_code": str(rc)})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Meld een mislukte cron aan GlitchTip (host-crons).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cron")
    c.add_argument("--naam", required=True)
    c.add_argument("--rc", type=int, required=True)
    c.add_argument("--uitvoer", required=True, type=Path)
    c.add_argument("--script", default="")
    sub.add_parser("schoon", help="stdin opgeschoond naar stdout")
    a = ap.parse_args(argv)
    if a.cmd == "schoon":
        print(schoon_regels(sys.stdin.buffer.read().decode("utf-8", "replace")))
        return 0
    try:
        uitvoer = a.uitvoer.read_bytes()[-200_000:].decode("utf-8", "replace")
    except OSError as e:  # stille-catch: ok — reden komt als tekst in het event zelf
        uitvoer = f"uitvoer niet leesbaar: {e}"
    eid = meld_uitvoer(a.naam, a.rc, uitvoer, a.script)
    if eid:
        print(f"glitchtip: event {eid}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
