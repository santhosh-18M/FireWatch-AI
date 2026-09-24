"""
FireWatch — Leakage-Safe Historical Replay
===========================================

Replays a REAL stored NASA FIRMS observation through the existing frozen
FireWatch production classifier without retraining or modifying the database.

Target:
    Hazira-area observation
    2026-09-10
    approximately 21.10014, 72.63404

Causality:
    The production live_ml_service queries temporal history with
    acquired_at < target acquired_at. Therefore observations after the
    target timestamp cannot enter the temporal or thermal-change features.

Notes:
    - Uses the existing frozen 26-feature CatBoost model.
    - Uses the existing frozen probability calibrator and training medians.
    - Uses the same local OSM context files as production.
    - OSM context is the project's frozen/static geospatial context, not a
      historical reconstruction of OSM as it existed at the event time.
    - This is a historical replay, not an independent confirmation of fire cause.
"""

from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path
from typing import Any

# ------------------------------------------------------------
# PATH SETUP
# ------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DATABASE_PATH = BACKEND_DIR / "data" / "firewatch.db"

TARGET_DATE = "2026-09-10"
TARGET_LAT = 21.10014
TARGET_LNG = 72.63404
MAX_TARGET_DISTANCE_KM = 0.25

EARTH_RADIUS_KM = 6371.0088


# ------------------------------------------------------------
# HELPERS
# ------------------------------------------------------------

def haversine_km(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> float:
    lat1_r = math.radians(lat1)
    lat2_r = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)

    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1_r)
        * math.cos(lat2_r)
        * math.sin(dlng / 2.0) ** 2
    )

    return EARTH_RADIUS_KM * (
        2.0
        * math.atan2(
            math.sqrt(a),
            math.sqrt(1.0 - a),
        )
    )


def fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def pct(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100.0:.2f}%"


# ------------------------------------------------------------
# TARGET LOOKUP
# ------------------------------------------------------------

def find_target() -> sqlite3.Row:
    if not DATABASE_PATH.exists():
        raise FileNotFoundError(
            f"Database not found: {DATABASE_PATH}"
        )

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row

    try:
        rows = connection.execute(
            """
            SELECT
                id,
                hotspot_id,
                latitude,
                longitude,
                brightness,
                bright_ti5,
                frp,
                scan,
                track,
                confidence,
                raw_confidence,
                satellite,
                instrument,
                acquired_at
            FROM firms_observations
            WHERE substr(acquired_at, 1, 10) = ?
              AND latitude IS NOT NULL
              AND longitude IS NOT NULL
            ORDER BY acquired_at ASC, id ASC
            """,
            (TARGET_DATE,),
        ).fetchall()
    finally:
        connection.close()

    if not rows:
        raise RuntimeError(
            f"No FIRMS observations found on {TARGET_DATE}."
        )

    ranked = []

    for row in rows:
        distance = haversine_km(
            TARGET_LAT,
            TARGET_LNG,
            float(row["latitude"]),
            float(row["longitude"]),
        )
        ranked.append((distance, row))

    ranked.sort(key=lambda item: item[0])

    distance, row = ranked[0]

    if distance > MAX_TARGET_DISTANCE_KM:
        raise RuntimeError(
            "Closest observation on target date is "
            f"{distance:.3f} km away, exceeding the "
            f"{MAX_TARGET_DISTANCE_KM:.3f} km safety limit."
        )

    return row


# ------------------------------------------------------------
# MAIN
# ------------------------------------------------------------

