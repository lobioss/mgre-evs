#!/usr/bin/env python3
"""Fetch and normalize EV station JSON from an authorized source endpoint.

Required GitHub Actions variables:
  EV_STATIONS_SYNC_ENABLED=true
  EV_STATIONS_SOURCE_URL=https://...

Optional GitHub Actions secret:
  EV_STATIONS_API_TOKEN
    Used as an Authorization: Bearer header only when the source provider
    explicitly supplies a token for this endpoint.

The script does not bypass bot protection, authentication, IP restrictions,
or any other access controls. HTTP 403 is reported as a source-side denial.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_OUTPUT_DIR = Path("data/ev-stations")
USER_AGENT = "EV-Station-Data-Sync/2.0 (+https://github.com/)"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def log(message: str) -> None:
    print(message, flush=True)


def fetch_json(url: str, timeout: int, retries: int) -> tuple[Any, bytes]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }

    # Only use a token if the source owner has explicitly provided one.
    token = os.getenv("EV_STATIONS_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(retries + 1):
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                log(f"Source HTTP status: {response.status}")
                log(f"Received {len(body)} bytes.")
                try:
                    payload = json.loads(body.decode("utf-8-sig"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"Source response is not valid UTF-8 JSON: {exc}") from exc
                return payload, body

        except urllib.error.HTTPError as exc:
            response_body = exc.read(2000).decode("utf-8", errors="replace")
            log(f"Source HTTP error: {exc.code} {exc.reason}")
            log(f"Response headers: {dict(exc.headers.items()) if exc.headers else {}}")
            if response_body:
                log("Response body preview (up to 2000 chars):")
                log(response_body)

            if exc.code == 403:
                raise RuntimeError(
                    "HTTP 403 Forbidden: the source server denied this request. "
                    "The endpoint may restrict automated access, require approved "
                    "authentication, or require provider-side allowlisting. Ask the "
                    "source owner for an approved API/access method. No bypass is attempted."
                ) from exc

            if exc.code == 401:
                raise RuntimeError(
                    "HTTP 401 Unauthorized: ask the source owner for approved credentials. "
                    "If they provide a Bearer token, store it as the EV_STATIONS_API_TOKEN secret."
                ) from exc

            if exc.code not in RETRYABLE_STATUS or attempt >= retries:
                raise RuntimeError(f"Could not retrieve source JSON: HTTP {exc.code}.") from exc

            wait_seconds = min(2 ** attempt, 30)
            log(f"Temporary HTTP {exc.code}; retrying in {wait_seconds}s "
                f"({attempt + 1}/{retries}).")
            time.sleep(wait_seconds)

        except urllib.error.URLError as exc:
            if attempt >= retries:
                raise RuntimeError(f"Network error retrieving source JSON: {exc.reason}") from exc
            wait_seconds = min(2 ** attempt, 30)
            log(f"Temporary network error: {exc.reason}; retrying in {wait_seconds}s.")
            time.sleep(wait_seconds)

    raise RuntimeError("Fetch failed after retries.")


def validate_payload(payload: Any) -> list[list[Any]]:
    if not isinstance(payload, dict):
        raise ValueError("Expected the JSON root to be an object.")

    rows = payload.get("s")
    if not isinstance(rows, list):
        raise ValueError("Expected JSON property 's' to be an array.")

    if len(rows) < 100:
        raise ValueError(
            f"Only {len(rows)} records found; expected at least 100. "
            "Refusing to publish a possibly incomplete dataset."
        )

    for index, row in enumerate(rows, start=1):
        if not isinstance(row, list):
            raise ValueError(f"Record #{index} is not an array.")
        if len(row) < 11:
            raise ValueError(
                f"Record #{index} has {len(row)} fields; expected at least 11."
            )
        try:
            if row[9] not in (None, ""):
                float(row[9])
            if row[10] not in (None, ""):
                float(row[10])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Record #{index} has invalid latitude/longitude.") from exc

    return rows


def normalize_record(row: list[Any], index: int, source_name: str) -> dict[str, Any]:
    dc_candidate = row[6] if len(row) > 6 else None
    if dc_candidate not in (0, 1, "0", "1", None, ""):
        dc_candidate = None

    return {
        "name": row[0],
        "province": row[1],
        "address": row[2],
        "power": row[3],
        "connector_count": row[4],
        # Field 7 is not confirmed; preserve it as a candidate only.
        "has_dc_candidate": (
            bool(int(dc_candidate)) if dc_candidate not in (None, "") else None
        ),
        "provider": row[7] if len(row) > 7 else None,
        "latitude": float(row[9]) if row[9] not in (None, "") else None,
        "longitude": float(row[10]) if row[10] not in (None, "") else None,
        "source": source_name,
        "source_record_index": index,
        # Keep undocumented positional values intact for future schema review.
        "raw_row": row,
    }


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(path)


def main() -> int:
    if os.getenv("EV_STATIONS_SYNC_ENABLED", "").strip().lower() != "true":
        log("ERROR: Sync is disabled. Set repository variable EV_STATIONS_SYNC_ENABLED=true.")
        return 1

    url = os.getenv("EV_STATIONS_SOURCE_URL", "").strip()
    if not url.startswith(("https://", "http://")):
        log("ERROR: EV_STATIONS_SOURCE_URL is missing or is not an HTTP(S) URL.")
        return 1

    try:
        timeout = int(os.getenv("EV_STATIONS_TIMEOUT", "30"))
        retries = int(os.getenv("EV_STATIONS_RETRIES", "2"))
        if timeout < 1 or retries < 0 or retries > 5:
            raise ValueError
    except ValueError:
        log("ERROR: EV_STATIONS_TIMEOUT must be positive and EV_STATIONS_RETRIES must be 0-5.")
        return 1

    output_dir = Path(os.getenv("EV_STATIONS_OUTPUT_DIR", str(DEFAULT_OUTPUT_DIR)))
    source_name = os.getenv("EV_STATIONS_SOURCE_NAME", "external_json").strip()
    fetched_at = datetime.now(timezone.utc).isoformat()

    log(f"Starting EV station sync. Output directory: {output_dir}")
    log(f"Source host: {urllib.request.urlparse(url).hostname if hasattr(urllib.request, 'urlparse') else url.split('/')[2]}")

    try:
        payload, raw_bytes = fetch_json(url, timeout, retries)
        rows = validate_payload(payload)
        normalized = [
            normalize_record(row, index, source_name)
            for index, row in enumerate(rows, start=1)
        ]

        metadata = {
            "source": source_name,
            "source_url": url,
            "fetched_at": fetched_at,
            "record_count": len(normalized),
            "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "schema_version": 1,
        }

        # Write only after fetch and validation have both succeeded.
        write_json(output_dir / "stations.raw.json", payload)
        write_json(output_dir / "stations.normalized.json", normalized)
        write_json(output_dir / "metadata.json", metadata)

        log(f"SUCCESS: fetched and normalized {len(normalized)} records.")
        log(f"Created: {output_dir / 'stations.raw.json'}")
        log(f"Created: {output_dir / 'stations.normalized.json'}")
        log(f"Created: {output_dir / 'metadata.json'}")
        return 0

    except (RuntimeError, ValueError, OSError) as exc:
        log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
