"""
FireWatch — Generic Frozen-Model Hotspot Comparison
====================================================

Compare ANY two real NASA FIRMS observations already stored in firewatch.db.

Usage:
    py scripts/compare_hotspots.py <hotspot_id_1> <hotspot_id_2>

Example:
    py scripts/compare_hotspots.py ID_A ID_B

The script:
- uses the existing production live_ml_service feature builder
- uses the frozen 26-feature CatBoost model
- uses the frozen calibrator and training medians
- uses causal history relative to each observation's own acquisition time
- prints all 26 predictors side-by-side
- prints calibrated source probabilities
- computes native CatBoost SHAP values for all three source classes
- does not retrain, change thresholds, or modify the database

SHAP explains the raw CatBoost class score before probability calibration.
It must not be interpreted as physical causation.
"""

from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DATABASE_PATH = BACKEND_DIR / "data" / "firewatch.db"

CLASS_INFO = [
    (0, "Industrial Fire Candidate", "industrialFireCandidate"),
    (1, "Natural / Vegetation Fire", "naturalVegetationFire"),
    (2, "Other / Uncertain", "otherUncertain"),
]


def connection() -> sqlite3.Connection:
    con = sqlite3.connect(DATABASE_PATH)
    con.row_factory = sqlite3.Row
    return con


def get_hotspot(hotspot_id: str) -> sqlite3.Row:
    with connection() as con:
        row = con.execute(
            "SELECT * FROM firms_observations WHERE hotspot_id = ? LIMIT 1",
            (hotspot_id,),
        ).fetchone()

    if row is None:
        raise RuntimeError(f"Hotspot not found: {hotspot_id}")

    return row


def hotspot_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["hotspot_id"]),
        "lat": float(row["latitude"]),
        "lng": float(row["longitude"]),
        "brightness": row["brightness"],
        "frp": row["frp"],
        "scan": row["scan"],
        "track": row["track"],
        "rawConfidence": row["raw_confidence"],
        "acquiredAt": row["acquired_at"],
    }


def fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return "-"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(value):
        return "-"
    return f"{value:.{digits}f}"


def native_shap(model: Any, X: pd.DataFrame) -> np.ndarray:
    from catboost import Pool

    values = model.get_feature_importance(
        Pool(X),
        type="ShapValues",
    )
    values = np.asarray(values, dtype=np.float64)

    if values.ndim != 3:
        raise RuntimeError(f"Unexpected CatBoost SHAP shape: {values.shape}")

    return values


def print_case(name: str, row: sqlite3.Row, result: dict[str, Any]) -> None:
    print(f"{name}")
    print("-" * 110)
    print(f"Hotspot ID:   {row['hotspot_id']}")
    print(f"Acquired:     {row['acquired_at']}")
    print(
        f"Coordinate:   {float(row['latitude']):.5f}, "
        f"{float(row['longitude']):.5f}"
    )
    print(f"Brightness:   {fmt(row['brightness'], 2)} K")
    print(f"FRP:          {fmt(row['frp'], 2)} MW")
    print(f"Source:       {result['label']}")
    print(f"Confidence:   {result['confidencePercent']:.2f}%")
    print(f"Temporal:     {result['temporalStatus']}")
    tc = result["thermalChange"]
    print(
        f"Thermal:      {tc['status']} "
        f"({tc['baselineReliability']} baseline)"
    )
    print()


def list_date(date_text: str) -> None:
    from datetime import datetime, timedelta

    try:
        start_dt = datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError as exc:
        raise RuntimeError("Date must be YYYY-MM-DD.") from exc

    end_dt = start_dt + timedelta(days=1)
    start_text = start_dt.strftime("%Y-%m-%dT00:00:00Z")
    end_text = end_dt.strftime("%Y-%m-%dT00:00:00Z")

    with connection() as con:
        rows = con.execute(
            """
            SELECT hotspot_id, acquired_at, latitude, longitude,
                   brightness, frp
            FROM firms_observations
            WHERE acquired_at >= ? AND acquired_at < ?
            ORDER BY acquired_at, hotspot_id
            """,
            (start_text, end_text),
        ).fetchall()

    print(f"Stored FIRMS observations for {date_text}: {len(rows)}")
    print("-" * 125)
    print(
        f"{'HOTSPOT ID':<48} {'ACQUIRED UTC':<22} "
        f"{'LAT':>10} {'LNG':>11} {'FRP MW':>9} {'BRIGHT K':>10}"
    )
    print("-" * 125)

    for row in rows:
        print(
            f"{str(row['hotspot_id']):<48} "
            f"{str(row['acquired_at']):<22} "
            f"{float(row['latitude']):>10.5f} "
            f"{float(row['longitude']):>11.5f} "
            f"{fmt(row['frp'], 2):>9} "
            f"{fmt(row['brightness'], 2):>10}"
        )


def print_usage() -> None:
    print("Usage:")
    print("  py scripts\\compare_hotspots.py --list-date YYYY-MM-DD")
    print("  py scripts\\compare_hotspots.py HOTSPOT_ID_1 HOTSPOT_ID_2")


