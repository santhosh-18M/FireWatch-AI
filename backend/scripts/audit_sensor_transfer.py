"""
FireWatch — Generic VIIRS Sensor-Transfer Audit
================================================

Purpose
-------
Audit whether the frozen FireWatch V1 classifier, developed from S-NPP VIIRS
archive data, behaves consistently when operational FIRMS observations come
from NOAA-21 VIIRS.

This is a diagnostic only:
- NO retraining
- NO threshold changes
- NO database writes
- NO hardcoded location
- NO hardcoded hotspot pair
- uses NASA FIRMS Area API
- compares matched S-NPP and NOAA-21 observations
- uses the existing frozen production feature builder/classifier

Important limitation
--------------------
Each sensor observes the Earth at different overpass times/geometry. A matched
pair is therefore "nearby in space and time", not the same physical measurement.
Differences do not automatically mean one sensor or the model is wrong.

Usage
-----
Most recent data:
    py scripts/audit_sensor_transfer.py

Explicit date:
    py scripts/audit_sensor_transfer.py --date 2026-09-22

Optional:
    py scripts/audit_sensor_transfer.py --days 2 --date 2026-09-22
    py scripts/audit_sensor_transfer.py --max-distance-km 1.0 --max-time-minutes 180

Environment
-----------
NASA_FIRMS_API_KEY or FIRMS_API_KEY must be configured.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import os
import statistics
import sys
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Standalone scripts do not automatically inherit values from backend/.env.
# Load the same FireWatch environment file used by the backend.
load_dotenv(BACKEND_DIR / ".env")

AREA = "68,6,98,38"
SOURCE_A = "VIIRS_SNPP_NRT"
SOURCE_B = "VIIRS_NOAA21_NRT"
EARTH_RADIUS_KM = 6371.0088


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit S-NPP -> NOAA-21 transfer for FireWatch."
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Optional FIRMS start date YYYY-MM-DD. Omit for most recent data.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=2,
        help="NASA FIRMS day range, 1..5. Default: 2.",
    )
    parser.add_argument(
        "--max-distance-km",
        type=float,
        default=1.0,
        help="Maximum spatial distance for a cross-sensor pair. Default: 1.0 km.",
    )
    parser.add_argument(
        "--max-time-minutes",
        type=float,
        default=180.0,
        help="Maximum acquisition-time difference for a pair. Default: 180 min.",
    )
    return parser.parse_args()


def optional_float(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def parse_acquired_at(row: dict[str, Any]) -> datetime:
    date_text = str(row.get("acq_date", "")).strip()
    time_text = str(row.get("acq_time", "")).strip().zfill(4)
    return datetime.strptime(
        f"{date_text} {time_text}",
        "%Y-%m-%d %H%M",
    ).replace(tzinfo=timezone.utc)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2.0) ** 2
    )
    return EARTH_RADIUS_KM * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


async def fetch_source(
    client: httpx.AsyncClient,
    key: str,
    source: str,
    days: int,
    date_text: str | None,
) -> list[dict[str, str]]:
    url = (
        "https://firms.modaps.eosdis.nasa.gov"
        f"/api/area/csv/{key}/{source}/{AREA}/{days}"
    )
    if date_text:
        url += f"/{date_text}"

    response = await client.get(url)
    response.raise_for_status()

    rows = list(csv.DictReader(StringIO(response.text)))

    valid = []
    for row in rows:
        try:
            lat = float(row["latitude"])
            lng = float(row["longitude"])
            acquired = parse_acquired_at(row)
        except (KeyError, TypeError, ValueError):
            continue

        item = dict(row)
        item["_lat"] = lat
        item["_lng"] = lng
        item["_dt"] = acquired
        valid.append(item)

    return valid


def match_rows(
    snpp: list[dict[str, Any]],
    noaa21: list[dict[str, Any]],
    max_distance_km: float,
    max_time_minutes: float,
) -> list[dict[str, Any]]:
    """
    Greedy one-to-one nearest match using normalized spatial/time cost.
    Candidate generation uses coarse bins first to avoid O(N*M).
    """
    cell_deg = max(max_distance_km / 111.0 * 1.5, 0.01)
    time_bin_seconds = max(max_time_minutes * 60.0, 3600.0)

    index: dict[tuple[int, int, int], list[int]] = {}

    for j, row in enumerate(noaa21):
        lat_bin = int(math.floor(row["_lat"] / cell_deg))
        lng_bin = int(math.floor(row["_lng"] / cell_deg))
        time_bin = int(row["_dt"].timestamp() // time_bin_seconds)
        index.setdefault((lat_bin, lng_bin, time_bin), []).append(j)

    candidates = []

    for i, a in enumerate(snpp):
        lat_bin = int(math.floor(a["_lat"] / cell_deg))
        lng_bin = int(math.floor(a["_lng"] / cell_deg))
        time_bin = int(a["_dt"].timestamp() // time_bin_seconds)

        nearby_indices = set()
        for dlat in (-1, 0, 1):
            for dlng in (-1, 0, 1):
                for dtb in (-1, 0, 1):
                    nearby_indices.update(
                        index.get(
                            (lat_bin + dlat, lng_bin + dlng, time_bin + dtb),
                            [],
                        )
                    )

        for j in nearby_indices:
            b = noaa21[j]
            minutes = abs((b["_dt"] - a["_dt"]).total_seconds()) / 60.0
            if minutes > max_time_minutes:
                continue

            distance = haversine_km(
                a["_lat"], a["_lng"], b["_lat"], b["_lng"]
            )
            if distance > max_distance_km:
                continue

            cost = (
                distance / max_distance_km
                + minutes / max_time_minutes
            )
            candidates.append((cost, distance, minutes, i, j))

    candidates.sort()

    used_a = set()
    used_b = set()
    matches = []

    for _, distance, minutes, i, j in candidates:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        matches.append(
            {
                "snpp": snpp[i],
                "noaa21": noaa21[j],
                "distance_km": distance,
                "time_minutes": minutes,
            }
        )

    return matches


def row_value(row: dict[str, Any], *names: str) -> float | None:
    for name in names:
        value = optional_float(row.get(name))
        if value is not None:
            return value
    return None


def raw_confidence(row: dict[str, Any]) -> str | None:
    value = row.get("confidence")
    if value is None:
        return None
    return str(value).strip().lower()


def hotspot_payload(row: dict[str, Any], source: str) -> dict[str, Any]:
    acquired = row["_dt"]
    lat = float(row["_lat"])
    lng = float(row["_lng"])
    acq_time = acquired.strftime("%H%M")
    satellite = str(row.get("satellite") or source)

    return {
        # Deliberately not an existing DB ID: production feature building
        # will use API values and causal DB history relative to acquiredAt.
        "id": (
            f"AUDIT-{source}-{acquired.strftime('%Y-%m-%d')}-"
            f"{acq_time}-{lat:.5f}-{lng:.5f}"
        ),
        "lat": lat,
        "lng": lng,
        "brightness": row_value(row, "bright_ti4", "brightness"),
        "frp": row_value(row, "frp"),
        "scan": row_value(row, "scan"),
        "track": row_value(row, "track"),
        "rawConfidence": raw_confidence(row),
        "acquiredAt": acquired.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def median_abs(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def summarize_numeric(
    matches: list[dict[str, Any]],
    name: str,
    getter,
) -> None:
    diffs = []
    abs_diffs = []
    relative = []

    for match in matches:
        a, b = getter(match["snpp"], match["noaa21"])
        if a is None or b is None:
            continue
        d = b - a
        diffs.append(d)
        abs_diffs.append(abs(d))
        if abs(a) > 1e-12:
            relative.append(abs(d) / abs(a) * 100.0)

    if not diffs:
        print(f"{name:<24} no paired numeric values")
        return

    print(
        f"{name:<24}"
        f"n={len(diffs):>5}  "
        f"median Δ={statistics.median(diffs):>9.3f}  "
        f"median |Δ|={statistics.median(abs_diffs):>9.3f}  "
        f"median |%Δ|={fmt(statistics.median(relative) if relative else None, 2):>8}%"
    )


async def main_async() -> None:
    args = parse_args()

    if not 1 <= args.days <= 5:
        raise RuntimeError("--days must be between 1 and 5.")

    if args.max_distance_km <= 0:
        raise RuntimeError("--max-distance-km must be > 0.")

    if args.max_time_minutes <= 0:
        raise RuntimeError("--max-time-minutes must be > 0.")

    if args.date:
        datetime.strptime(args.date, "%Y-%m-%d")

    key = os.getenv("NASA_FIRMS_API_KEY") or os.getenv("FIRMS_API_KEY")
    if not key:
        raise RuntimeError(
            "NASA_FIRMS_API_KEY or FIRMS_API_KEY is not configured."
        )

    print("=" * 100)
    print("FIREWATCH — GENERIC VIIRS SENSOR-TRANSFER AUDIT")
    print("=" * 100)
    print(f"Area:               {AREA}")
    print(f"Day range:          {args.days}")
    print(f"Start date:         {args.date or 'most recent'}")
    print(f"Sensor A:           {SOURCE_A}")
    print(f"Sensor B:           {SOURCE_B}")
    print(f"Max match distance: {args.max_distance_km:.2f} km")
    print(f"Max match time:     {args.max_time_minutes:.1f} min")
    print()

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=15.0)
    ) as client:
        snpp, noaa21 = await asyncio.gather(
            fetch_source(client, key, SOURCE_A, args.days, args.date),
            fetch_source(client, key, SOURCE_B, args.days, args.date),
        )

    print(f"S-NPP observations:  {len(snpp):,}")
    print(f"NOAA-21 observations:{len(noaa21):,}")

    matches = match_rows(
        snpp,
        noaa21,
        args.max_distance_km,
        args.max_time_minutes,
    )

    print(f"Matched pairs:       {len(matches):,}")
    print()

    if not matches:
        print(
            "No cross-sensor pairs satisfied the requested space/time limits. "
            "Try a larger day window or cautiously increase the matching limits."
        )
        return

    distances = [m["distance_km"] for m in matches]
    times = [m["time_minutes"] for m in matches]

    print("MATCH QUALITY")
    print("-" * 100)
    print(f"Median distance:     {statistics.median(distances):.3f} km")
    print(f"95th pct distance:   {np_percentile(distances, 95):.3f} km")
    print(f"Median time gap:     {statistics.median(times):.1f} min")
    print(f"95th pct time gap:   {np_percentile(times, 95):.1f} min")
    print()

    print("MEASUREMENT TRANSFER")
    print("-" * 100)
    summarize_numeric(
        matches,
        "brightness/TI4 (K)",
        lambda a, b: (
            row_value(a, "bright_ti4", "brightness"),
            row_value(b, "bright_ti4", "brightness"),
        ),
    )
    summarize_numeric(
        matches,
        "bright_ti5/T31 (K)",
        lambda a, b: (
            row_value(a, "bright_ti5", "bright_t31"),
            row_value(b, "bright_ti5", "bright_t31"),
        ),
    )
    summarize_numeric(
        matches,
        "FRP (MW)",
        lambda a, b: (row_value(a, "frp"), row_value(b, "frp")),
    )
    summarize_numeric(
        matches,
        "scan",
        lambda a, b: (row_value(a, "scan"), row_value(b, "scan")),
    )
    summarize_numeric(
        matches,
        "track",
        lambda a, b: (row_value(a, "track"), row_value(b, "track")),
    )

    conf_pairs = [
        (raw_confidence(m["snpp"]), raw_confidence(m["noaa21"]))
        for m in matches
    ]
    conf_pairs = [(a, b) for a, b in conf_pairs if a is not None and b is not None]
    conf_agree = (
        sum(a == b for a, b in conf_pairs) / len(conf_pairs)
        if conf_pairs else None
    )
    print(
        f"{'confidence category':<24}"
        f"n={len(conf_pairs):>5}  "
        f"exact agreement={fmt(conf_agree * 100 if conf_agree is not None else None, 2)}%"
    )
    print()

    # -----------------------------------------------------
    # FROZEN MODEL AUDIT
    # -----------------------------------------------------
    from services import live_ml_service as ml

    evaluated = []
    failures = 0

    for match in matches:
        try:
            a_payload = hotspot_payload(match["snpp"], SOURCE_A)
            b_payload = hotspot_payload(match["noaa21"], SOURCE_B)

            # Build/classify through production code. No writes occur here.
            a_result = ml.classify_live_hotspot(a_payload)
            b_result = ml.classify_live_hotspot(b_payload)

            evaluated.append(
                {
                    "match": match,
                    "a": a_result,
                    "b": b_result,
                }
            )
        except Exception:
            failures += 1

    print("FROZEN MODEL TRANSFER")
    print("-" * 100)
    print(f"Successfully evaluated pairs: {len(evaluated):,}")
    print(f"Evaluation failures:          {failures:,}")

    if not evaluated:
        print("No matched pairs could be evaluated by the frozen model.")
        return

    class_agreement = sum(
        item["a"]["sourceClass"] == item["b"]["sourceClass"]
        for item in evaluated
    ) / len(evaluated)

    industrial_diffs = [
        abs(
            item["a"]["probabilities"]["industrialFireCandidate"]
            - item["b"]["probabilities"]["industrialFireCandidate"]
        )
        for item in evaluated
    ]

    natural_diffs = [
        abs(
            item["a"]["probabilities"]["naturalVegetationFire"]
            - item["b"]["probabilities"]["naturalVegetationFire"]
        )
        for item in evaluated
    ]

    other_diffs = [
        abs(
            item["a"]["probabilities"]["otherUncertain"]
            - item["b"]["probabilities"]["otherUncertain"]
        )
        for item in evaluated
    ]

    print(f"Argmax source-class agreement: {class_agreement * 100.0:.2f}%")
    print(
        "Median |Industrial probability difference|: "
        f"{statistics.median(industrial_diffs) * 100.0:.2f} percentage points"
    )
    print(
        "95th pct |Industrial probability difference|: "
        f"{np_percentile(industrial_diffs, 95) * 100.0:.2f} percentage points"
    )
    print(
        "Median |Natural probability difference|: "
        f"{statistics.median(natural_diffs) * 100.0:.2f} percentage points"
    )
    print(
        "Median |Other probability difference|: "
        f"{statistics.median(other_diffs) * 100.0:.2f} percentage points"
    )

    temporal_agreement = sum(
        item["a"]["temporalStatus"] == item["b"]["temporalStatus"]
        for item in evaluated
    ) / len(evaluated)

    print(f"Temporal-status agreement:     {temporal_agreement * 100.0:.2f}%")
    print()

    disagreements = [
        item for item in evaluated
        if item["a"]["sourceClass"] != item["b"]["sourceClass"]
    ]

    disagreements.sort(
        key=lambda item: abs(
            item["a"]["probabilities"]["industrialFireCandidate"]
            - item["b"]["probabilities"]["industrialFireCandidate"]
        ),
        reverse=True,
    )

    print("LARGEST SOURCE-CLASS DISAGREEMENTS")
    print("-" * 100)

    if not disagreements:
        print("None among the matched/evaluated pairs.")
    else:
        for rank, item in enumerate(disagreements[:15], 1):
            m = item["match"]
            print(
                f"{rank:>2}. distance={m['distance_km']:.3f} km, "
                f"time={m['time_minutes']:.1f} min"
            )
            print(
                f"    S-NPP:   {item['a']['label']} | "
                f"Industrial={item['a']['probabilities']['industrialFireCandidate']*100:.2f}%"
            )
            print(
                f"    NOAA-21: {item['b']['label']} | "
                f"Industrial={item['b']['probabilities']['industrialFireCandidate']*100:.2f}%"
            )

    print()
    print("=" * 100)
    print("METHODOLOGY")
    print("=" * 100)
    print("Hardcoded location:      NO")
    print("Hardcoded hotspot pair:  NO")
    print("Database writes:         NO")
    print("Model retrained:         NO")
    print("Threshold changed:       NO")
    print("Frozen production model: YES")
    print()
    print(
        "CAUTION: cross-sensor matches are nearby observations, not identical "
        "physical measurements. This audit measures operational transfer "
        "consistency; it does not prove sensor equivalence."
    )


def np_percentile(values: list[float], percentile: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * percentile / 100.0
    lower = int(math.floor(pos))
    upper = int(math.ceil(pos))
    if lower == upper:
        return ordered[lower]
    fraction = pos - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


if __name__ == "__main__":
    asyncio.run(main_async())
