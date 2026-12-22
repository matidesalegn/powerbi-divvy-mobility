"""Ask the published model to evaluate every calculated table and every measure, and print real errors.

A model can be published with a broken formula: the refresh still completes and the formula only
fails when it is queried. --tables evaluates the calculated-table expressions in the source files
against the published model, so a fix can be tried before publishing it again.

    export PBI_ACCESS_TOKEN=...   (see run_dax_tests.py)
    python tools/check_live.py --dataset <semantic model id> [--tables | --measures]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import textwrap
from pathlib import Path

from run_dax_tests import execute

TABLES = Path(__file__).resolve().parents[1] / "DivvyMobility.SemanticModel" / "definition" / "tables"


def calculated_tables() -> dict[str, str]:
    found = {}
    for path in sorted(TABLES.glob("*.tmdl")):
        m = re.search(r"^\tpartition .+ = calculated\n\t\tmode: import\n\t\tsource =(.*?)(?=^\t\S|\Z)", path.read_text(encoding="utf-8"), re.M | re.S)
        if m:
            found[path.stem] = textwrap.dedent(m.group(1).replace("```", "")).strip()
    return found


def measures() -> list[str]:
    text = (TABLES / "_Measures.tmdl").read_text(encoding="utf-8")
    return [a or b for a, b in re.findall(r"^\tmeasure (?:'([^']+)'|(\S+)) =", text, re.M)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--tables", action="store_true")
    ap.add_argument("--measures", action="store_true")
    args = ap.parse_args()
    both = not (args.tables or args.measures)
    token = os.environ["PBI_ACCESS_TOKEN"]
    checks = []
    if args.tables or both:
        checks += [(f"table {n}", f"EVALUATE TOPN ( 2,\n{x}\n)") for n, x in calculated_tables().items()]
        stations = calculated_tables()["Stations"]
        checks.append(("Stations key is unique", f'DEFINE VAR T =\n{stations}\nEVALUATE ROW ( "rows", COUNTROWS ( T ), "keys", COUNTROWS ( DISTINCT ( SELECTCOLUMNS ( T, "k", [StationId] ) ) ) )'))
    if args.measures or both:
        checks += [(f"measure [{n}]", f'EVALUATE ROW ( "v", CALCULATE ( [{n}], \'Date\'[Year] = 2026 ) )') for n in measures()]
    broken = 0
    for name, dax in checks:
        try:
            rows = execute(args.dataset, token, dax, None)
            if name.startswith("Stations key") and rows[0][0] != rows[0][1]:
                raise RuntimeError(f"{rows[0][0]} rows but {rows[0][1]} keys")
            if not name.startswith("measure"):
                print(f"ok     {name}: {str(rows)[:200]}")
        except Exception as ex:  # noqa: BLE001
            broken += 1
            print(f"BROKEN {name}: {ex}")
    print(f"{len(checks)} checked, {broken} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
