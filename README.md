# Chicago Bike Share: a Power BI semantic model and dashboard built as code

A Power BI project on 11.5 million real bike share trips, where the semantic model, the report and
every check are plain text in git. It was built and published without Power BI Desktop or a Windows
PC: the model is TMDL, the report is PBIR generated from a Python layout spec, the model is checked
by static analysis, and it is published to Power BI Service from Linux through the Fabric and Power
BI REST APIs. DAX tests with answers computed independently in DuckDB pass against the live model.

![Walkthrough](docs/images/walkthrough.gif)

[Watch the 1080p walkthrough (MP4)](docs/video/walkthrough.mp4) or [on YouTube](https://youtu.be/irU-cLEXQ5Q). It is a captioned slideshow made
from screenshots of the published report, not a screen recording.

**In plain words:** Chicago's bike share publishes every trip each month. This project loads 23
months of them (Jan 2025 to Nov 2026) straight from the public files into Power BI, adds the daily
weather, and answers questions a city transport team would ask: how many trips, by whom, when, from
which stations, where bikes pile up, and how much rain keeps people off bikes. It is organised the
way a production model should be: a clean star (in fact a galaxy) schema, measures in one place,
row-level security, incremental refresh, and automated checks.

- 11,485,017 clean trips from 11,798,777 raw rows; 313,760 dropped by Divvy's own cleaning rules
- 14 tables, 57 measures, 7 DAX user-defined functions, a calculation group, 2 field parameters, 3 security roles
- 2026 (Jan to Nov) against the same months of 2025: **+15.6% trips**; days with rain or snow had **28.5% fewer** trips than dry ones (2025; snow falls in the quiet winter months, so part of that gap is the season); daily high temperature and daily trips correlate at **0.87**
- Published to Power BI Service with a daily scheduled refresh: the first refresh took 6 min 16 s, later ones about 46 s
- Live in the service: all 57 measures evaluate without error and 26 of 26 DAX tests pass against answers from an independent DuckDB pipeline. That run was on the published model from before the latest change to `Arrivals` (area slicer) and its new DAX test
- Static model checks (run locally): 79 DAX expressions parse, every table, column and measure reference resolves, best-practice rules pass with 0 errors and 0 warnings
- 49 report files validate against Microsoft's published PBIR schemas; 71 field bindings resolve to the model

> **Status: published to Power BI Service** (Pro trial workspace) on 22 December 2026, refreshed
> daily at 06:00 East Africa Time. The row-level security test has not run: it impersonates a user
> and needs a real account in the tenant. The static checks ran locally; the CI workflow has not run
> on GitHub. [docs/results.md](docs/results.md) has every result, including the four problems the
> service found that the local checks did not.

## The data

| Source | What | Licence |
|---|---|---|
| Divvy System Data, `divvy-tripdata.s3.amazonaws.com` | One zip of trips per month: start and end time, station, coordinates, rider type, bike type | Divvy Data License Agreement (Lyft Bikes and Scooters, LLC) |
| NOAA GHCN-Daily, `noaa-ghcn-pds.s3.amazonaws.com` | Daily high and low temperature, precipitation, snowfall and wind at Chicago O'Hare (USW00094846) | Public domain (NOAA) |

Power BI reads both straight from the public buckets with anonymous access, so a scheduled
refresh in the service needs no gateway. No data is stored in this repository.

Three surprises in the raw files, all handled in Power Query:

1. Some archives write the file sizes after the data (a zip "data descriptor"), so the sizes in the
   local headers are zero. The zip reader parses the central directory instead.
2. The January 2026 archive contains a CSV named `202501-divvy-tripdata.csv`. The reader takes the
   first CSV in the archive, whatever its name.
3. A file can hold trips that started in the previous month, and 35 rides appear in two files.

## Model

![Model](DivvyMobility.Report/StaticResources/RegisteredResources/bg-model.png)

A galaxy schema: three facts share conformed dimensions. Everything is many-to-one and filters one
way. [docs/model-design.md](docs/model-design.md) goes through each modelling concept: grain, star
versus snowflake versus galaxy, model layer versus visual layer, merge versus relationship,
cardinality, filter direction, active and inactive relationships, role-playing dimensions, one-to-one
relationships, dimensions hidden in facts, junk dimensions, bridge tables, special fact types and RLS,
including the ones left out and why.

| Table | Role |
|---|---|
| Trips | Transaction fact, one row per trip, incremental refresh by month |
| Weather Daily | Daily observation fact (NOAA) |
| Station Active Days | Factless fact: a station had at least one departure that day |
| Date, Time | Calendar (holidays merged in) and time of day (minute grain) |
| Stations | Dimension recovered from the fact; start station active, end station inactive |
| Areas | Role-playing (start and end area) and secured with RLS |
| Trip Profile | Junk dimension: rider x bike x docking pattern x round trip, 32 rows |
| Area Access | Security bridge for the dynamic role |
| Time Comparison | Calculation group: Actual, Prior Year, YoY, YoY %, YTD, Prior YTD, Rolling 28 Days |
| Metric, Breakdown | Field parameters for the report |

### Power Query, incremental refresh and the zip reader

The Trips query builds the list of months between `RangeStart` and `RangeEnd`, downloads each
month's zip with `Web.Contents(DivvyBaseUrl, [RelativePath = ...])` (a static base URL, so the
service can refresh it), unzips it with `fnUnzipFirstCsv` (binary parsing of the zip central
directory with `BinaryFormat`, then `Binary.Decompress` with Deflate), and filters
`started_at >= RangeStart and < RangeEnd`.

