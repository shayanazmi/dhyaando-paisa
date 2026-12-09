"""Static CSP, XSS, and explanation-hook checks for zero-build web/ frontend."""

from __future__ import annotations

import json
import re

from calm_signal.settings import DATA_V1_DIR, REPO_ROOT


def test_web_csp_and_no_inline_code() -> None:
    """Ensure web/index.html has zero inline scripts/styles/handlers or external CDNs."""
    html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert "<style" not in html.lower()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, flags=re.I)
    assert not re.search(r'\sstyle\s*=\s*["\']', html, flags=re.I)
    assert not re.search(r'\son[a-z]+\s*=\s*["\']', html, flags=re.I)
    assert not re.search(r'(?:src|href)\s*=\s*["\']https?://', html, flags=re.I)


def test_web_js_no_innerhtml_xss() -> None:
    """Ensure all web/js/*.js files strictly avoid innerHTML and insertAdjacentHTML."""
    js_dir = REPO_ROOT / "web" / "js"
    for path in sorted(js_dir.glob("*.js")):
        txt = path.read_text(encoding="utf-8")
        assert ".innerHTML" not in txt, f"Forbidden .innerHTML in {path.name}"
        assert "insertAdjacentHTML" not in txt, f"Forbidden insertAdjacentHTML in {path.name}"


def test_web_data_explain_hooks_exist_in_explanations() -> None:
    """Every static data-explain attribute in web/index.html must resolve in data/v1/explanations.json."""
    exp_path = DATA_V1_DIR / "explanations.json"
    if not exp_path.exists():
        return
    exp_entries = json.loads(exp_path.read_text(encoding="utf-8")).get("entries", {})
    html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
    hook_ids = set(re.findall(r'data-explain="([^"]+)"', html))
    assert hook_ids
    missing = sorted(h for h in hook_ids if h not in exp_entries)
    assert not missing, f"Missing explanation IDs in explanations.json: {missing}"
