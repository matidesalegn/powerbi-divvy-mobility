"""Numbers and rules that the pages and the model must agree on."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEASURES = (ROOT / "DivvyMobility.SemanticModel/definition/tables/_Measures.tmdl").read_text(encoding="utf-8")


def body(name: str) -> str:
    return re.search(rf"^\tmeasure {name} =(.*?)^\t\tformatString", MEASURES, re.M | re.S).group(1)


def test_the_pages_give_the_real_number_of_measures():
    count = len(re.findall(r"^\tmeasure ", MEASURES, re.M))
    for page in ("README.md", "docs/model-design.md", "docs/results.md"):
        for said in re.findall(r"(\d+) measures", (ROOT / page).read_text(encoding="utf-8")):
            assert int(said) == count, f"{page} says {said} measures, the model has {count}"


def test_an_area_filter_moves_to_the_end_of_the_trip_for_arrivals():
    """The slicer on Areas filters where trips start. Net flow needs arrivals from everywhere."""
    assert "REMOVEFILTERS ( Areas )" in body("Arrivals")
    assert "TREATAS ( VALUES ( Areas[AreaKey] ), Trips[EndAreaKey] )" in body("Arrivals")
