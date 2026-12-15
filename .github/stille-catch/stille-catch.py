#!/usr/bin/env python3
"""stille-catch — nieuwe catch/except-blokken die een fout niet melden (alleen op de diff).

Beau 07-12-2026: "Je moet WEL de tekst bewaren van foutmeldingen, deze horen gewoon in glitchtip te komen";
Beau 08-12-2026: GlitchTip "weer een integraal onderdeel van hoe we werken", in alle repo's, frontend én
backend. Een regel in een document dwingt niets af; dit script doet dat wel. Eén engine, drie plekken:
  - `audit-lint` (regel `silent-catch`), dus elke /skeptic-audit;
  - CI per repo (`.github/workflows/stille-catch.yml` + een letterlijke kopie van dit bestand);
  - los: `stille-catch --base origin/main`, of `--alles` voor een telling van de bestaande code.

Een blok MELDT als het een van deze dingen doet: opnieuw gooien (`throw`/`raise`, `reject(…)`,
`next(err)`, `cb(err)`), een capture*/report*Error-aanroep naar GlitchTip, in Python `logger.error|
exception|critical` (sentry_sdk stuurt die door), in repo's waar de logger doorstuurt `logger.error`
(zie LOGGER_REPOS), of het proces met een foutcode afbreken. `console.error`, `logger.warn`, een toast of
een status `failed` melden NIET.

Bewuste terugval (verwachte situatie, geen fout)? Zet in of vlak boven het blok, met reden:
    // stille-catch: ok — ongeldige URL is gewone gebruikersinvoer
    # stille-catch: ok — cache-miss, we rekenen opnieuw
Zonder reden van minstens 10 tekens telt de markering niet.

Exit 0 = niets gevonden, 1 = minstens één stil blok, 2 = gebruiks- of gitfout. Alleen stdlib.
Bron: Prudai/vps-utils `stille-catch`. Kopieën in repo's niet ter plekke aanpassen maar verversen met
`stille-catch --vendor <repo>`.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys

RULE_ID = "silent-catch"
MESSAGE = ("catch/except meldt de fout niet aan GlitchTip: gooi opnieuw, roep captureException/report*Error aan, "
           "of markeer 'stille-catch: ok — <reden>'")
JS_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
SKIP_RE = re.compile(
    r"(\.(test|spec|stories)\.[cm]?[jt]sx?$)|(\.test\.py$)|((^|/)test_[^/]*\.py$)|(_test\.py$)|((^|/)conftest\.py$)"
    r"|((^|/)(__tests__|__mocks__|tests?|e2e|fixtures|node_modules|dist|build|\.next|vendor|\.yarn|__generated__"
    r"|generated|generated-[a-z-]+|\.github/stille-catch)/)|(-proef\.[cm]?[jt]s$)|(\.gen\.[jt]sx?$)|(\.d\.ts$)|(\.min\.[cm]?js$)"
)
# Repo's (naam van origin) waarvan de eigen logger.error naar GlitchTip doorstuurt (gemeten in de logger-code).
LOGGER_REPOS = {"platform-backend", "twenty-crm"}
OK_RE = re.compile(r"(?:stille-catch:\s*ok|audit-lint:\s*ignore\s+silent-catch)\b[\s:—–-]*(.*)")
JS_REPORTS = re.compile(
    r"\bthrow\b"
    r"|\breject\s*\("
    r"|\b(?:capture|report|notify)(?:Exception|Exceptions|Message|Event|RequestError)\s*\("
    r"|\b(?:capture|report|notify)\w*(?:Error|Errors|Exception|Failure|Failures)\w*\s*(?:\?\.)?\("
    r"|\b(?:next|done|callback|cb)\s*\(\s*(?:err|error|e|ex|cause)\b"
    r"|\bcontroller\.error\s*\("
    r"|\bprocess\.exit\s*\(\s*[1-9]"
    r"|\bprocess\.exitCode\s*=\s*[1-9]"
)
# platform-backend: een MCP-tool die een isError-resultaat teruggeeft wordt gemeld door wrapToolWithSentry.
PB_MCP_REPORTS = re.compile(r"\bisError\s*:\s*true\b|\bbuild\w*Error\w*\s*\(")
# Een fout in de melder zelf mag niet bij de aanroeper komen: catch rond/achter een Sentry-aanroep.
JS_REPORTER = re.compile(r"\bcapture(?:Exception|Message)\s*\(")
# Terugval die geen fout verbergt: de body lezen voor een foutmelding, of ongeldige invoer van de aanroeper (→ 400).
JS_BENIGN = re.compile(r"(?:\.text\(\)|\b(?:req|request|c\.req)\.json\(\))\s*$")
JS_LOGGER = re.compile(r"\blog(?:ger|Service)?\s*(?:\?\.|\.)\s*(?:error|fatal)\s*\(|\bemitStructuredLog\s*\(\s*['\"](?:error|fatal)['\"]")
PY_REPORT_NAME = re.compile(r"^(?:capture_(?:exception|message|event)|(?:report|capture)_\w*(?:error|failure|exception)\w*)$")
PY_LOG_METHODS = {"error", "exception", "critical", "fatal"}
# Host-crons: een foutcode als returnwaarde gaat via alert-on-fail naar alarm en GlitchTip.
EXITCODE_REPOS = {"vps-utils"}
SHEBANG_RE = re.compile(r"^#!.*\b(python[0-9.]*|node|bun)\b")
# Een weggehaalde regel die een melding was (voor een blok dat daarna stil is).
LOST_RE = re.compile(r"\braise\b|capture_(?:exception|message)|\.(?:exception|error|critical)\s*\(")
# Geen fouten maar gewone stuurstromen; een handler die ALLEEN deze vangt hoeft niets te melden.
PY_CONTROL = {"ImportError", "ModuleNotFoundError", "StopIteration", "StopAsyncIteration", "KeyboardInterrupt",
              "CancelledError", "SystemExit", "GeneratorExit", "FileNotFoundError", "WebSocketDisconnect", "Empty"}


# ---------------------------------------------------------------- JS/TS
def mask_js(src: str) -> str:
    """Commentaar, strings, template-tekst en regex-literals → spaties (lengte en regeleinden blijven).
    `${…}` in een template blijft code."""
    out = list(src)
    n = len(src)
    i = 0
    stack: list[int] = []   # accoladediepte per open ${ … }
    depth = 0
    last = ""               # laatste betekenisvolle teken, voor regex-herkenning

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    def template(start: int) -> int:
        """Vanaf `start` template-tekst; geeft de index na de sluitende backtick of na `${`."""
        j = start
        while j < n:
            if src[j] == "\\":
                j += 2
                continue
            if src[j] == "`":
                blank(start, j)
                return j + 1
            if src.startswith("${", j):
                blank(start, j)
                stack.append(depth)
                return j + 2
            j += 1
        blank(start, n)
        return n

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            if j < n and src[j] == c:
                blank(i + 1, j)
                i = j + 1
            else:          # losse apostrof in JSX-tekst ("auto's"): geen string
                i += 1
            last = "a"
            continue
        if c == "`":
            i = template(i + 1)
            last = "a"
            continue
        if c == "/" and (last == "" or last in "(,=:[!&|?{};+-*%~^" or re.search(r"\breturn\s*$", src[max(0, i - 8):i])):
            j, cls = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    cls = True
                elif src[j] == "]":
                    cls = False
                elif src[j] == "/" and not cls:
                    break
                j += 1
            if j < n and src[j] == "/":
                blank(i + 1, j)
                i = j + 1
                last = "a"
                continue
        if c == "{":
            depth += 1
        elif c == "}":
            if stack and depth == stack[-1]:
                stack.pop()
                i = template(i + 1)
                last = "a"
                continue
            depth -= 1
        if not c.isspace():
            last = c
        i += 1
    return "".join(out)


def match_pair(text: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for k in range(start, len(text)):
        if text[k] == open_ch:
            depth += 1
        elif text[k] == close_ch:
            depth -= 1
            if depth == 0:
                return k
    return len(text) - 1


# Handlers die zeker niets melden: console, noop, een kale state-setter (setError).
MUTED = r"console\.\w+|noop|\(\)|set[A-Z]\w*"


def js_blocks(src: str):
    """→ (kopregel, eindregel, gemaskeerde body, originele body) per catch en .catch-handler."""
    masked = mask_js(src)

    def line_of(pos: int) -> int:
        return src.count("\n", 0, pos) + 1

    for m in re.finditer(r"(?<![.\w$])catch\s*(?:\([^()]*(?:\([^()]*\))?[^()]*\))?\s*\{", masked):
        brace = m.end() - 1
        end = match_pair(masked, brace, "{", "}")
        close = masked.rfind("}", 0, m.start())
        depth, k = 0, close
        while k >= 0:
            depth += {"}": 1, "{": -1}.get(masked[k], 0)
            if depth == 0:
                break
            k -= 1
        tried = masked[max(k, 0):close + 1]
        if tried.count("\n") <= 8 and JS_REPORTER.search(tried):
            continue
        yield line_of(m.start()), line_of(end), masked[brace:end + 1], src[brace:end + 1]
    for m in re.finditer(r"\.catch\s*\(", masked):
        paren = m.end() - 1
        end = match_pair(masked, paren, "(", ")")
        arg = masked[paren + 1:end].strip()
        inline = "=>" in arg or arg.startswith(("function", "async function"))
        muted = re.fullmatch(MUTED, arg) is not None
        before = masked[masked.rfind("\n", 0, m.start()) + 1:m.start()]
        if JS_REPORTER.search(before) or (JS_BENIGN.search(before) and "console" not in arg):
            continue
        if inline or muted:
            yield line_of(m.start()), line_of(end), masked[paren:end + 1], src[paren:end + 1]


    # .then(ok, fout): de tweede handler is ook een catch
    for m in re.finditer(r"\.then\s*\(", masked):
        paren = m.end() - 1
        end = match_pair(masked, paren, "(", ")")
        depth, comma = 0, -1
        for k in range(paren + 1, end):
            if masked[k] in "([{":
                depth += 1
            elif masked[k] in ")]}":
                depth -= 1
            elif masked[k] == "," and depth == 0:
                comma = k
                break
        if comma < 0:
            continue
        second = masked[comma + 1:end].strip().rstrip(",").strip()
        if "=>" in second or second.startswith(("function", "async function")) or re.fullmatch(MUTED, second):
            yield line_of(comma + 1 + len(masked[comma + 1:end]) - len(masked[comma + 1:end].lstrip())), line_of(end), masked[comma:end + 1], src[comma:end + 1]


# ---------------------------------------------------------------- Python
def py_blocks(src: str, exitcode_ok: bool = False):
    """→ (kopregel, eindregel, meldt) per except-handler en contextlib.suppress(Exception)."""
    tree = ast.parse(src)

    def name(node) -> str:
        return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""

    def reports(handler: ast.ExceptHandler) -> bool:
        types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type] if handler.type else []
        if types and all(name(t) in PY_CONTROL for t in types):
            return True
        for node in (n for stmt in handler.body for n in ast.walk(stmt)):
            if isinstance(node, ast.Raise):
                return True
            if (exitcode_ok and isinstance(node, ast.Return) and isinstance(node.value, ast.Constant)
                    and type(node.value.value) is int and node.value.value != 0):
                return True
            if isinstance(node, ast.Call):
                f = node.func
                fn = name(f)
                if PY_REPORT_NAME.match(fn):
                    return True
                if isinstance(f, ast.Attribute) and fn in PY_LOG_METHODS and "log" in name(f.value).lower():
                    return True
                if fn == "exit" and isinstance(f, ast.Attribute) and name(f.value) == "sys":
                    return True
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            yield node.lineno, node.end_lineno or node.lineno, reports(node)
        elif isinstance(node, ast.Call) and name(node.func) == "suppress":
            if any(name(a) in ("Exception", "BaseException") for a in node.args):
                yield node.lineno, node.lineno, False


# ---------------------------------------------------------------- beoordeling
def marked_ok(lines: list[str], start: int, end: int) -> bool:
    first = start - 1
    while first > 0 and lines[first - 1].strip().startswith(("//", "#", "/*", "*", "{/*")):
        first -= 1
    for line in lines[first:end]:
        m = OK_RE.search(line)
        if m and len(m.group(1).strip().rstrip("*/}").strip()) >= 10:
            return True
    return False


def squash(lines) -> str:
    return "\n" + "\n".join(x.strip() for x in lines if x.strip()) + "\n"


def scan_source(path: str, src: str, added: set[int] | None, removed: str = "",
                lost: set[int] | None = None, name: str = "", python: bool | None = None) -> list[dict]:
    """added = toegevoegde regelnummers (None = alles); removed = squash() van alle verwijderde regels
    (verplaatst of herinsprongen = bestaande schuld); lost = regels waar een melding is weggehaald."""
    lines = src.split("\n")
    logger_ok = name in LOGGER_REPOS
    mcp_tool = name == "platform-backend" and "mcp_server/tools/" in path
    blocks = []
    if path.endswith(".py") if python is None else python:
        blocks = list(py_blocks(src, name in EXITCODE_REPOS))
    else:
        for a, b, masked, original in js_blocks(src):
            ok = bool(JS_REPORTS.search(masked)) or bool(mcp_tool and PB_MCP_REPORTS.search(masked))
            if not ok and logger_ok and not re.search(r"__skipSentry\s*:\s*true", masked):
                # het logger-patroon op de gemaskeerde code; emitStructuredLog('error') heeft de string nodig
                ok = bool(JS_LOGGER.search(masked)) or bool(re.search(r"emitStructuredLog\s*\(\s*['\"](error|fatal)", original))
            blocks.append((a, b, ok))
    found = []
    for start, end, ok in sorted(blocks):
        if ok or marked_ok(lines, start, end):
            continue
        if added is not None:
            if start in added:
                if removed and squash(lines[start - 1:end]) in removed:
                    continue
            elif not (lost and any(start <= x <= end for x in lost)):
                continue
        found.append({"file": path, "line": start, "text": lines[start - 1].strip()[:160]})
    return found


# ---------------------------------------------------------------- git
def git(repo: str, *args: str) -> str:
    p = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", *args], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {p.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return p.stdout.decode("utf-8", "replace")


def repo_name(repo: str) -> str:
    slug = os.environ.get("GITHUB_REPOSITORY", "")
    if not slug:
        try:
            slug = git(repo, "remote", "get-url", "origin").strip()
        except RuntimeError:
            # stille-catch: ok — een repo zonder origin is gewoon, dan geldt geen repo-specifieke regel
            return ""
    return re.sub(r"\.git$", "", slug.rstrip("/")).rsplit("/", 1)[-1]


def parse_diff(text: str) -> tuple[dict[str, set[int]], str, dict[str, set[int]]]:
    added: dict[str, set[int]] = {}
    lost: dict[str, set[int]] = {}
    removed: list[str] = []
    path, new_no, hunk_new = None, 0, (0, 0)
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            path = None
        elif line.startswith("+++ ") and path is None:
            target = line[4:].split("\t")[0]
            path = None if target == "/dev/null" else target[2:]
        elif line.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
            if m:
                new_no = int(m.group(1))
                count = 1 if m.group(2) is None else int(m.group(2))
                hunk_new = (new_no, max(count, 1))
        elif line.startswith("+") and path:
            added.setdefault(path, set()).add(new_no)
            new_no += 1
        elif line.startswith("-") and not line.startswith("--- "):
            removed.append(line[1:])
            if path and (JS_REPORTS.search(line[1:]) or LOST_RE.search(line[1:])):
                lost.setdefault(path, set()).update(range(hunk_new[0], hunk_new[0] + hunk_new[1] + 1))
    return added, squash(removed), lost


def scan_repo(repo: str, base: str | None = None, head: str | None = None, alles: bool = False,
              untracked: bool = True) -> tuple[list[dict], list[str]]:
    """base...head, of zonder head de werkboom t.o.v. base (standaard HEAD). → (bevindingen, opmerkingen)."""
    repo = git(repo, "rev-parse", "--show-toplevel").strip()
    name = repo_name(repo)
    added_map: dict[str, set[int] | None] = {}
    removed, lost = "", {}
    if alles:
        added_map = {p: None for p in git(repo, "ls-files").split("\n") if p}
    else:
        flags = ["diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "-M", "--src-prefix=a/", "--dst-prefix=b/"]
        if not base and subprocess.run(["git", "-C", repo, "rev-parse", "-q", "--verify", "HEAD"], capture_output=True).returncode != 0:
            base = git(repo, "hash-object", "-t", "tree", os.devnull).strip()  # repo zonder commits
        rng = [f"{base}...{head}"] if base and head else [base or "HEAD"]
        a, removed, lost = parse_diff(git(repo, *flags, *rng, "--"))
        added_map = dict(a)
        for p in lost:
            added_map.setdefault(p, set())
        if not head and untracked:
            for p in git(repo, "ls-files", "--others", "--exclude-standard").split("\n"):
                if p:
                    added_map[p] = None
    findings, notes = [], []
    for path, added in sorted(added_map.items()):
        bare = "." not in os.path.basename(path)   # script zonder extensie: de shebang beslist
        if not (bare or path.endswith(JS_EXT + (".py",))) or SKIP_RE.search(path):
            continue
        try:
            if head:
                src = git(repo, "show", f"{head}:{path}")
            else:
                full = os.path.join(repo, path)
                if os.path.islink(full) or os.path.getsize(full) > 1_000_000:
                    continue
                with open(full, encoding="utf-8", errors="replace") as fh:
                    src = fh.read()
            python = path.endswith(".py")
            if bare:
                shebang = SHEBANG_RE.match(src.split("\n", 1)[0])
                if not shebang:
                    continue
                python = shebang.group(1).startswith("python")
            if "catch" not in src and "except" not in src and "suppress" not in src and ".then" not in src:
                continue
            findings += scan_source(path, src, added, "" if alles else removed, lost.get(path), name, python)
        except (SyntaxError, ValueError, OSError, RuntimeError, RecursionError) as e:
            # stille-catch: ok — het onleesbare bestand gaat als opmerking naar de uitvoer
            notes.append(f"stille-catch: {path} niet te lezen ({type(e).__name__})")
    return findings, notes


# ---------------------------------------------------------------- CI-kopie
WORKFLOW = """\
# Nieuwe catch/except-blokken die niets melden maken de PR rood (alleen de diff, bestaande code niet).
# Beau 08-12-2026: GlitchTip integraal onderdeel van hoe we werken. Bron: Prudai/vps-utils `stille-catch`;
# verversen met `stille-catch --vendor <repo>`, niet hier aanpassen.
name: stille-catch