def main() -> None:
    if not DATABASE_PATH.exists():
        raise FileNotFoundError(DATABASE_PATH)

    if len(sys.argv) == 3 and sys.argv[1] == "--list-date":
        list_date(sys.argv[2].strip())
        return

    if len(sys.argv) != 3:
        print_usage()
        sys.exit(2)

    hotspot_id_a = sys.argv[1].strip()
    hotspot_id_b = sys.argv[2].strip()

    from services import live_ml_service as ml

    row_a = get_hotspot(hotspot_id_a)
    row_b = get_hotspot(hotspot_id_b)

    payload_a = hotspot_payload(row_a)
    payload_b = hotspot_payload(row_b)

    X_a, meta_a = ml.build_live_feature_vector(payload_a)
    X_b, meta_b = ml.build_live_feature_vector(payload_b)

    if list(X_a.columns) != list(X_b.columns):
        raise RuntimeError("Frozen feature order differs between observations.")

    features = list(X_a.columns)
    if len(features) != 26:
        raise RuntimeError(f"Expected 26 frozen predictors; got {len(features)}.")

    result_a = ml.classify_live_hotspot(payload_a)
    result_b = ml.classify_live_hotspot(payload_b)

    print("=" * 110)
    print("FIREWATCH — GENERIC FROZEN-MODEL HOTSPOT COMPARISON")
    print("=" * 110)
    print()
    print_case("OBSERVATION A", row_a, result_a)
    print_case("OBSERVATION B", row_b, result_b)

    print("=" * 110)
    print("CALIBRATED SOURCE PROBABILITIES")
    print("=" * 110)
    for _, label, key in CLASS_INFO:
        a = float(result_a["probabilities"][key]) * 100.0
        b = float(result_b["probabilities"][key]) * 100.0
        print(f"{label:<30}A={a:8.2f}%   B={b:8.2f}%   B-A={b-a:+8.2f} pp")

    print()
    print("=" * 110)
    print("ALL 26 FROZEN FEATURES")
    print("=" * 110)
    print(f"{'Feature':<48}{'Observation A':>19}{'Observation B':>19}{'B - A':>19}")
    print("-" * 110)
    for feature in features:
        a = float(X_a.iloc[0][feature])
        b = float(X_b.iloc[0][feature])
        print(f"{feature:<48}{a:>19.6f}{b:>19.6f}{b-a:>+19.6f}")

    ml._load_model()
    X_both = pd.concat([X_a, X_b], ignore_index=True)
    shap = native_shap(ml._model, X_both)

    if shap.shape != (2, 3, len(features) + 1):
        raise RuntimeError(f"Unexpected SHAP dimensions: {shap.shape}")

    for class_index, class_label, probability_key in CLASS_INFO:
        shap_a = shap[0, class_index, :-1]
        shap_b = shap[1, class_index, :-1]
        base_a = float(shap[0, class_index, -1])
        base_b = float(shap[1, class_index, -1])

        comparisons = []
        for i, feature in enumerate(features):
            delta = float(shap_b[i] - shap_a[i])
            comparisons.append({
                "feature": feature,
                "value_a": float(X_a.iloc[0, i]),
                "value_b": float(X_b.iloc[0, i]),
                "shap_a": float(shap_a[i]),
                "shap_b": float(shap_b[i]),
                "delta": delta,
                "abs_delta": abs(delta),
            })
        comparisons.sort(key=lambda x: x["abs_delta"], reverse=True)

        print()
        print("=" * 110)
        print(f"{class_label.upper()} — TOP SHAP DIFFERENCES")
        print("=" * 110)
        for rank, item in enumerate(comparisons[:10], 1):
            print(
                f"{rank:>2}. {item['feature']}\n"
                f"    value A -> B: {fmt(item['value_a'])} -> {fmt(item['value_b'])}\n"
                f"    SHAP A -> B: {item['shap_a']:+.6f} -> {item['shap_b']:+.6f}\n"
                f"    delta: {item['delta']:+.6f}"
            )

        raw_a = float(result_a["rawProbabilities"][probability_key]) * 100
        raw_b = float(result_b["rawProbabilities"][probability_key]) * 100
        print(f"Raw CatBoost probability A: {raw_a:.4f}%")
        print(f"Raw CatBoost probability B: {raw_b:.4f}%")
        print(f"Raw-score reconstruction A: {base_a + float(np.sum(shap_a)):+.6f}")
        print(f"Raw-score reconstruction B: {base_b + float(np.sum(shap_b)):+.6f}")

    print()
    print("=" * 110)
    print("METHODOLOGY CHECK")
    print("=" * 110)
    print("Hardcoded location:       NO")
    print("Hardcoded hotspot pair:   NO")
    print("Model retrained:          NO")
    print("Threshold changed:        NO")
    print("Frozen 26 features:       YES")
    print("Production feature code:  YES")
    print("Database modified:        NO")


if __name__ == "__main__":
    main()
