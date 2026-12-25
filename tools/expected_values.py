"""Write tests/dax_tests.json: DAX queries for the published model with the answers computed
independently in DuckDB by tools/reference_pipeline.py.

Each test fixes its own dates, so the answers hold while those months are inside the model's
24-month refresh window.

Usage:  python tools/expected_values.py --db data/reference.duckdb
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

AREA_NAMES = {
    1: "Far North Side", 2: "North Side", 3: "Central (Loop & Near North)",
    4: "West Side", 5: "South Side", 6: "Far South Side", 0: "Unknown location",
}


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def build(con) -> list[dict]:
    tests: list[dict] = []

    def add(name, dax, expected, tolerance=0.0, kind="scalar", note="", impersonate=None):
        t = {"name": name, "dax": dax, "kind": kind, "expected": expected, "tolerance": tolerance, "note": note}
        if impersonate:
            t["impersonatedUserName"] = impersonate
        tests.append(t)

    # 1. Monthly trip counts, Jan 2025 - Nov 2026
    rows = con.execute(
        "SELECT strftime(start_date, '%Y%m')::INT ym, count(*) FROM trips GROUP BY 1 ORDER BY 1"
    ).fetchall()
    add(
        "trips_by_month",
        "EVALUATE SUMMARIZECOLUMNS ( 'Date'[Year Month Number], \"Trips\", [Trips] ) ORDER BY 'Date'[Year Month Number]",
        [[ym, n] for ym, n in rows],
        kind="table",
        note="Every month must match the reference row count exactly.",
    )
    # 2. Trips by rider type in 2025
    rows = con.execute(
        "SELECT CASE WHEN rider_bit = 1 THEN 'Member' ELSE 'Casual' END, count(*) FROM trips "
        "WHERE year(start_date) = 2025 GROUP BY 1 ORDER BY 1"
    ).fetchall()
    add(
        "trips_by_rider_type_2025",
        "EVALUATE CALCULATETABLE ( SUMMARIZECOLUMNS ( 'Trip Profile'[Rider Type], \"Trips\", [Trips] ), 'Date'[Year] = 2025 ) ORDER BY 'Trip Profile'[Rider Type]",
        [list(r) for r in rows],
        kind="table",
    )
    # 3. Member and e-bike share, 2026
    add("member_share_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Member Share %], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT avg(rider_bit::DOUBLE) FROM trips WHERE year(start_date) = 2026"), 1e-9)
    add("ebike_share_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [E-bike Share %], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT avg(bike_bit::DOUBLE) FROM trips WHERE year(start_date) = 2026"), 1e-9)
    add("dockless_end_share_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Dockless End Share %], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT avg(CASE WHEN docking_code IN (1, 3) THEN 1.0 ELSE 0 END) FROM trips WHERE year(start_date) = 2026"), 1e-9)
    # 4. Durations
    add("avg_duration_2025", "EVALUATE ROW ( \"v\", CALCULATE ( [Avg Duration (min)], 'Date'[Year] = 2025 ) )",
        one(con, "SELECT avg(duration_sec) / 60 FROM trips WHERE year(start_date) = 2025"), 1e-9)
    add("median_duration_jul_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Median Duration (min)], 'Date'[Year Month Number] = 202607 ) )",
        one(con, "SELECT median(duration_sec) / 60 FROM trips WHERE strftime(start_date, '%Y%m') = '202607'"), 1e-9)
    add("ride_hours_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Ride Hours], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT sum(duration_sec) / 3600.0 FROM trips WHERE year(start_date) = 2026"), 1e-9)
    add("avg_distance_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Avg Distance (km)], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT avg(distance_km) FROM trips WHERE year(start_date) = 2026"), 5e-5,
        note="AVERAGE of a fixed decimal column returns four decimals, so the answers agree to 0.00005.")
    # 5. Comparable prior year: 2026 (Jan-Nov) against Jan-Nov 2025
    cur = one(con, "SELECT count(*) FROM trips WHERE year(start_date) = 2026")
    prev = one(con, "SELECT count(*) FROM trips WHERE start_date BETWEEN DATE '2025-01-01' AND DATE '2025-11-30'")
    add("trips_py_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Trips PY], 'Date'[Year] = 2026 ) )", prev,
        note="Comparable prior year: only Jan-Nov 2025, because 2026 data ends on 30 Nov.")
    add("trips_yoy_2026", "EVALUATE ROW ( \"v\", CALCULATE ( [Trips YoY %], 'Date'[Year] = 2026 ) )", (cur - prev) / prev, 1e-9)
    add("calc_group_yoy_pct_2026",
        "EVALUATE ROW ( \"v\", CALCULATE ( [Trips], 'Date'[Year] = 2026, 'Time Comparison'[Comparison] = \"YoY %\" ) )",
        (cur - prev) / prev, 1e-9, note="Same answer through the calculation group.")
    note = "No date filter: only days with a day one year earlier are compared, so the answer is the 2026 one."
    add("trips_yoy_all_dates", 'EVALUATE ROW ( "v", [Trips YoY %] )', (cur - prev) / prev, 1e-9, note=note)
    add("calc_group_yoy_pct_all_dates", 'EVALUATE ROW ( "v", CALCULATE ( [Trips], \'Time Comparison\'[Comparison] = "YoY %" ) )',
        (cur - prev) / prev, 1e-9, note=note)
    # 6. Same weekday last year
    add("same_weekday_ly_2026_07_04",
        "EVALUATE ROW ( \"v\", CALCULATE ( [Trips Same Weekday LY], 'Date'[Date] = DATE ( 2026, 7, 4 ) ) )",
        one(con, "SELECT count(*) FROM trips WHERE start_date = DATE '2026-07-04' - INTERVAL 364 DAY"))
    # 7. Areas: start area (relationship) and end area (TREATAS)
    rows = con.execute(
        "SELECT start_area_key, count(*) FROM trips WHERE strftime(start_date, '%Y%m') = '202607' GROUP BY 1 ORDER BY 1"
    ).fetchall()
    add("trips_by_start_area_jul_2026",
        "EVALUATE CALCULATETABLE ( SUMMARIZECOLUMNS ( Areas[Area], \"Trips\", [Trips] ), 'Date'[Year Month Number] = 202607 ) ORDER BY Areas[Area]",
        sorted([[AREA_NAMES[k], n] for k, n in rows]), kind="table")
    add("trips_ending_central_2026",
        "EVALUATE ROW ( \"v\", CALCULATE ( [Trips Ending in Area], 'Date'[Year] = 2026, Areas[Area] = \"Central (Loop & Near North)\" ) )",
        one(con, "SELECT count(*) FROM trips WHERE year(start_date) = 2026 AND end_area_key = 3"))
    # 8. Stations: departures, arrivals and net flow for the five busiest stations of 2026
    rows = con.execute(
        """
        WITH d AS (SELECT start_station_id s, count(*) n FROM trips WHERE year(start_date) = 2026 AND start_station_id <> 'DOCKLESS' GROUP BY 1),
             a AS (SELECT end_station_id s, count(*) n FROM trips WHERE year(start_date) = 2026 GROUP BY 1)
        SELECT d.s, d.n, coalesce(a.n, 0), coalesce(a.n, 0) - d.n FROM d LEFT JOIN a USING (s) ORDER BY d.n DESC LIMIT 5
        """
    ).fetchall()
    for sid, dep, arr, net in rows:
        add(f"station_{sid}_2026",
            "EVALUATE CALCULATETABLE ( ROW ( \"Departures\", [Departures], \"Arrivals\", [Arrivals], \"Net\", [Net Flow] ), "
            f"'Date'[Year] = 2026, Stations[StationId] = \"{sid}\" )",
            [[dep, arr, net]], kind="table", note="Arrivals use the inactive end-station relationship (USERELATIONSHIP).")
    # 8b. The same arrivals with the station's own area picked in the slicer: the area must filter where trips end
    sid = rows[0][0]
    key, arrived = con.execute(
        "SELECT end_area_key, count(*) FROM trips WHERE year(start_date) = 2026 AND end_station_id = ? GROUP BY 1 ORDER BY 2 DESC LIMIT 1", [sid]
    ).fetchone()
    add(f"arrivals_{sid}_with_its_area_selected_2026",
        f"EVALUATE ROW ( \"v\", CALCULATE ( [Arrivals], 'Date'[Year] = 2026, Stations[StationId] = \"{sid}\", Areas[Area] = \"{AREA_NAMES[key]}\" ) )",
        arrived, note="Trips from every area count as arrivals, not only the ones that also started in the selected area.")
    # 9. Factless fact: active stations in July 2026
    add("active_stations_jul_2026",
        "EVALUATE ROW ( \"v\", CALCULATE ( [Active Stations], 'Date'[Year Month Number] = 202607 ) )",
        one(con, "SELECT count(DISTINCT start_station_id) FROM trips WHERE strftime(start_date, '%Y%m') = '202607' AND start_station_id <> 'DOCKLESS'"))
    # 10. Weather, across two fact tables through the shared Date dimension
    for label, cond in (("dry", "w.day_type = 'Dry'"), ("wet", "w.day_type IN ('Wet', 'Snow')")):
        val = one(con, f"""
            SELECT avg(n) FROM (SELECT t.start_date, count(*) n FROM trips t JOIN weather w ON w.date = t.start_date
                                WHERE year(t.start_date) = 2025 AND {cond} GROUP BY 1)""")
        add(f"avg_daily_trips_{label}_2025",
            f"EVALUATE ROW ( \"v\", CALCULATE ( [Avg Daily Trips ({label.title()})], 'Date'[Year] = 2025 ) )", val, 1e-9)
    # 10b. Two facts through the shared Date table: trips per day by temperature band
    rows = con.execute("""
        WITH d AS (SELECT start_date, count(*) n FROM trips WHERE year(start_date) = 2025 GROUP BY 1)
        SELECT CASE WHEN w.tmax_c IS NULL THEN 'Unknown' WHEN w.tmax_c < 0 THEN 'Below 0 °C' WHEN w.tmax_c < 10 THEN '0 to 10 °C'
                    WHEN w.tmax_c < 20 THEN '10 to 20 °C' WHEN w.tmax_c < 30 THEN '20 to 30 °C' ELSE '30 °C and above' END band,
               avg(n)
        FROM d JOIN weather w ON w.date = d.start_date GROUP BY 1 ORDER BY 1""").fetchall()
    add("trips_per_day_by_temperature_band_2025",
        "EVALUATE CALCULATETABLE ( SUMMARIZECOLUMNS ( 'Weather Daily'[Temperature Band], \"v\", [Trips per Day (by weather)] ), 'Date'[Year] = 2025 ) ORDER BY 'Weather Daily'[Temperature Band]",
        [list(r) for r in rows], 1e-9, kind="table",
        note="Weather Daily filters Trips only through the measure's bridge over the shared Date table.")
    # 11. Row-level security: the dynamic role limits a manager to the areas in Area Access
    add("rls_south_manager_2026",
        "EVALUATE ROW ( \"v\", CALCULATE ( [Trips], 'Date'[Year] = 2026 ) )",
        one(con, "SELECT count(*) FROM trips WHERE year(start_date) = 2026 AND start_area_key IN (5, 6)"),
        impersonate="south.manager@contoso.example",
        note="Run as a member of 'Area manager (dynamic)': South Side and Far South Side trips only.")
    return tests


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/reference.duckdb")
    ap.add_argument("--out", type=Path, default=Path("tests/dax_tests.json"))
    args = ap.parse_args()
    con = duckdb.connect(args.db, read_only=True)
    tests = build(con)
    args.out.write_text(json.dumps({"source": "tools/reference_pipeline.py", "tests": tests}, indent=2, default=str) + "\n")
    print(f"wrote {len(tests)} tests to {args.out}")


if __name__ == "__main__":
    main()