The refresh policy keeps a rolling window of 23 full months plus the current one, and refreshes the last 2. A source of zip files cannot fold a
filter like a database does, so each partition reads only the files for its own months (plus the
next month's file, which can hold trips that started late in the month): the partition boundaries
do the work that query folding would do. A month that is not published yet answers 404 and gives an
empty partition.

Power Query does not run outside Power BI, so `tests/test_unzip_mirror.py` mirrors the zip reader
step by step in Python and checks it against all 23 archives (byte-for-byte identical to Python's
`zipfile`).

### DAX

[docs/dax-notes.md](docs/dax-notes.md) explains the measures that are not obvious: a comparable
prior year when the current year is partial, same weekday last year (364 days), the calculation
group with sideways recursion and the variant trap, arrivals and net flow through an inactive
relationship, `TREATAS` where security forbids `USERELATIONSHIP`, a measure that bridges two fact
tables through the shared Date table, Pearson correlation, window functions (`RANK`, `OFFSET`), DAX
user-defined functions with lazy `EXPR` parameters, and SVG images returned by measures.

### Row-level security

Two static roles (South Side analyst, Central analyst) and one dynamic role that reads Area Access
with `USERPRINCIPALNAME()`. Security filters Areas and, through it, Trips and Station Active Days.

## Dashboard

Four 1280 x 720 pages generated by `tools/build_report.py`: a custom theme (Lakefront), page
backgrounds drawn as SVG (header band, white panels, panel titles) and rendered to PNG, and native
visuals placed inside the panels with no backgrounds of their own. KPI cards and in-table bars are
SVG images returned by DAX measures, so no custom visual has to be installed.

| Page | What it shows |
|---|---|
| Overview | 5 KPI cards with sparklines and change against last year; daily trips with a 7-day average; trips by a category the reader picks (field parameter); monthly trips against the prior year (calculation group); a sentence written by a DAX measure |
| When people ride | Weekday x hour heatmap; hourly profile of members and casual riders; temperature against daily trips by season; rain and temperature effects |
| Stations and flow | A station map drawn with a scatter chart (longitude and latitude, size by departures, colour by net flow); busiest stations with in-cell bars; trips starting and ending in each area |
| About the model | The model diagram and notes on data, refresh and security |

The backgrounds are in [design/backgrounds](design/backgrounds). Screenshots from Power BI Service
are in [docs/images](docs/images):

![Stations and flow](docs/images/stations-and-flow.png)

![About the model](docs/images/about-the-model.png)

## Checks without Power BI Desktop

| Check | Tool | Result |
|---|---|---|
| DAX syntax of every measure, calculation item, calculated table, RLS filter and function body | `tools/check_model.py` with `pbi_parsers` | 79 expressions parse |
| Every `'Table'[Column]`, `[Measure]`, table argument and DAX function reference exists | `tools/check_model.py` | 0 unresolved |
| Best-practice rules modelled on Tabular Editor's BPA (fully qualified columns, unqualified measures, hidden keys, no bidirectional filters, auto date/time off, marked date table, descriptions, formats and folders on measures, no floating point, `DIVIDE` instead of `/`) | `tools/check_model.py` | 0 errors, 0 warnings |
| Power Query structure (brackets, quotes, `let`/`in` pairs, known functions) | `tools/check_model.py` | 21 expressions pass |
| Report JSON against Microsoft's schemas; field bindings; registered images | `tools/validate_report.py` | 49 files, 71 bindings, 0 errors |
| Zip reader mirrored in Python, and two checks that the pages match the model | `pytest tests` | 26 passed |
| Every measure and calculated table evaluated in the live model | `tools/check_live.py` | 0 broken |
| DAX results against an independent DuckDB pipeline | `tools/run_dax_tests.py --skip-rls` | 26 passed in Power BI Service |

The DAX parser used for the syntax check does not know the unary `NOT` or tuple table constructors,
and its Power Query parser does not yet handle comparisons, `??` or function literals. The checker
works around the first two and falls back to structural checks for Power Query. The service import
then caught what static checks could not (see [docs/results.md](docs/results.md)), and
`tools/check_live.py` evaluates every measure and calculated table in the live model, because a
broken formula can survive a successful refresh.

The static checks and unit tests ran locally; the last three rows ran against Power BI Service. The CI workflow (`.github/workflows/ci.yml`) runs
the same model and report checks, confirms the committed report matches its generator, and runs
the unit tests; it has not run on GitHub yet.

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate   # Ubuntu: sudo apt install python3-venv
pip install -r requirements.txt
make check            # model and report checks (clones Microsoft's JSON schemas once)
make data             # downloads the public files (about 450 MB) into data/
make test             # the zip reader against every downloaded archive
make expected         # reference pipeline in DuckDB, then tests/dax_tests.json
make build-report     # regenerate the report from tools/build_report.py

az login --allow-no-subscriptions   # the tenant used here blocked the device code sign-in
make publish          # Fabric REST API: model + report, credentials, daily refresh, first refresh
make dax-tests DATASET=<semantic model id>
python3 tools/check_live.py --dataset <semantic model id> --measures
python3 tools/make_walkthrough.py   # rebuild the walkthrough video from the screenshots
```

To open it in Power BI Desktop on Windows, open `DivvyMobility.pbip`. Desktop loads one month
(the `RangeStart` and `RangeEnd` defaults); the service loads the whole window.

## Decisions and tradeoffs

- **Load from the source, no staging layer.** The refresh in the service reads the public zips
  directly, which keeps the project to one moving part and needs no gateway or paid storage. The cost
  is parsing CSV inside Power Query; incremental refresh keeps that to two months per daily refresh.
- **Stations as a calculated table.** Divvy publishes no station list with the trips. Building it in
  Power Query would download every file a second time; a DAX `SUMMARIZE` over the loaded fact costs one
  pass in memory. (`GROUPBY` went over the Pro per-query memory limit in the service.)
- **Fixed decimal for coordinates and distances.** Three-decimal coordinates fit fixed decimal
  exactly, compress better than floating point and avoid rounding noise in sums.
- **Areas are approximate bands.** The city's community area boundaries were not reachable from the
  build machine, and a spatial join would not run in a service refresh. The bands are defined once
  each in Power Query, DAX and the reference pipeline, and labelled approximate in the report.
- **Report generated from code.** Hand-editing PBIR JSON for 39 visuals invites drift. The generator
  keeps positions, colours and bindings in one place, and the CI workflow fails if the committed JSON
  differs from what the generator produces.

## Repository layout

```
DivvyMobility.pbip                  Power BI project file (open in Desktop on Windows)
DivvyMobility.SemanticModel/        TMDL: tables, measures, functions, relationships, roles
DivvyMobility.Report/               PBIR: pages, visuals, theme, page backgrounds (generated)
design/backgrounds/                 SVG sources of the page backgrounds
tools/check_model.py                static model checks
tools/validate_report.py            PBIR schema and binding checks
tools/build_report.py               report generator
tools/reference_pipeline.py         the same cleaning rules in DuckDB
tools/expected_values.py            writes tests/dax_tests.json
tools/run_dax_tests.py              runs the DAX tests against the published model
tools/publish.py                    publishes with the Fabric and Power BI REST APIs
tools/check_live.py                 evaluates every measure and calculated table in the live model
tools/make_walkthrough.py           builds the captioned walkthrough video and GIF from screenshots
tests/                              zip reader tests, DAX tests
docs/                               model design, DAX notes, results, screenshots, walkthrough video
```

## Licence

Code under the MIT licence. Trip data: Divvy System Data, provided by Lyft Bikes and Scooters, LLC
under the Divvy Data License Agreement. Weather: NOAA GHCN-Daily.
