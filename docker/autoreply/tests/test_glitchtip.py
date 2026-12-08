"""GlitchTip-aansluiting. De module is een byte-gelijke kopie van Prudai/vps-utils lib/prudai_glitchtip.py."""
import hashlib
from pathlib import Path

from prudai_glitchtip import before_send, init_sdk

MODULE = Path(__file__).resolve().parents[1] / "prudai_glitchtip.py"
CANON = "448cb4661f007807eeb48cb743d2d5976aeec6e6c1c07526ba7b3b03630b4c17"


def test_zonder_dsn_blijft_de_dienst_draaien(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert init_sdk("proef") is False


def test_tekst_blijft_klantdata_niet():
    event = {"exception": {"values": [{"value": "mislukt voor a@b.nl, EUR 12,50"}]}}
    assert before_send(event)["exception"]["values"][0]["value"] == "mislukt voor [email], [bedrag]"


def test_kopie_is_niet_los_gewijzigd():
    assert hashlib.sha256(MODULE.read_bytes()).hexdigest() == CANON
