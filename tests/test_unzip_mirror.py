"""The Power Query function fnUnzipFirstCsv, mirrored line by line in Python.

Power Query cannot run outside Power BI, so the byte offsets the M code reads are tested here
against real Divvy archives. Each step names the M step it mirrors.

Set DIVVY_ZIP_DIR to a folder of downloaded Divvy zip files (make data downloads them);
without it the tests download one small archive from the public bucket.
"""
from __future__ import annotations

import os
import struct
import urllib.request
import zipfile
import zlib
from pathlib import Path

import pytest

BUCKET = "https://divvy-tripdata.s3.amazonaws.com/"


def u16(b: bytes, off: int) -> int:  # U16 in M
    return struct.unpack_from("<H", b, off)[0]


def u32(b: bytes, off: int) -> int:  # U32 in M
    return struct.unpack_from("<I", b, off)[0]


def unzip_first_csv(data: bytes) -> bytes:
    size = len(data)  # Size
    eocd = size - 22  # Eocd
    assert u32(data, eocd) == 101010256, "zip has a comment or is not a zip"  # CheckedEocd
    entry_count = u16(data, eocd + 10)  # EntryCount
    cd_size = u32(data, eocd + 12)  # CdSize
    cd_offset = u32(data, eocd + 16)  # CdOffset
    cd = data[cd_offset : cd_offset + cd_size]  # Cd
    entries, pos = [], 0  # Entries (List.Generate)
    for _ in range(entry_count):
        name_len = u16(cd, pos + 28)
        entries.append(
            {
                "Method": u16(cd, pos + 10),
                "CompressedSize": u32(cd, pos + 20),
                "LocalOffset": u32(cd, pos + 42),
                "Name": cd[pos + 46 : pos + 46 + name_len].decode("utf-8"),
            }
        )
        pos += 46 + name_len + u16(cd, pos + 30) + u16(cd, pos + 32)
    csv_entry = next(e for e in entries if e["Name"].lower().endswith(".csv") and "__MACOSX" not in e["Name"])  # CsvEntry
    lo = csv_entry["LocalOffset"]
    start = lo + 30 + u16(data, lo + 26) + u16(data, lo + 28)  # DataStart
    raw = data[start : start + csv_entry["CompressedSize"]]  # Data
    if csv_entry["Method"] == 8:  # Binary.Decompress(Data, Compression.Deflate) = raw deflate
        return zlib.decompress(raw, -15)
    return raw


def archives() -> list[Path]:
    folder = os.environ.get("DIVVY_ZIP_DIR")
    if folder:
        files = sorted(Path(folder).glob("*-divvy-tripdata.zip"))
        if files:
            return files
    target = Path(os.environ.get("TMPDIR", "/tmp")) / "202501-divvy-tripdata.zip"
    if not target.exists():
        try:
            urllib.request.urlretrieve(BUCKET + target.name, target)
        except OSError as ex:  # pragma: no cover
            pytest.skip(f"cannot download a sample archive: {ex}")
    return [target]


@pytest.mark.parametrize("path", archives(), ids=lambda p: p.name)
def test_mirror_matches_zipfile(path: Path) -> None:
    data = path.read_bytes()
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv") and "__MACOSX" not in n)
        expected = z.read(name)
    got = unzip_first_csv(data)
    assert got == expected
    assert got.startswith(b'"ride_id","rideable_type","started_at"')


def test_eocd_signature_constant() -> None:
    assert 0x06054B50 == 101010256
