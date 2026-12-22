"""Reference pipeline: the same cleaning rules as the Power Query (M) code, written in DuckDB SQL.

The semantic model loads Divvy's monthly zip files straight from the public S3 bucket inside
Power BI. This script applies the identical rules outside Power BI so that DAX results from the
published model can be checked against numbers computed independently (see tests/dax_tests.json).

Usage:
    python tools/reference_pipeline.py --csv-dir data/divvy_csv --weather data/USW00094846.csv \
        --db data/reference.duckdb --start 2025-01-01 --end 2026-12-01
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import duckdb

# Keep in step with fnAreaKey (M) and Geo.AreaKey (DAX user-defined function).
AREA_SQL = """
CASE
    WHEN {lat} IS NULL OR {lng} IS NULL THEN 0
    WHEN {lat} >= 41.98 THEN 1
    WHEN {lat} >= 41.91 THEN 2
    WHEN {lat} >= 41.86 AND {lng} >= -87.66 THEN 3
    WHEN {lat} >= 41.83 AND {lng} < -87.66 THEN 4
    WHEN {lat} >= 41.75 THEN 5
    ELSE 6
END
"""

# Earth radius in km used by the M haversine as well.
EARTH_R = 6371.0


def build(con: duckdb.DuckDBPyConnection, csv_dir: Path, weather: Path, start: str, end: str) -> None:
    con.execute(
        f"""
        CREATE OR REPLACE TABLE raw AS
        SELECT * FROM read_csv('{csv_dir}/*.csv', header = true, all_varchar = true)
        """
    )
    con.execute(
        f"""
        CREATE OR REPLACE TABLE trips AS
        WITH typed AS (
            SELECT
                ride_id,
                rideable_type,
                member_casual,
                CAST(started_at AS TIMESTAMP) AS started_at,
                CAST(NULLIF(ended_at, '') AS TIMESTAMP) AS ended_at,
                NULLIF(start_station_id, '') AS start_station_id,
                NULLIF(start_station_name, '') AS start_station_name,
                NULLIF(end_station_id, '') AS end_station_id,
                NULLIF(end_station_name, '') AS end_station_name,
                CAST(NULLIF(start_lat, '') AS DOUBLE) AS start_lat,
                CAST(NULLIF(start_lng, '') AS DOUBLE) AS start_lng,
                CAST(NULLIF(end_lat, '') AS DOUBLE) AS end_lat,
                CAST(NULLIF(end_lng, '') AS DOUBLE) AS end_lng
            FROM raw
        ),
        in_range AS (
            SELECT * FROM typed
            WHERE started_at >= TIMESTAMP '{start}' AND started_at < TIMESTAMP '{end}'
        ),
        dedup AS (
            SELECT * FROM in_range
            QUALIFY row_number() OVER (PARTITION BY ride_id ORDER BY started_at) = 1
        ),
        valid AS (
            SELECT *, floor(epoch(ended_at - started_at))::BIGINT AS duration_sec
            FROM dedup
            WHERE ended_at IS NOT NULL AND end_lat IS NOT NULL AND end_lng IS NOT NULL
              AND floor(epoch(ended_at - started_at)) >= 60 AND floor(epoch(ended_at - started_at)) <= 86400
        ),
        shaped AS (
            SELECT
                CAST(started_at AS DATE) AS start_date,
                (hour(started_at) * 60 + minute(started_at))::BIGINT AS start_time_key,
                duration_sec,
                coalesce(start_station_id, 'DOCKLESS') AS start_station_id,
                coalesce(start_station_name, 'Dockless (no station)') AS start_station_name,
                coalesce(end_station_id, 'DOCKLESS') AS end_station_id,
                coalesce(end_station_name, 'Dockless (no station)') AS end_station_name,
                round(start_lat, 3) AS start_lat3,
                round(start_lng, 3) AS start_lng3,
                round(end_lat, 3) AS end_lat3,
                round(end_lng, 3) AS end_lng3,
                start_lat, start_lng, end_lat, end_lng,
                CASE WHEN member_casual = 'member' THEN 1 ELSE 0 END AS rider_bit,
                CASE WHEN rideable_type = 'electric_bike' THEN 1 ELSE 0 END AS bike_bit,
                (CASE WHEN start_station_id IS NULL THEN 2 ELSE 0 END)
                  + (CASE WHEN end_station_id IS NULL THEN 1 ELSE 0 END) AS docking_code,
                CASE WHEN start_station_id IS NOT NULL AND start_station_id = end_station_id THEN 1 ELSE 0 END AS round_trip
            FROM valid
        )
        SELECT
            start_date, start_time_key, duration_sec,
            start_station_id, start_station_name, end_station_id, end_station_name,
            start_lat3, start_lng3, end_lat3, end_lng3,
            CASE WHEN docking_code = 0 AND round_trip = 0 THEN round(
                2 * {EARTH_R} * asin(sqrt(
                    power(sin(radians(end_lat - start_lat) / 2), 2)
                    + cos(radians(start_lat)) * cos(radians(end_lat)) * power(sin(radians(end_lng - start_lng) / 2), 2)
                )), 3) END AS distance_km,
            {AREA_SQL.format(lat='round(start_lat, 3)', lng='round(start_lng, 3)')} AS start_area_key,
            {AREA_SQL.format(lat='round(end_lat, 3)', lng='round(end_lng, 3)')} AS end_area_key,
            1 + rider_bit * 16 + bike_bit * 8 + docking_code * 2 + round_trip AS trip_profile_key,
            rider_bit, bike_bit, docking_code, round_trip
        FROM shaped
        """
    )
    con.execute(
        f"""
        CREATE OR REPLACE TABLE weather AS
        WITH w AS (
            SELECT strptime(CAST("DATE" AS VARCHAR), '%Y%m%d')::DATE AS d, "ELEMENT" AS e,
                   CAST("DATA_VALUE" AS DOUBLE) AS v
            FROM read_csv('{weather}', header = true, all_varchar = true)
            WHERE "ELEMENT" IN ('TMAX', 'TMIN', 'PRCP', 'SNOW', 'AWND')
              AND coalesce("Q_FLAG", '') = ''
        )
        SELECT d AS date,
               max(v) FILTER (WHERE e = 'TMAX') / 10 AS tmax_c,
               max(v) FILTER (WHERE e = 'TMIN') / 10 AS tmin_c,
               max(v) FILTER (WHERE e = 'PRCP') / 10 AS prcp_mm,
               max(v) FILTER (WHERE e = 'SNOW') AS snow_mm,
               max(v) FILTER (WHERE e = 'AWND') / 10 AS wind_ms
        FROM w
        WHERE d >= DATE '{start}' AND d < DATE '{end}'
        GROUP BY d
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TABLE weather AS
        SELECT *, CASE WHEN coalesce(snow_mm, 0) >= 1 THEN 'Snow'
                       WHEN coalesce(prcp_mm, 0) >= 1 THEN 'Wet'
                       ELSE 'Dry' END AS day_type
        FROM weather
        """
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv-dir", type=Path, required=True)
    ap.add_argument("--weather", type=Path, required=True)
    ap.add_argument("--db", type=Path, default=Path("data/reference.duckdb"))
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default="2026-12-01")
    args = ap.parse_args()
    t0 = time.time()
    con = duckdb.connect(str(args.db))
    build(con, args.csv_dir, args.weather, args.start, args.end)
    raw = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    kept = con.execute("SELECT count(*) FROM trips").fetchone()[0]
    print(f"raw rows {raw:,}  kept trips {kept:,}  ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
