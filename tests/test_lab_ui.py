"""Result copy in the stepper must not contain a hard-coded figure."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "janus" / "lab" / "static"


def test_result_copy_has_no_digits():
    source = (STATIC / "app.js").read_text(encoding="utf-8")
    match = re.search(r"const RESULT_COPY = \{.*?\};", source, re.S)
    assert match, "RESULT_COPY is missing"
    assert re.search(r"\d", match.group(0)) is None


def test_static_ui_does_not_embed_the_marketing_figures():
    blob = "\n".join(path.read_text(encoding="utf-8") for path in STATIC.iterdir())
    for figure in ("58%", "22.5", "57.1", "31.1", "29.2"):
        assert figure not in blob
