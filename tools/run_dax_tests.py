"""Run tests/dax_tests.json against the published semantic model and compare with the
independently computed answers.

The Power BI REST API runs the queries (executeQueries works on a Pro workspace). Give it an
access token for https://analysis.windows.net/powerbi/api, for example from the Azure CLI:

    export PBI_ACCESS_TOKEN=$(az account get-access-token \\
        --resource https://analysis.windows.net/powerbi/api --query accessToken -o tsv)
    python tools/run_dax_tests.py --dataset <semantic model id>

With --results FILE it compares saved query results instead (a JSON object of test name to
rows), which is how the results captured in DAX query view are checked.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.powerbi.com/v1.0/myorg"


def execute(dataset: str, token: str, dax: str, user: str | None) -> list[list]:
    body: dict = {"queries": [{"query": dax}], "serializerSettings": {"includeNulls": True}}
    if user:
        body["impersonatedUserName"] = user
    req = urllib.request.Request(
        f"{API}/datasets/{dataset}/executeQueries",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {e.read().decode()[:700]}") from None
    # A query can also fail inside a 200 response
    error = payload.get("error") or payload["results"][0].get("error")
    if error:
        raise RuntimeError(json.dumps(error)[:700])
    rows = payload["results"][0]["tables"][0]["rows"]
    return [list(r.values()) for r in rows]


def close(a, b, tol) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=tol, abs_tol=tol if tol else 0) if tol else float(a) == float(b)
    return str(a) == str(b)


def compare(test: dict, rows: list[list]) -> str | None:
    exp = test["expected"]
    if test["kind"] == "scalar":
        got = rows[0][0] if rows else None
        return None if got is not None and close(got, exp, test["tolerance"]) else f"expected {exp}, got {got}"
    if len(rows) != len(exp):
        return f"expected {len(exp)} rows, got {len(rows)}"
    for r_exp, r_got in zip(exp, rows):
        if len(r_exp) != len(r_got) or not all(close(g, e, test["tolerance"]) for e, g in zip(r_exp, r_got)):
            return f"row mismatch: expected {r_exp}, got {r_got}"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tests", type=Path, default=Path("tests/dax_tests.json"))
    ap.add_argument("--dataset")
    ap.add_argument("--results", type=Path)
    ap.add_argument("--skip-rls", action="store_true")
    args = ap.parse_args()
    tests = json.loads(args.tests.read_text())["tests"]
    saved = json.loads(args.results.read_text()) if args.results else None
    token = os.environ.get("PBI_ACCESS_TOKEN")
    if args.skip_rls:
        tests = [t for t in tests if not t.get("impersonatedUserName")]
    failures = 0
    for t in tests:
        try:
            rows = saved[t["name"]] if saved is not None else execute(args.dataset, token, t["dax"], t.get("impersonatedUserName"))
            problem = compare(t, rows)
        except Exception as ex:  # noqa: BLE001
            problem = f"query failed: {ex}"
        print(("PASS " if problem is None else "FAIL ") + t["name"] + ("" if problem is None else f": {problem}"))
        failures += problem is not None
    print(f"{len(tests) - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
