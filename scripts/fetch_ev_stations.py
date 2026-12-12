#!/usr/bin/env python3
"""
Fetch and normalize EV station data from an authorized JSON endpoint.

Required environment variables:
  EV_STATIONS_SOURCE_URL       Authorized JSON endpoint
  EV_STATIONS_SYNC_ENABLED     Set to "true" to enable fetching

Optional:
  EV_STATIONS_OUTPUT_DIR       Output directory (default: data/ev-stations)
  EV_STATIONS_SOURCE_NAME      Source label (default: external_json)
  EV_STATIONS_TIMEOUT          Request timeout in seconds (default: 30)

This script uses a descriptive User-Agent and standard JSON request headers.
It does not attempt to bypass authentication, bot protection, or access controls.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


USER_AGENT = "EV-Station-Data-Sync/1.1 (+https://github.com/)"
DEFAULT_OUTPUT_DIR = Path("data/ev-stations")


def log(message: str) -> None:
    print(message, flush=True)


def fetch_json(url: str, timeout: int) -> Any:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    request = urllib.request.Request(url, headers=headers, method="GET")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read()
            log(f"Source HTTP status: {status}")
            return json.loads(body.decode("utf-8-sig"))

    except urllib.error.HTTPError as exc:
        response_body = exc.read(1500).decode("utf-8", errors="replace")
        log(f"ERROR: Source returned HTTP {exc.code} {exc.reason}.")
        log(f"Response headers: {dict(exc.headers.items()) if exc.headers else '{}'}")
        if response_body:
            log("Response body (first 1500 characters):")
            log(response_body)

        if exc.code == 403:
            raise RuntimeError(
                "HTTP 403 Forbidden: the source server denied this request. "
                "This is an access-control decision at the source, not a JSON parsing "
                "problem. Confirm that automated retrieval is permitted and ask the "
                "provider for an approved API endpoint, credentials, or allowlisting. "
                "This script will not try to bypass the restriction."
            ) from exc

        if exc.code in (401,):
            raise RuntimeError(
                "HTTP 401 Unauthorized: the source requires approved authentication."
            ) from exc

        raise RuntimeError(f"Could not retrieve source JSON: HTTP {exc.code}.") from exc

    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error while retrieving source JSON: {exc.reason}") from exc

    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Source response is not valid JSON: {exc}") from exc


def normalize_record(row: list[Any], index: int, source_name: str) -> dict[str, Any]:
    # Source array positions are 1-based in the source documentation.
    # Unconfirmed/unknown fields are retained in raw_row and are not interpreted.
    if len(row) < 11:
        raise ValueError(
            f"Station record #{index} has {len(row)} fields; expected at least 11."
        )

    try:
        latitude = float(row[9]) if row[9] not in (None, "") else None
        longitude = float(row[10]) if row[10] not in (None, "") else None
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Station record #{index} has invalid coordinates: "
            f"lat={row[9]!r}, lon={row[10]!r}"
        ) from exc

    # Keep the source's field 7 as a candidate flag only; its meaning is not confirmed.
    dc_candidate = row[6] if len(row) > 6 else None
    if dc_candidate not in (0, 1, "0", "1", None):
        dc_candidate = None

    return {
        "name": row[0],
        "province": row[1],
        "address": row[2],
        "power": row[3],
        "connector_count": row[4],
        "has_dc_candidate": (
            bool(int(dc_candidate)) if dc_candidate not in (None, "") else None
        ),
        "provider": row[7] if len(row) > 7 else None,
        "latitude": latitude,
        "longitude": longitude,
        "source": source_name,
        "source_record_index": index,
        # Preserve the original record because some positional fields are undocumented.
        "raw_row": row,
    }


def validate_payload(payload: Any) -> list[list[Any]]:
    if not isinstance(payload, dict):
        raise ValueError("Expected the source JSON root to be an object.")
