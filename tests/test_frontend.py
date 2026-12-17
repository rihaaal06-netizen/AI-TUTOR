"""Static checks for the HTML, CSS, and JavaScript assets."""

from __future__ import annotations

import re

from app.config import BASE_DIR

STATIC_DIR = BASE_DIR / "app" / "static"


def read_asset(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


def test_every_js_element_id_exists_once_in_html():
    html = read_asset("index.html")
    js = read_asset("app.js")

    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "Duplicate HTML ids found."

    referenced_ids = set(re.findall(r'byId\("([^"]+)"\)', js))
    assert referenced_ids, "No element lookups found in app.js."
    assert referenced_ids <= set(ids), f"Missing HTML ids: {sorted(referenced_ids - set(ids))}"


def test_svg_icon_references_exist():
    html = read_asset("index.html")
    symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
    references = set(re.findall(r'<use href="#([^"]+)"', html))
    assert symbols
    assert references <= symbols, f"Missing icon symbols: {sorted(references - symbols)}"


def test_assets_are_linked_and_css_braces_are_balanced():
    html = read_asset("index.html")
    css = read_asset("styles.css")

    assert "/static/styles.css" in html
    assert "/static/app.js" in html
    assert css.count("{") == css.count("}"), "Unbalanced braces in styles.css."


def test_question_limit_matches_backend():
    js = read_asset("app.js")
    assert "const MAX_MESSAGE_LENGTH = 4000;" in js
