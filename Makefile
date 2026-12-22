# Power BI semantic model and report as code. Nothing here needs Windows.
PY ?= python3
SCHEMAS_DIR ?= ../json-schemas
DATA ?= data
MONTHS = 202501 202502 202503 202504 202505 202506 202507 202508 202509 202510 202511 202512 \
         202601 202602 202603 202604 202605 202606 202607 202608 202609 202610 202611

.PHONY: all check model report test build-report data reference expected publish dax-tests

all: check test

## Static checks: DAX syntax and references, BPA-style rules, PBIR schemas and field bindings
check: model report

model:
	$(PY) tools/check_model.py DivvyMobility.SemanticModel/definition

report:
	test -d $(SCHEMAS_DIR) || git clone --depth 1 https://github.com/microsoft/json-schemas.git $(SCHEMAS_DIR)
	SCHEMAS_DIR=$(SCHEMAS_DIR) $(PY) tools/validate_report.py

## Unit tests: the Power Query zip reader, mirrored in Python
test:
	DIVVY_ZIP_DIR=$(DATA)/divvy $(PY) -m pytest -q tests

## Rebuild the report JSON and page backgrounds from tools/build_report.py
build-report:
	$(PY) tools/build_report.py

## Download the raw files the reference pipeline reads (about 450 MB)
data:
	$(PY) tools/download_data.py --data $(DATA) --months $(MONTHS)

## Independent answers for the DAX tests
reference:
	$(PY) tools/reference_pipeline.py --csv-dir $(DATA)/divvy_csv --weather $(DATA)/USW00094846.csv --db $(DATA)/reference.duckdb

expected: reference
	$(PY) tools/expected_values.py --db $(DATA)/reference.duckdb

## Publish to Power BI (needs az login) and run the DAX tests against the published model
publish:
	$(PY) tools/publish.py --workspace "Divvy Portfolio"

dax-tests:
	$(PY) tools/run_dax_tests.py --dataset $(DATASET)