def main() -> None:
    # Import the production implementation itself rather than
    # duplicating model or feature-building logic.
    from services import live_ml_service as ml

    print("=" * 88)
    print("FIREWATCH — LEAKAGE-SAFE HISTORICAL REPLAY")
    print("=" * 88)
    print(f"Database: {DATABASE_PATH}")
    print()

    target = find_target()

    target_distance = haversine_km(
        TARGET_LAT,
        TARGET_LNG,
        float(target["latitude"]),
        float(target["longitude"]),
    )

    print("REAL FIRMS TARGET")
    print("-" * 88)
    print(f"Hotspot ID:       {target['hotspot_id']}")
    print(f"Acquired:         {target['acquired_at']}")
    print(
        "Coordinate:       "
        f"{float(target['latitude']):.5f}, "
        f"{float(target['longitude']):.5f}"
    )
    print(f"Target distance:  {target_distance:.3f} km")
    print(f"Satellite:        {target['satellite']}")
    print(f"Instrument:       {target['instrument']}")
    print(f"Brightness:       {fmt(target['brightness'], 2)} K")
    print(f"FRP:              {fmt(target['frp'], 2)} MW")
    print(f"Raw confidence:   {target['raw_confidence']}")
    print()

    # Build the hotspot using the stored historical record.
    # Production code retrieves bright_ti5 and other raw fields from the
    # database using this exact hotspot_id.
    hotspot = {
        "id": str(target["hotspot_id"]),
        "lat": float(target["latitude"]),
        "lng": float(target["longitude"]),
        "brightness": target["brightness"],
        "frp": target["frp"],
        "scan": target["scan"],
        "track": target["track"],
        "rawConfidence": target["raw_confidence"],
        "acquiredAt": target["acquired_at"],
    }

    # --------------------------------------------------------
    # CAUSALITY AUDIT BEFORE INFERENCE
    # --------------------------------------------------------

    acquired_at = ml._parse_datetime(target["acquired_at"])

    candidates = ml._get_candidate_history(
        float(target["latitude"]),
        float(target["longitude"]),
        acquired_at,
    )

    exact_history = []

    for row in candidates:
        history_time = ml._parse_datetime(row["acquired_at"])

        if history_time >= acquired_at:
            raise RuntimeError(
                "CAUSALITY FAILURE: history query returned an "
                "observation at or after the target timestamp."
            )

        distance = ml._haversine_km(
            float(target["latitude"]),
            float(target["longitude"]),
            float(row["latitude"]),
            float(row["longitude"]),
        )

        if distance <= ml.TEMPORAL_RADIUS_KM:
            exact_history.append(row)

    future_or_equal = [
        row
        for row in exact_history
        if ml._parse_datetime(row["acquired_at"]) >= acquired_at
    ]

    if future_or_equal:
        raise RuntimeError(
            "CAUSALITY FAILURE: future/equal-time observations "
            "entered the exact local history."
        )

    print("CAUSALITY AUDIT")
    print("-" * 88)
    print("History rule:     acquired_at < target acquired_at")
    print(f"History window:   previous {ml.HISTORY_DAYS} days")
    print(f"Spatial radius:   <= {ml.TEMPORAL_RADIUS_KM:.1f} km")
    print(f"Candidate rows:   {len(candidates)}")
    print(f"Exact local rows: {len(exact_history)}")
    print("Future leakage:   NONE")
    print()

    # --------------------------------------------------------
    # EXACT PRODUCTION FEATURE VECTOR
    # --------------------------------------------------------

    X, metadata = ml.build_live_feature_vector(hotspot)

    if X.shape[1] != 26:
        raise RuntimeError(
            f"Expected 26 frozen predictors, got {X.shape[1]}."
        )

    print("FROZEN FEATURE CONTRACT")
    print("-" * 88)
    print(f"Feature count:    {X.shape[1]}")
    print(
        "Median-filled:    "
        f"{metadata['missingFeaturesFilledFromTrainingMedians']}"
    )
    print()

    temporal = metadata["temporalFeatures"]
    thermal = metadata["thermalChange"]
    osm = metadata["osmFeatures"]

    print("CAUSAL TEMPORAL FEATURES")
    print("-" * 88)
    print(f"Prior detections 3d:   {int(temporal['detections_3d'])}")
    print(f"Prior detections 7d:   {int(temporal['detections_7d'])}")
    print(f"Prior detections 10d:  {int(temporal['detections_10d'])}")
    print(f"Prior detections 30d:  {int(temporal['detections_30d'])}")
    print(
        "Distinct active days:  "
        f"{int(temporal['distinct_active_days_30d'])}"
    )
    print(
        "FRP/history ratio:     "
        f"{fmt(temporal['frp_ratio_to_history'], 4)}"
    )
    print(
        "Active-day fraction:   "
        f"{fmt(temporal['active_days_fraction_30d'], 4)}"
    )
    print(f"Temporal status:        {metadata['temporalStatus']}")
    print()

    print("FROZEN OSM MODEL CONTEXT")
    print("-" * 88)
    print(
        "Strong industrial:     "
        f"{fmt(osm['distance_to_strong_industrial_km'], 3)} km"
    )
    print(
        "Supporting industrial: "
        f"{fmt(osm['distance_to_supporting_industrial_km'], 3)} km"
    )
    print(
        "Infrastructure:        "
        f"{fmt(osm['distance_to_infrastructure_km'], 3)} km"
    )
    print(
        "Vegetation:            "
        f"{fmt(osm['distance_to_vegetation_km'], 3)} km"
    )
    print()

    print("THERMAL CHANGE")
    print("-" * 88)
    print(f"Status:                 {thermal['status']}")
    print(
        "Baseline reliability:   "
        f"{thermal['baselineReliability']}"
    )
    print(
        "Historical observations:"
        f" {thermal['historicalObservationCount']}"
    )
    print(
        "Paired samples:         "
        f"{thermal['pairedHistoricalSamples']}"
    )
    print(
        "Current FRP:            "
        f"{fmt(thermal['currentFrp'], 2)} MW"
    )
    print(
        "Historical median FRP:  "
        f"{fmt(thermal['historicalMedianFrp'], 2)} MW"
    )
    print(
        "FRP ratio:              "
        f"{fmt(thermal['frpRatioToHistoricalMedian'], 2)}x"
    )
    print(
        "FRP robust z:           "
        f"{fmt(thermal['frpRobustZScore'], 2)}"
    )
    print(
        "Current brightness:     "
        f"{fmt(thermal['currentBrightness'], 2)} K"
    )
    print(
        "Historical median:      "
        f"{fmt(thermal['historicalMedianBrightness'], 2)} K"
    )
    print(
        "Brightness delta:       "
        f"{fmt(thermal['brightnessDeltaFromHistoricalMedian'], 2)} K"
    )
    print(
        "Brightness robust z:    "
        f"{fmt(thermal['brightnessRobustZScore'], 2)}"
    )

    for reason in thermal["reasons"]:
        print(f"  - {reason}")

    print()

    # --------------------------------------------------------
    # EXACT FROZEN MODEL + CALIBRATOR
    # --------------------------------------------------------

    result = ml.classify_live_hotspot(hotspot)

    print("=" * 88)
    print("FROZEN SOURCE CLASSIFIER RESULT")
    print("=" * 88)
    print(f"Model:             {result['modelVersion']}")
    print(f"Architecture:      {result['architecture']}")
    print(f"Source class:      {result['label']}")
    print(f"Model confidence:  {result['confidencePercent']:.2f}%")
    print()

    probs = result["probabilities"]

    print("CALIBRATED CLASS PROBABILITIES")
    print("-" * 88)
    print(
        "Industrial candidate:  "
        f"{pct(probs['industrialFireCandidate'])}"
    )
    print(
        "Natural / vegetation:  "
        f"{pct(probs['naturalVegetationFire'])}"
    )
    print(
        "Other / uncertain:     "
        f"{pct(probs['otherUncertain'])}"
    )
    print()

    print("TEMPORAL BEHAVIOUR")
    print("-" * 88)
    print(result["temporalStatus"])
    print()

    print("THERMAL CHANGE")
    print("-" * 88)
    print(
        f"{result['thermalChange']['status']} "
        f"({result['thermalChange']['baselineReliability']} baseline)"
    )
    print()

    print("COMBINED INTERPRETATION")
    print("-" * 88)
    print(result["combinedInterpretation"])
    print()

    print("EVIDENCE")
    print("-" * 88)

    for evidence in result["evidence"]:
        print(f"- {evidence}")

    print()
    print("=" * 88)
    print("REPLAY VALIDATION")
    print("=" * 88)
    print("Real stored FIRMS observation: YES")
    print("Frozen 26-feature model:       YES")
    print("Frozen calibrator:             YES")
    print("Frozen training medians:       YES")
    print("Temporal history causal:       YES")
    print("Future FIRMS leakage:          NONE DETECTED")
    print("Database modified:             NO")
    print("Model retrained:               NO")
    print()
    print(
        "Interpretation notice: source classification and thermal-change "
        "status are decision-support outputs. They do not independently "
        "confirm the physical cause of a fire."
    )


if __name__ == "__main__":
    main()
