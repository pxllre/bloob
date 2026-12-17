"""The dashboard's Welcome and Boosts pages suggest and check variables from dashboard/web/src/variables.json.
It must list exactly the variables EmbedParser.build_variables fills in."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_dashboard_variables_match_the_parser():
    src = (ROOT / "adore/handlers/embedparser.py").read_text()
    start = src.index("def build_variables")
    body = src[start : src.index("return variables", start)]
    parser = list(dict.fromkeys(re.findall(r'"\{([a-z_.]+)\}"', body)))
    dashboard = json.loads((ROOT.parent / "dashboard/web/src/variables.json").read_text())
    assert dashboard == parser, "regenerate dashboard/web/src/variables.json from build_variables"
