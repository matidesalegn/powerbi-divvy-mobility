"""Publish the PBIP project to Power BI without Power BI Desktop.

Uses the Fabric REST API (item definitions work on a Power BI Pro workspace) to create or
update the semantic model and the report from their source folders, then the Power BI REST API
to set anonymous credentials on the public web sources, start the first refresh (which builds the
incremental refresh partitions) and set a daily refresh schedule.

Sign in first with the Azure CLI. Use the browser: with Microsoft's security defaults on, the
tenant this was built in blocked --use-device-code. On a machine without a browser, BROWSER='echo %s' prints the link.
    az login --allow-no-subscriptions
    python tools/publish.py --workspace "Divvy Portfolio"

Options: --dry-run lists the definition parts and stops; --no-refresh skips the refresh.
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "DivvyMobility.SemanticModel"
REPORT_DIR = ROOT / "DivvyMobility.Report"
FABRIC = "https://api.fabric.microsoft.com/v1"
PBI = "https://api.powerbi.com/v1.0/myorg"
NAME = "Chicago Bike Share"


def token(resource: str) -> str:
    out = subprocess.run(
        ["az", "account", "get-access-token", "--resource", resource, "--query", "accessToken", "-o", "tsv"],
        check=True, capture_output=True, text=True,
    )
    return out.stdout.strip()


class Api:
    def __init__(self, base: str, tok: str):
        self.base, self.tok = base, tok

    def call(self, method: str, path: str, body=None, raw=False):
        url = (path if path.startswith("http") else self.base + path).replace(" ", "%20")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.tok}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                text = resp.read().decode() or "{}"
                return (resp, json.loads(text)) if raw else json.loads(text)
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {url} failed: {e.code} {e.read().decode()[:2000]}") from None


def parts_of(folder: Path, skip=(".platform",), rewrite=None) -> list[dict]:
    parts = []
    for p in sorted(folder.rglob("*")):
        if p.is_dir() or p.name in skip or ".pbi" in p.parts:
            continue
        rel = p.relative_to(folder).as_posix()
        payload = p.read_bytes()
        if rewrite and rel in rewrite:
            payload = rewrite[rel]
        parts.append({"path": rel, "payload": base64.b64encode(payload).decode(), "payloadType": "InlineBase64"})
    return parts


def wait_operation(fab: Api, resp) -> dict:
    """Follow a Fabric long-running operation (202 Accepted) to the end."""
    location = resp.headers.get("Location")
    op = resp.headers.get("x-ms-operation-id")
    if resp.status != 202:
        return {}
    for _ in range(120):
        time.sleep(int(resp.headers.get("Retry-After", "5")))
        state = fab.call("GET", f"/operations/{op}")
        if state.get("status") in ("Succeeded", "Failed"):
            if state["status"] == "Failed":
                raise SystemExit(f"operation failed: {json.dumps(state)[:3000]}")
            try:
                return fab.call("GET", f"/operations/{op}/result")
            except SystemExit:
                return state
    raise SystemExit(f"operation {location} did not finish")


def upsert(fab: Api, ws: str, kind: str, parts: list[dict]) -> str:
    items = fab.call("GET", f"/workspaces/{ws}/{kind}").get("value", [])
    existing = next((i for i in items if i["displayName"] == NAME), None)
    definition = {"parts": parts}
    if existing:
        resp, _ = fab.call("POST", f"/workspaces/{ws}/{kind}/{existing['id']}/updateDefinition", {"definition": definition}, raw=True)
        wait_operation(fab, resp)
        return existing["id"]
    resp, body = fab.call("POST", f"/workspaces/{ws}/{kind}", {"displayName": NAME, "definition": definition}, raw=True)
    result = wait_operation(fab, resp) or body
    if result.get("id"):
        return result["id"]
    items = fab.call("GET", f"/workspaces/{ws}/{kind}").get("value", [])
    return next(i["id"] for i in items if i["displayName"] == NAME)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default="Divvy Portfolio")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-refresh", action="store_true")
    ap.add_argument("--time", default="06:00", help="daily refresh time, local")
    ap.add_argument("--tz", default="E. Africa Standard Time")
    args = ap.parse_args()

    model_parts = parts_of(MODEL_DIR)
    if args.dry_run:
        print(f"semantic model: {len(model_parts)} parts")
        print(f"report: {len(parts_of(REPORT_DIR))} parts")
        return 0

    fab = Api(FABRIC, token("https://api.fabric.microsoft.com"))
    pbi = Api(PBI, token("https://analysis.windows.net/powerbi/api"))

    groups = pbi.call("GET", f"/groups?$filter=name eq '{args.workspace}'").get("value", [])
    ws = groups[0]["id"] if groups else pbi.call("POST", "/groups?workspaceV2=True", {"name": args.workspace})["id"]
    print(f"workspace {args.workspace}: {ws}")

    model_id = upsert(fab, ws, "semanticModels", model_parts)
    print(f"semantic model: {model_id}")

    pbir = {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0",
        "datasetReference": {"byConnection": {"connectionString": f"semanticmodelid={model_id}"}},
    }
    report_parts = parts_of(REPORT_DIR, rewrite={"definition.pbir": json.dumps(pbir, indent=2).encode()})
    report_id = upsert(fab, ws, "reports", report_parts)
    print(f"report: {report_id}")

    # Anonymous credentials and Public privacy on the two public web sources
    for ds in pbi.call("GET", f"/groups/{ws}/datasets/{model_id}/datasources").get("value", []):
        if not ds.get("gatewayId"):
            continue
        pbi.call("PATCH", f"/gateways/{ds['gatewayId']}/datasources/{ds['datasourceId']}", {
            "credentialDetails": {
                "credentialType": "Anonymous", "credentials": json.dumps({"credentialData": ""}),
                "encryptedConnection": "Encrypted", "encryptionAlgorithm": "None", "privacyLevel": "Public",
            }
        })
        print(f"credentials set: {ds.get('connectionDetails')}")

    pbi.call("PATCH", f"/groups/{ws}/datasets/{model_id}/refreshSchedule", {"value": {
        "enabled": True, "days": ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
        "times": [args.time], "localTimeZoneId": args.tz, "notifyOption": "MailOnFailure",
    }})
    print(f"daily refresh at {args.time} ({args.tz})")

    if not args.no_refresh:
        pbi.call("POST", f"/groups/{ws}/datasets/{model_id}/refreshes", {"notifyOption": "NoNotification"})
        print("refresh started")
        t0 = time.time()
        while True:
            time.sleep(60)
            hist = pbi.call("GET", f"/groups/{ws}/datasets/{model_id}/refreshes?$top=1")["value"][0]
            print(f"  {int(time.time() - t0)}s {hist['status']}")
            if hist["status"] != "Unknown":
                print(json.dumps(hist, indent=2)[:3000])
                break
    print(f"https://app.powerbi.com/groups/{ws}/reports/{report_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
