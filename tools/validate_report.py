"""Validate the PBIR report without Power BI Desktop.

1. Every JSON file that names a $schema is validated against Microsoft's published schema
   (github.com/microsoft/json-schemas, cloned locally; set SCHEMAS_DIR).
2. Every field a visual binds (Entity + Property) must exist in the semantic model as a column
   or a measure, and every image a page uses must be registered in report.json.

Usage:  SCHEMAS_DIR=../json-schemas python tools/validate_report.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from jsonschema import Draft7Validator, Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_model import Checker  # noqa: E402

PREFIX = "https://developer.microsoft.com/json-schemas/"


def load_registry(schemas_dir: Path) -> Registry:
    resources = []
    for p in schemas_dir.rglob("*.json"):
        rel = p.relative_to(schemas_dir).as_posix()
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        doc.setdefault("$id", PREFIX + rel)
        resources.append((PREFIX + rel, Resource.from_contents(doc, default_specification=_spec(doc))))
    return Registry().with_resources(resources)


def _spec(doc):
    from referencing.jsonschema import DRAFT7, DRAFT202012
    return DRAFT202012 if "2020-12" in doc.get("$schema", "") else DRAFT7


def fields_in(obj, found):
    if isinstance(obj, dict):
        for kind in ("Column", "Measure"):
            if kind in obj and isinstance(obj[kind], dict) and "Property" in obj[kind]:
                ref = obj[kind].get("Expression", {}).get("SourceRef", {})
                if "Entity" in ref:
                    found.append((kind, ref["Entity"], obj[kind]["Property"]))
        for v in obj.values():
            fields_in(v, found)
    elif isinstance(obj, list):
        for v in obj:
            fields_in(v, found)


def main() -> int:
    schemas_dir = Path(os.environ.get("SCHEMAS_DIR", ROOT.parent / "json-schemas"))
    errors: list[str] = []
    checked = 0
    if (schemas_dir / "fabric").exists():
        registry = load_registry(schemas_dir)
        for p in sorted((ROOT / "DivvyMobility.Report").rglob("*.json")) + sorted(ROOT.glob("*.pbip")) + \
                sorted((ROOT / "DivvyMobility.Report").glob("*.pbir")) + sorted((ROOT / "DivvyMobility.SemanticModel").glob("*.pbism")):
            doc = json.loads(p.read_text(encoding="utf-8"))
            url = doc.get("$schema") if isinstance(doc, dict) else None
            if not url or not url.startswith(PREFIX):
                continue
            local = schemas_dir / url[len(PREFIX):]
            if not local.exists():
                errors.append(f"{p.relative_to(ROOT)}: schema not found locally ({url})")
                continue
            schema = json.loads(local.read_text(encoding="utf-8"))
            schema.setdefault("$id", url)
            cls = Draft202012Validator if "2020-12" in schema.get("$schema", "") else Draft7Validator
            for e in cls(schema, registry=registry).iter_errors(doc):
                errors.append(f"{p.relative_to(ROOT)}: {'/'.join(map(str, e.absolute_path))}: {e.message[:200]}")
            checked += 1
    else:
        print(f"schemas not found in {schemas_dir}; skipping schema validation")

    model = Checker(ROOT / "DivvyMobility.SemanticModel" / "definition")
    cols = model.columns
    meas = model.measures
    calc_cols = {"Time Comparison": {"Comparison"}}
    n_fields = 0
    for vf in (ROOT / "DivvyMobility.Report" / "definition" / "pages").rglob("visual.json"):
        found: list = []
        fields_in(json.loads(vf.read_text(encoding="utf-8")), found)
        for kind, ent, prop in found:
            n_fields += 1
            ok = (kind == "Column" and (prop in cols.get(ent, set()) or prop in calc_cols.get(ent, set()))) or \
                 (kind == "Measure" and meas.get(prop) == ent)
            if not ok:
                errors.append(f"{vf.relative_to(ROOT)}: {kind} {ent}[{prop}] is not in the model")
    report = json.loads((ROOT / "DivvyMobility.Report/definition/report.json").read_text())
    registered = {i["name"] for pkg in report["resourcePackages"] for i in pkg["items"]}
    for pg in (ROOT / "DivvyMobility.Report" / "definition" / "pages").glob("*/page.json"):
        s = pg.read_text()
        for item in json.loads(s).get("objects", {}).get("background", []):
            img = item["properties"].get("image", {}).get("image", {}).get("url", {}).get("expr", {}).get("ResourcePackageItem", {})
            if img and img["ItemName"] not in registered:
                errors.append(f"{pg.relative_to(ROOT)}: background {img['ItemName']} is not registered")
            if img and not (ROOT / "DivvyMobility.Report/StaticResources/RegisteredResources" / img["ItemName"]).exists():
                errors.append(f"{pg.relative_to(ROOT)}: background file {img['ItemName']} is missing")
    for e in errors:
        print("  ERROR", e)
    print(f"{checked} files validated against Microsoft's schemas; {n_fields} field bindings checked; {len(errors)} errors")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
