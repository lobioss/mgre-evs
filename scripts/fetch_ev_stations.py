#!/usr/bin/env python3
"""
Fetch EV station data provider's EV station JSON and write:
  data/ev-stations/stations.raw.json
  data/ev-stations/stations.normalized.json
  data/ev-stations/metadata.json

Important:
- Automated retrieval/reuse must be permitted by the source owner.
- Positional fields with unknown meanings are preserved, not guessed.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

URL = os.getenv("EV_STATIONS_SOURCE_URL", "").strip()
OUT_DIR = Path("data/ev-stations")
USER_AGENT = "EV-Station-Data-Sync/1.0 (+https://github.com/)"


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        tmp.write(content)
        temp_name = tmp.name
    os.replace(temp_name, path)


def as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def normalize_record(row: list, row_number: int) -> dict:
    # EV station data provider's `s` array is positional. Field numbers below are 1-based.
    # Fields 6, 9, 12 and 13 are retained as raw values because their
    # meanings have not been verified.
    def get(one_based_index):
        idx = one_based_index - 1
        return row[idx] if len(row) > idx else None

    lat = as_number(get(10))
    lon = as_number(get(11))
    if lat is not None and not (-90 <= lat <= 90):
        lat = None
    if lon is not None and not (-180 <= lon <= 180):
        lon = None

    dc_raw = get(7)
    dc_candidate = dc_raw if dc_raw in (0, 1) else None

    return {
        "source": "external_json",
        "source_row": row_number,
        "name": get(1),
        "province": get(2),
        "address": get(3),
        "max_power_kw": as_number(get(4)),
        "connector_count": as_number(get(5)),
        # Tentative only: EV station data provider field 7 appears to be a DC indicator,
        # but this has not been confirmed by the data owner.
        "has_dc_candidate": (dc_candidate == 1) if dc_candidate is not None else None,
        "provider": get(8),
        "latitude": lat,
        "longitude": lon,
        "unmapped_fields": {
            "field_6": get(6),
            "field_9": get(9),
            "field_12": get(12),
            "field_13": get(13),
        },
        # Keep the complete original row to avoid losing source information.
        "raw_record": row,
    }


def main() -> None:
    if os.getenv("EV_STATIONS_SYNC_ENABLED", "").strip().lower() != "true":
        fail(
            "Sync is disabled. Set the GitHub repository variable "
            "EV_STATIONS_SYNC_ENABLED=true only after confirming permission "
            "for automated retrieval and reuse with EV station data provider."
        )

    if not URL:
        fail("Set EV_STATIONS_SOURCE_URL to an authorized EV station JSON endpoint.")

    request = Request(
        URL,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=30) as response:
            status = response.status
            body = response.read()
    except Exception as exc:
        fail(f"Could not retrieve source JSON: {exc}")

    if status != 200:
        fail(f"Unexpected HTTP status: {status}")

    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except Exception as exc:
        fail(f"Response is not valid UTF-8 JSON: {exc}")

    if not isinstance(payload, dict):
        fail("Top-level JSON must be an object.")

    rows = payload.get("s")
    if not isinstance(rows, list) or not rows:
        fail("Expected non-empty array at JSON key 's'.")

    valid_rows = []
    for i, row in enumerate(rows, start=1):
        if not isinstance(row, list):
            continue
        # Need at least name, provider and coordinate positions.
        if len(row) < 11:
            continue
        valid_rows.append(row)

    if len(valid_rows) < 100:
        fail(
            f"Only {len(valid_rows)} usable station rows found; "
            "refusing to overwrite existing data."
        )

    normalized = [
        normalize_record(row, i)
        for i, row in enumerate(rows, start=1)
        if isinstance(row, list) and len(row) >= 11
    ]

    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    raw_output = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    normalized_payload = {
        "source": "EV station data provider",
        "source_url": URL,
        "source_updated": payload.get("updated"),
        "price_date": payload.get("priceDate"),
        "fetched_at_utc": fetched_at,
        "station_count": len(normalized),
        "stations": normalized,
    }
    normalized_output = (
        json.dumps(normalized_payload, ensure_ascii=False, indent=2) + "\n"
    )

    metadata = {
        "source": "EV station data provider",
        "source_url": URL,
        "source_updated": payload.get("updated"),
        "price_date": payload.get("priceDate"),
        "fetched_at_utc": fetched_at,
        "http_status": status,
        "response_bytes": len(body),
        "raw_station_rows": len(rows),
        "normalized_station_rows": len(normalized),
        "note": (
            "Field 7 is represented only as has_dc_candidate and remains "
            "tentative. Fields 6, 9, 12 and 13 are preserved without "
            "assigning meanings."
        ),
    }

    atomic_write(OUT_DIR / "stations.raw.json", raw_output)
    atomic_write(OUT_DIR / "stations.normalized.json", normalized_output)
    atomic_write(
        OUT_DIR / "metadata.json",
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
    )

    print(
        f"Updated {len(normalized)} stations "
        f"(source updated: {payload.get('updated')}, fetched: {fetched_at})."
    )


if __name__ == "__main__":
    main()
