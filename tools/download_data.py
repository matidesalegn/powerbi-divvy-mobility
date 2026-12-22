"""Download the public files the reference pipeline reads: Divvy monthly trip zips and the
NOAA GHCN-Daily file for Chicago O'Hare. Each zip's CSV is extracted to <data>/divvy_csv/<yyyymm>.csv,
named by the zip, because one archive holds a CSV with the wrong month in its name.

Usage:  python tools/download_data.py --data data --months 202501 202502 ...
"""
from __future__ import annotations

import argparse
import urllib.request
import zipfile
from pathlib import Path

DIVVY = "https://divvy-tripdata.s3.amazonaws.com/"
NOAA = "https://noaa-ghcn-pds.s3.amazonaws.com/csv/by_station/USW00094846.csv"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=Path("data"))
    ap.add_argument("--months", nargs="+", required=True)
    args = ap.parse_args()
    zips, csvs = args.data / "divvy", args.data / "divvy_csv"
    zips.mkdir(parents=True, exist_ok=True)
    csvs.mkdir(parents=True, exist_ok=True)
    for ym in args.months:
        z = zips / f"{ym}-divvy-tripdata.zip"
        if not z.exists():
            urllib.request.urlretrieve(DIVVY + z.name, z)
        with zipfile.ZipFile(z) as archive:
            name = next(n for n in archive.namelist() if n.lower().endswith(".csv") and "__MACOSX" not in n)
            (csvs / f"{ym}.csv").write_bytes(archive.read(name))
        print(f"{ym}: {name}")
    w = args.data / "USW00094846.csv"
    if not w.exists():
        urllib.request.urlretrieve(NOAA, w)
    print("weather:", w)


if __name__ == "__main__":
    main()