on:
  pull_request:

permissions:
  contents: read

concurrency:
  group: stille-catch-${{ github.ref }}
  cancel-in-progress: true

jobs:
  stille-catch:
    runs-on: [self-hosted, linux, x64, licht]
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
        with:
          fetch-depth: 0
          filter: blob:none
      - name: Nieuwe catch/except die niet meldt
        run: python3 -I .github/stille-catch/stille-catch.py --base "origin/${GITHUB_BASE_REF:-main}" --head HEAD
"""


def vendor(repo: str) -> list[str]:
    top = git(repo, "rev-parse", "--show-toplevel").strip()
    with open(__file__, encoding="utf-8") as fh:
        own = fh.read()
    out = []
    for rel, content in ((".github/stille-catch/stille-catch.py", own), (".github/workflows/stille-catch.yml", WORKFLOW)):
        full = os.path.join(top, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
        out.append(rel)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base", help="vergelijk met deze revisie (standaard: HEAD, dus de werkboom)")
    ap.add_argument("--head", help="eind-revisie; dan BASE...HEAD")
    ap.add_argument("--alles", action="store_true", help="hele repo, voor een telling (geen poort)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--vendor", metavar="REPO", help="schrijf de CI-kopie en workflow in REPO")
    a = ap.parse_args(argv)
    try:
        if a.vendor:
            print("\n".join(vendor(a.vendor)))
            return 0
        if a.head and not a.base:
            raise RuntimeError("--head vereist --base")
        findings, notes = scan_repo(a.repo, a.base, a.head, a.alles)
    except RuntimeError as e:
        print(f"stille-catch: {e}", file=sys.stderr)
        return 2
    for n in notes:
        print(n, file=sys.stderr)
    if a.json:
        print(json.dumps(findings, ensure_ascii=False, indent=2))
    else:
        for f in findings:
            print(f"FAIL {RULE_ID} {f['file']}:{f['line']} — {MESSAGE} | {f['text']}")
        print(f"stille-catch: {len(findings)} stil(le) blok(ken)" + (" in de hele repo" if a.alles else " in de diff"))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
