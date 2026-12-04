"""Gemini Flash is retired (Beau, 04-12-2026): the support LiteLLM config may not name one.

The autoreply asks `gemini-support` (Gemini 4 Hydrogen); the fallback is a
Flash-Lite (a smaller model). Both stay on the EU multi-region host.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CONFIG = (REPO / "docker/litellm/config.yaml").read_text(encoding="utf-8")

#: Every Gemini Flash id or alias; Flash-Lite is the smaller-model class and stays allowed.
RETIRED = re.compile(r"gemini(?:[-_.]|(?=\d))(?:\d+(?:[-_.]\d+)?[-_.]?)?flash(?![-_.]?lite)", re.IGNORECASE)
#: Tests, documentation and binary files may name a retired model.
SKIP = re.compile(
    r"(^|/)(tests?|docs|node_modules|__pycache__)/|\.(md|png|jpe?g|gif|webp|ico|svg|pdf|zip|gz|woff2?|ttf|pyc)$",
    re.IGNORECASE,
)


def _entries() -> dict[str, dict[str, str]]:
    """model_name -> {model, api_base} from the model_list, without a YAML library."""
    entries: dict[str, dict[str, str]] = {}
    current = None
    for line in CONFIG.splitlines():
        if (m := re.match(r"\s*- model_name:\s*(\S+)", line)):
            current = entries.setdefault(m.group(1), {})
        elif current is not None and (m := re.match(r"\s+(model|api_base):\s*(\S+)", line)):
            current[m.group(1)] = m.group(2)
    return entries


def test_no_retired_model_in_the_repository() -> None:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split("\0")
    files = [REPO / n for n in listed if n and not SKIP.search(n) and (REPO / n).is_file()]
    assert REPO / "docker/litellm/config.yaml" in files and len(files) > 20
    hits = [
        f"{p.relative_to(REPO)}:{i}"
        for p in files
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1)
        if RETIRED.search(line)
    ]
    assert hits == [], f"retired Gemini Flash referenced: {hits}"


def test_support_model_is_hydrogen_with_a_flash_lite_fallback() -> None:
    entries = _entries()
    assert entries["gemini-support"]["model"] == "vertex_ai/gemini-4-hydrogen"
    assert entries["gemini-support-fallback"]["model"] == "vertex_ai/gemini-3.1-flash-lite"
    assert re.search(r'fallbacks:\s*\n\s*- \{"gemini-support": \["gemini-support-fallback"\]\}', CONFIG)


def test_every_model_is_served_from_the_eu_multiregion_host() -> None:
    entries = _entries()
    assert len(entries) == 2
    for name, entry in entries.items():
        model = entry["model"].removeprefix("vertex_ai/")
        assert entry["api_base"] == (
            "https://aiplatform.eu.rep.googleapis.com/v1/projects/prudai/locations/eu/"
            f"publishers/google/models/{model}"
        ), name
    # Not as a comment either way: no model may be pinned to `global`.
    assert not re.search(r"^\s*vertex_location:\s*global", CONFIG, re.MULTILINE)
