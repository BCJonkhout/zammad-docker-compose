"""GlitchTip-aansluiting. De module is een byte-gelijke kopie van Prudai/vps-utils lib/prudai_glitchtip.py."""
import ast
import hashlib
from collections import Counter
from pathlib import Path

from prudai_glitchtip import before_send, init_sdk

MODULE = Path(__file__).resolve().parents[1] / "prudai_glitchtip.py"
CANON = "61abb914ce73d38112da700dbed117ef42334799cc76700253aa679a7499343d"


def test_zonder_dsn_blijft_de_dienst_draaien(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert init_sdk("proef") is False


def test_tekst_blijft_klantdata_niet():
    event = {"exception": {"values": [{"value": "mislukt voor a@b.nl, EUR 12,50"}]}}
    assert before_send(event)["exception"]["values"][0]["value"] == "mislukt voor [email], [bedrag]"


def test_kopie_is_niet_los_gewijzigd():
    assert hashlib.sha256(MODULE.read_bytes()).hexdigest() == CANON


# --- bedrading: valt een aanroep weg, dan is deze test rood ------------------------------

BEDRADING = {
    "app.py": {"<module>:init_sdk": 1, "_apply_tags:rapporteer": 1, "_gated_product_docs:rapporteer": 1, "_refresh_token:rapporteer": 1, "_retrieve:rapporteer": 1, "_submit_triage_shadow:rapporteer": 1},
    "triage_shadow.py": {"_run_safely:rapporteer": 1, "run:rapporteer": 1, "submit:rapporteer": 1},
}


def _aanroepen(pad):
    teller = Counter()

    def loop(knoop, functie):
        for kind in ast.iter_child_nodes(knoop):
            if isinstance(kind, ast.Call) and getattr(kind.func, "id", None) in ("init_sdk", "rapporteer", "meld_mislukt"):
                teller[f"{functie}:{kind.func.id}"] += 1
            loop(kind, kind.name if isinstance(kind, (ast.FunctionDef, ast.AsyncFunctionDef)) else functie)

    loop(ast.parse(pad.read_text()), "<module>")
    return dict(teller)


def test_elke_ingang_en_foutplek_meldt_nog():
    for bestand, verwacht in BEDRADING.items():
        assert _aanroepen(MODULE.parent / bestand) == verwacht, bestand
