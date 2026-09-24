from __future__ import annotations

from pathlib import Path
from datetime import datetime, timedelta, timezone
import json
import math
from typing import Any

import joblib
import numpy as np
import pandas as pd

from sklearn.neighbors import BallTree
from catboost import Pool

from services.database_service import get_connection


# ============================================================
# PATHS
# ============================================================

BACKEND_ROOT = Path(__file__).resolve().parents[1]

MODEL_DIR = (
    BACKEND_ROOT
    / "models"
    / "source_classifier_v1_final"
)

CONTEXT_DIR = (
    BACKEND_ROOT
    / "data"
    / "ml_context"
)

INDUSTRIAL_FILE = (
    CONTEXT_DIR
    / "osm_industrial_features.parquet"
)

VEGETATION_FILE = (
    CONTEXT_DIR
    / "osm_vegetation_features.parquet"
)


# ============================================================
# MODEL ARTIFACTS
# ============================================================

MODEL_FILE = (
    MODEL_DIR
    / "source_classifier.joblib"
)

CALIBRATOR_FILE = (
    MODEL_DIR
    / "probability_calibrator.joblib"
)

MEDIANS_FILE = (
    MODEL_DIR
    / "training_medians.joblib"
)

FEATURE_SPEC_FILE = (
    MODEL_DIR
    / "feature_spec.json"
)

FREEZE_FILE = (
    MODEL_DIR
    / "FREEZE_MANIFEST.json"
)


# ============================================================
# CONSTANTS
# ============================================================

EARTH_RADIUS_KM = 6371.0088

TEMPORAL_RADIUS_KM = 1.0

HISTORY_DAYS = 30


CLASS_NAMES = [
    "industrial_fire_candidate",
    "natural_vegetation_fire",
    "other_uncertain",
]


CLASS_LABELS = {
    "industrial_fire_candidate":
        "Industrial Fire Candidate",

    "natural_vegetation_fire":
        "Natural / Vegetation Fire Candidate",

    "other_uncertain":
        "Other / Uncertain Thermal Anomaly",
}


# ============================================================
# FROZEN OSM GROUPS
# ============================================================

STRONG_INDUSTRIAL = {
    "industrial_landuse",
    "mining",
    "power_plant",
    "manufacturing",
    "industrial_tag",
    "oil_gas",
    "kiln",
}


SUPPORTING_INDUSTRIAL = {
    "storage",
    "industrial_chimney",
    "power_generation",
}


WEAK_INFRASTRUCTURE = {
    "power_substation",
    "fuel_facility",
}


# ============================================================
# GLOBAL LOADED OBJECTS
# ============================================================

_model = None
_calibrator = None
_training_medians = None
_feature_spec = None

_strong_tree = None
_supporting_tree = None
_infrastructure_tree = None
_vegetation_tree = None

_context_loaded = False


# ============================================================
# BASIC HELPERS
# ============================================================

def _optional_float(
    value: Any,
) -> float | None:

    if value is None:
        return None

    try:

        result = float(value)

    except (
        TypeError,
        ValueError,
    ):
        return None

    if not math.isfinite(result):
        return None

    return result


def _parse_datetime(
    value: Any,
) -> datetime:

    if value is None:
        raise ValueError(
            "FIRMS acquisition timestamp is missing."
        )

    text = str(value).strip()

    if not text:
        raise ValueError(
            "FIRMS acquisition timestamp is empty."
        )

    # Python accepts +00:00 more consistently than Z.
    if text.endswith("Z"):
        text = (
            text[:-1]
            + "+00:00"
        )

    dt = datetime.fromisoformat(text)

    if dt.tzinfo is None:
        dt = dt.replace(
            tzinfo=timezone.utc
        )

    return dt.astimezone(
        timezone.utc
    )


def _haversine_km(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:

    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)

    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)

    dlat = (
        lat2_rad
        - lat1_rad
    )

    dlon = (
        lon2_rad
        - lon1_rad
    )

    a = (
        math.sin(
            dlat / 2.0
        ) ** 2
        +
        math.cos(lat1_rad)
        *
        math.cos(lat2_rad)
        *
        math.sin(
            dlon / 2.0
        ) ** 2
    )

    c = (
        2.0
        *
        math.atan2(
            math.sqrt(a),
            math.sqrt(
                1.0 - a
            ),
        )
    )

    return (
        EARTH_RADIUS_KM
        * c
    )


# ============================================================
# FROZEN MODEL LOADING
# ============================================================

def _load_model():

    global _model
    global _calibrator
    global _training_medians
    global _feature_spec

    if _model is not None:
        return

    required = [
        MODEL_FILE,
        CALIBRATOR_FILE,
        MEDIANS_FILE,
        FEATURE_SPEC_FILE,
        FREEZE_FILE,
    ]

    for path in required:

        if not path.exists():

            raise FileNotFoundError(
                f"Frozen ML artifact missing: {path}"
            )

    with open(
        FEATURE_SPEC_FILE,
        "r",
        encoding="utf-8",
    ) as file:

        _feature_spec = json.load(
            file
        )

    with open(
        FREEZE_FILE,
        "r",
        encoding="utf-8",
    ) as file:

        freeze = json.load(
            file
        )

    if (
        freeze.get(
            "freeze_status"
        )
        != "LOCKED"
    ):

        raise RuntimeError(
            "Production model is not LOCKED."
        )

    features = _feature_spec.get(
        "features",
        [],
    )

    if len(features) != 26:

        raise RuntimeError(
            "Frozen model must contain exactly "
            "26 predictors."
        )

    if (
        _feature_spec.get(
            "classes"
        )
        != CLASS_NAMES
    ):

        raise RuntimeError(
            "Frozen class ordering is unexpected."
        )

    _model = joblib.load(
        MODEL_FILE
    )

    _calibrator = joblib.load(
        CALIBRATOR_FILE
    )

    _training_medians = joblib.load(
        MEDIANS_FILE
    )


# ============================================================
# OSM CONTEXT LOADING
# ============================================================

def _build_tree(
    frame: pd.DataFrame,
) -> BallTree:

    required = {
        "latitude",
        "longitude",
    }

    missing = (
        required
        - set(frame.columns)
    )

    if missing:

        raise RuntimeError(
            "OSM context file missing columns: "
            + ", ".join(
                sorted(missing)
            )
        )

    coordinates = (
        frame[
            [
                "latitude",
                "longitude",
            ]
        ]
        .to_numpy(
            dtype=np.float64
        )
    )

    if len(coordinates) == 0:

        raise RuntimeError(
            "Cannot build an empty OSM spatial index."
        )

    coordinates_rad = np.radians(
        coordinates
    )

    return BallTree(
        coordinates_rad,
        metric="haversine",
    )


def _load_osm_context():

    global _context_loaded

    global _strong_tree
    global _supporting_tree
    global _infrastructure_tree
    global _vegetation_tree

    if _context_loaded:
        return

    if not INDUSTRIAL_FILE.exists():

        raise FileNotFoundError(
            f"Missing OSM industrial file: "
            f"{INDUSTRIAL_FILE}"
        )

    if not VEGETATION_FILE.exists():

        raise FileNotFoundError(
            f"Missing OSM vegetation file: "
            f"{VEGETATION_FILE}"
        )

    industrial = pd.read_parquet(
        INDUSTRIAL_FILE
    )

    vegetation = pd.read_parquet(
        VEGETATION_FILE
    )

    if (
        "context_category"
        not in industrial.columns
    ):

        raise RuntimeError(
            "Industrial OSM dataset does not "
            "contain context_category."
        )

    strong = (
        industrial[
            industrial[
                "context_category"
            ].isin(
                STRONG_INDUSTRIAL
            )
        ]
        .reset_index(
            drop=True
        )
    )

    supporting = (
        industrial[
            industrial[
                "context_category"
            ].isin(
                SUPPORTING_INDUSTRIAL
            )
        ]
        .reset_index(
            drop=True
        )
    )

    infrastructure = (
        industrial[
            industrial[
                "context_category"
            ].isin(
                WEAK_INFRASTRUCTURE
            )
        ]
        .reset_index(
            drop=True
        )
    )

    if strong.empty:
        raise RuntimeError(
            "Strong industrial OSM context is empty."
        )

    if supporting.empty:
        raise RuntimeError(
            "Supporting industrial OSM context is empty."
        )

    if infrastructure.empty:
        raise RuntimeError(
            "Infrastructure OSM context is empty."
        )

    if vegetation.empty:
        raise RuntimeError(
            "Vegetation OSM context is empty."
        )

    _strong_tree = _build_tree(
        strong
    )

    _supporting_tree = _build_tree(
        supporting
    )

    _infrastructure_tree = _build_tree(
        infrastructure
    )

    _vegetation_tree = _build_tree(
        vegetation
    )

    _context_loaded = True


def _nearest_distance_km(
    tree: BallTree,
    lat: float,
    lng: float,
) -> float:

    point = np.radians(
        np.array(
            [
                [
                    lat,
                    lng,
                ]
            ],
            dtype=np.float64,
        )
    )

    distance_rad, _ = tree.query(
        point,
        k=1,
    )

    return float(
        distance_rad[
            0,
            0,
        ]
        * EARTH_RADIUS_KM
    )


def _build_osm_features(
    lat: float,
    lng: float,
) -> dict[str, float]:

    _load_osm_context()

    strong = _nearest_distance_km(
        _strong_tree,
        lat,
        lng,
    )

    supporting = _nearest_distance_km(
        _supporting_tree,
        lat,
        lng,
    )

    infrastructure = _nearest_distance_km(
        _infrastructure_tree,
        lat,
        lng,
    )

    vegetation = _nearest_distance_km(
        _vegetation_tree,
        lat,
        lng,
    )

    # IMPORTANT:
    # Training definition:
    #
    # vegetation distance
    # MINUS
    # strong industrial distance.
    #
    # Positive => strong industrial is closer.
    comparison = (
        vegetation
        - strong
    )

    return {
        "distance_to_strong_industrial_km":
            strong,

        "distance_to_supporting_industrial_km":
            supporting,

        "distance_to_infrastructure_km":
            infrastructure,

        "distance_to_vegetation_km":
            vegetation,

        "strong_industrial_vs_vegetation_distance_km":
            comparison,
    }


# ============================================================
# CURRENT DATABASE RECORD
# ============================================================

def _get_current_database_row(
    hotspot_id: str,
):

    with get_connection() as connection:

        row = connection.execute(
            """
            SELECT
                hotspot_id,
                latitude,
                longitude,
                brightness,
                bright_ti5,
                frp,
                scan,
                track,
                raw_confidence,
                confidence,
                acquired_at

            FROM firms_observations

            WHERE hotspot_id = ?

            LIMIT 1
            """,
            (
                hotspot_id,
            ),
        ).fetchone()

    return row


# ============================================================
# EXACT FIRMS FEATURES
# ============================================================

def _confidence_code(
    raw_value: Any,
) -> float | None:

    if raw_value is None:
        return None

    text = str(
        raw_value
    ).strip().lower()

    mapping = {
        "l": 0.0,
        "n": 1.0,
        "h": 2.0,
        "low": 0.0,
        "nominal": 1.0,
        "high": 2.0,
    }

    return mapping.get(
        text
    )


def _build_firms_features(
    hotspot: dict[str, Any],
    db_row,
) -> dict[str, float | None]:

    acquired_at = _parse_datetime(
        hotspot.get(
            "acquiredAt"
        )
        or (
            db_row["acquired_at"]
            if db_row
            else None
        )
    )

    brightness = _optional_float(
        hotspot.get(
            "brightness"
        )
    )

    if (
        brightness is None
        and db_row is not None
    ):
        brightness = _optional_float(
            db_row[
                "brightness"
            ]
        )

    # FIRMS VIIRS bright_ti5 corresponds to
    # the training feature named bright_t31.
    bright_t31 = None

    if db_row is not None:

        bright_t31 = _optional_float(
            db_row[
                "bright_ti5"
            ]
        )

    frp = _optional_float(
        hotspot.get(
            "frp"
        )
    )

    if (
        frp is None
        and db_row is not None
    ):

        frp = _optional_float(
            db_row[
                "frp"
            ]
        )

    scan = _optional_float(
        hotspot.get(
            "scan"
        )
    )

    if (
        scan is None
        and db_row is not None
    ):

        scan = _optional_float(
            db_row[
                "scan"
            ]
        )

    track = _optional_float(
        hotspot.get(
            "track"
        )
    )

    if (
        track is None
        and db_row is not None
    ):

        track = _optional_float(
            db_row[
                "track"
            ]
        )

    raw_confidence = hotspot.get(
        "rawConfidence"
    )

    if (
        raw_confidence is None
        and db_row is not None
    ):

        raw_confidence = db_row[
            "raw_confidence"
        ]

    confidence_code = _confidence_code(
        raw_confidence
    )

    hour = float(
        acquired_at.hour
    )

    month = float(
        acquired_at.month
    )

    brightness_delta = None

    if (
        brightness is not None
        and bright_t31 is not None
    ):

        brightness_delta = (
            brightness
            - bright_t31
        )

    log_frp = None

    if (
        frp is not None
        and frp >= 0
    ):

        log_frp = math.log1p(
            frp
        )

    hour_angle = (
        2.0
        * math.pi
        * hour
        / 24.0
    )

    # IMPORTANT:
    # Match the frozen training feature definition exactly.
    # Training encoded January at angle 0 using (month - 1).
    month_angle = (
        2.0
        * math.pi
        * (month - 1.0)
        / 12.0
    )

    return {
        "brightness":
            brightness,

        "bright_t31":
            bright_t31,

        "frp":
            frp,

        "scan":
            scan,

        "track":
            track,

        "confidence_code":
            confidence_code,

        "hour":
            hour,

        "month":
            month,

        "brightness_t31_delta":
            brightness_delta,

        "log_frp":
            log_frp,

        "hour_sin":
            math.sin(
                hour_angle
            ),

        "hour_cos":
            math.cos(
                hour_angle
            ),

        "month_sin":
            math.sin(
                month_angle
            ),

        "month_cos":
            math.cos(
                month_angle
            ),
    }


# ============================================================
# HISTORICAL FIRMS QUERY
# ============================================================

def _get_candidate_history(
    lat: float,
    lng: float,
    acquired_at: datetime,
):

    start_time = (
        acquired_at
        - timedelta(
            days=HISTORY_DAYS
        )
    )

    # Slightly wider than 1 km.
    #
    # This is only a SQL pre-filter.
    # Exact Haversine <= 1 km is applied afterwards.
    lat_margin = 0.02

    cos_lat = max(
        abs(
            math.cos(
                math.radians(
                    lat
                )
            )
        ),
        0.1,
    )

    lng_margin = (
        0.02
        / cos_lat
    )

    # SQLite stores FIRMS timestamps canonically as
    # YYYY-MM-DDTHH:MM:SSZ. Keep query bounds in the exact
    # same representation so TEXT comparisons are reliable.
    start_text = (
        start_time
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    current_text = (
        acquired_at
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    with get_connection() as connection:

        try:

            rows = connection.execute(
                """
                SELECT
                    f.hotspot_id,
                    f.latitude,
                    f.longitude,
                    f.brightness,
                    f.frp,
                    f.acquired_at

                FROM firms_observations AS f

                INNER JOIN
                    firms_observations_rtree AS r
                    ON f.id = r.id

                WHERE
                    r.max_lat >= ?
                    AND r.min_lat <= ?
                    AND r.max_lng >= ?
                    AND r.min_lng <= ?

                    AND f.acquired_at >= ?
                    AND f.acquired_at < ?

                ORDER BY
                    f.acquired_at ASC
                """,
                (
                    lat - lat_margin,
                    lat + lat_margin,
                    lng - lng_margin,
                    lng + lng_margin,
                    start_text,
                    current_text,
                ),
            ).fetchall()

        except Exception:

            rows = connection.execute(
                """
                SELECT
                    hotspot_id,
                    latitude,
                    longitude,
                    brightness,
                    frp,
                    acquired_at

                FROM firms_observations

                WHERE
                    latitude BETWEEN ? AND ?
                    AND longitude BETWEEN ? AND ?

                    AND acquired_at >= ?
                    AND acquired_at < ?

                ORDER BY
                    acquired_at ASC
                """,
                (
                    lat - lat_margin,
                    lat + lat_margin,
                    lng - lng_margin,
                    lng + lng_margin,
                    start_text,
                    current_text,
                ),
            ).fetchall()

    return rows


# ============================================================
# EXACT CAUSAL TEMPORAL FEATURES
# ============================================================

def _build_temporal_features(
    lat: float,
    lng: float,
    acquired_at: datetime,
    current_frp: float | None,
) -> dict[str, float]:

    candidates = _get_candidate_history(
        lat,
        lng,
        acquired_at,
    )

    history = []

    for row in candidates:

        history_time = _parse_datetime(
            row[
                "acquired_at"
            ]
        )

        # Explicit causal protection.
        if history_time >= acquired_at:
            continue

        distance = _haversine_km(
            lat,
            lng,
            float(
                row[
                    "latitude"
                ]
            ),
            float(
                row[
                    "longitude"
                ]
            ),
        )

        if distance > TEMPORAL_RADIUS_KM:
            continue

        age = (
            acquired_at
            - history_time
        )

        if age > timedelta(
            days=HISTORY_DAYS
        ):
            continue

        history.append(
            {
                "time":
                    history_time,

                "brightness":
                    _optional_float(
                        row[
                            "brightness"
                        ]
                    ),

                "frp":
                    _optional_float(
                        row[
                            "frp"
                        ]
                    ),
            }
        )

    detections_30d = len(
        history
    )

    detections_3d = sum(
        1
        for item in history
        if (
            acquired_at
            - item["time"]
        )
        <= timedelta(
            days=3
        )
    )

    detections_7d = sum(
        1
        for item in history
        if (
            acquired_at
            - item["time"]
        )
        <= timedelta(
            days=7
        )
    )

    detections_10d = sum(
        1
        for item in history
        if (
            acquired_at
            - item["time"]
        )
        <= timedelta(
            days=10
        )
    )

    distinct_active_days = len(
        {
            item[
                "time"
            ].date()
            for item in history
        }
    )

    active_days_fraction = (
        distinct_active_days
        / 31.0
    )

    frp_ratio = None

    if history:

        historical_frp = np.array(
            [
                (
                    item[
                        "frp"
                    ]
                    if item[
                        "frp"
                    ]
                    is not None
                    else np.nan
                )
                for item in history
            ],
            dtype=np.float64,
        )

        # Match the development behavior:
        # if the historical FRP sequence is incomplete,
        # the derived value remains missing and is later
        # filled with the frozen training median.
        if not np.isnan(
            historical_frp
        ).any():

            median_frp = float(
                np.median(
                    historical_frp
                )
            )

            if (
                median_frp > 0
                and current_frp is not None
            ):

                frp_ratio = (
                    current_frp
                    / median_frp
                )

    return {
        "detections_3d":
            float(
                detections_3d
            ),

        "detections_7d":
            float(
                detections_7d
            ),

        "detections_10d":
            float(
                detections_10d
            ),

        "detections_30d":
            float(
                detections_30d
            ),

        "distinct_active_days_30d":
            float(
                distinct_active_days
            ),

        "frp_ratio_to_history":
            frp_ratio,

        "active_days_fraction_30d":
            float(
                active_days_fraction
            ),
    }


# ============================================================
# TEMPORAL STATUS — SEPARATE FROM ML SOURCE CLASS
# ============================================================

def _temporal_status(
    temporal_features: dict[str, float],
) -> str:

    detections = int(
        temporal_features[
            "detections_30d"
        ]
    )

    active_days = int(
        temporal_features[
            "distinct_active_days_30d"
        ]
    )

    if (
        detections >= 3
        and active_days >= 5
    ):
        return "PERSISTENT"

    if (
        detections >= 3
        and active_days < 5
    ):
        return "RECURRENT"

    return "EPISODIC"


# ============================================================
# THERMAL CHANGE — SEPARATE FROM SOURCE CLASSIFIER
# ============================================================

def _build_thermal_change(
    lat: float,
    lng: float,
    acquired_at: datetime,
    current_frp: float | None,
    current_brightness: float | None,
) -> dict[str, Any]:

    """
    Compare the current FIRMS observation with strictly earlier
    observations within 1 km and the previous 30 days.

    IMPORTANT:
    - This is separate from the frozen 26-feature source classifier.
    - It does not modify CatBoost inputs or probabilities.
    - It detects thermal deviation, not confirmed fire causation.
    - Sparse history is handled conservatively because MAD-based
      robust z-scores can become unstable with very small samples.

    Baseline reliability:
        INSUFFICIENT : < 5 paired FRP/brightness samples
        LOW          : 5-9 paired samples
        MODERATE     : 10-19 paired samples
        HIGH         : >= 20 paired samples

    Thermal status:
        INSUFFICIENT_HISTORY
        NORMAL
        ELEVATED
        ABNORMAL
    """

    candidates = _get_candidate_history(
        lat,
        lng,
        acquired_at,
    )

    history = []

    for row in candidates:

        history_time = _parse_datetime(
            row["acquired_at"]
        )

        if history_time >= acquired_at:
            continue

        distance = _haversine_km(
            lat,
            lng,
            float(row["latitude"]),
            float(row["longitude"]),
        )

        if distance > TEMPORAL_RADIUS_KM:
            continue

        age = acquired_at - history_time

        if age > timedelta(days=HISTORY_DAYS):
            continue

        history.append(
            {
                "time": history_time,
                "frp": _optional_float(row["frp"]),
                "brightness": _optional_float(
                    row["brightness"]
                ),
            }
        )

    frp_values = np.array(
        [
            item["frp"]
            for item in history
            if item["frp"] is not None
        ],
        dtype=np.float64,
    )

    brightness_values = np.array(
        [
            item["brightness"]
            for item in history
            if item["brightness"] is not None
        ],
        dtype=np.float64,
    )

    paired_values = [
        item
        for item in history
        if (
            item["frp"] is not None
            and item["brightness"] is not None
        )
    ]

    paired_count = len(paired_values)

    def stats(
        values: np.ndarray,
    ) -> dict[str, float | None]:

        if len(values) == 0:
            return {
                "mean": None,
                "median": None,
                "max": None,
                "mad": None,
            }

        median = float(
            np.median(values)
        )

        return {
            "mean": float(
                np.mean(values)
            ),
            "median": median,
            "max": float(
                np.max(values)
            ),
            "mad": float(
                np.median(
                    np.abs(
                        values - median
                    )
                )
            ),
        }

    frp_stats = stats(
        frp_values
    )

    brightness_stats = stats(
        brightness_values
    )

    # --------------------------------------------------------
    # BASELINE RELIABILITY
    # --------------------------------------------------------

    if paired_count < 5:
        baseline_reliability = "INSUFFICIENT"

    elif paired_count < 10:
        baseline_reliability = "LOW"

    elif paired_count < 20:
        baseline_reliability = "MODERATE"

    else:
        baseline_reliability = "HIGH"

    # --------------------------------------------------------
    # FRP RATIO
    # --------------------------------------------------------

    frp_ratio = None

    if (
        current_frp is not None
        and frp_stats["median"] is not None
        and frp_stats["median"] > 0
    ):
        frp_ratio = (
            current_frp
            / frp_stats["median"]
        )

    # --------------------------------------------------------
    # BRIGHTNESS DELTA
    # --------------------------------------------------------

    brightness_delta = None

    if (
        current_brightness is not None
        and brightness_stats["median"] is not None
    ):
        brightness_delta = (
            current_brightness
            - brightness_stats["median"]
        )

    # --------------------------------------------------------
    # ROBUST Z-SCORES
    # --------------------------------------------------------

    frp_robust_z = None

    if (
        current_frp is not None
        and frp_stats["median"] is not None
        and frp_stats["mad"] is not None
        and frp_stats["mad"] > 0
    ):
        frp_robust_z = (
            0.6745
            * (
                current_frp
                - frp_stats["median"]
            )
            / frp_stats["mad"]
        )

    brightness_robust_z = None

    if (
        current_brightness is not None
        and brightness_stats["median"] is not None
        and brightness_stats["mad"] is not None
        and brightness_stats["mad"] > 0
    ):
        brightness_robust_z = (
            0.6745
            * (
                current_brightness
                - brightness_stats["median"]
            )
            / brightness_stats["mad"]
        )

    reasons = []

    # --------------------------------------------------------
    # INSUFFICIENT HISTORY
    # --------------------------------------------------------

    if paired_count < 5:

        status = "INSUFFICIENT_HISTORY"

        reasons.append(
            "Fewer than 5 prior observations contain both "
            "FRP and brightness within 1 km, so a reliable "
            "local thermal baseline is not available."
        )

    # --------------------------------------------------------
    # LOW-RELIABILITY BASELINE (5-9 SAMPLES)
    # --------------------------------------------------------
    #
    # Do NOT allow an extreme MAD z-score alone to create an
    # ABNORMAL result. Small samples can have tiny MAD values
    # and produce misleadingly huge robust z-scores.
    #
    # ABNORMAL therefore requires strong FRP-ratio evidence
    # plus corroborating brightness elevation.
    # --------------------------------------------------------

    elif paired_count < 10:

        strong_frp_ratio = (
            frp_ratio is not None
            and frp_ratio >= 3.0
        )

        moderate_frp_ratio = (
            frp_ratio is not None
            and frp_ratio >= 1.75
        )

        strong_brightness = (
            brightness_robust_z is not None
            and brightness_robust_z >= 4.0
        )

        moderate_brightness = (
            brightness_robust_z is not None
            and brightness_robust_z >= 2.5
        )

        strong_frp_z = (
            frp_robust_z is not None
            and frp_robust_z >= 4.0
        )

        if (
            strong_frp_ratio
            and (
                strong_brightness
                or (
                    brightness_delta is not None
                    and brightness_delta >= 15.0
                )
            )
        ):
            status = "ABNORMAL"

            reasons.append(
                "Sparse-history escalation: current FRP is "
                "at least 3x the historical median and "
                "brightness provides corroborating evidence."
            )

        elif (
            strong_frp_ratio
            or (
                moderate_frp_ratio
                and (
                    moderate_brightness
                    or strong_frp_z
                )
            )
            or (
                strong_brightness
                and strong_frp_z
            )
        ):
            status = "ELEVATED"

            reasons.append(
                "Thermal activity is elevated, but the local "
                "baseline contains fewer than 10 paired "
                "observations, so the result is treated "
                "conservatively."
            )

        else:
            status = "NORMAL"

            reasons.append(
                "No sufficiently corroborated thermal "
                "escalation was detected with the available "
                "low-reliability baseline."
            )

    # --------------------------------------------------------
    # MODERATE/HIGH-RELIABILITY BASELINE (>=10 SAMPLES)
    # --------------------------------------------------------

    else:

        abnormal_signals = 0
        elevated_signals = 0

        if (
            frp_robust_z is not None
            and frp_robust_z >= 4.0
        ):
            abnormal_signals += 1

            reasons.append(
                "Current FRP is a strong robust outlier "
                "relative to local history."
            )

        elif (
            frp_robust_z is not None
            and frp_robust_z >= 2.5
        ):
            elevated_signals += 1

            reasons.append(
                "Current FRP is elevated relative to "
                "local history."
            )

        if (
            brightness_robust_z is not None
            and brightness_robust_z >= 4.0
        ):
            abnormal_signals += 1

            reasons.append(
                "Current brightness is a strong robust "
                "outlier relative to local history."
            )

        elif (
            brightness_robust_z is not None
            and brightness_robust_z >= 2.5
        ):
            elevated_signals += 1

            reasons.append(
                "Current brightness is elevated relative "
                "to local history."
            )

        if (
            frp_ratio is not None
            and frp_ratio >= 3.0
        ):
            abnormal_signals += 1

            reasons.append(
                "Current FRP is at least 3x the historical "
                "median."
            )

        elif (
            frp_ratio is not None
            and frp_ratio >= 1.75
        ):
            elevated_signals += 1

            reasons.append(
                "Current FRP is at least 1.75x the "
                "historical median."
            )

        if abnormal_signals >= 1:
            status = "ABNORMAL"

        elif elevated_signals >= 1:
            status = "ELEVATED"

        else:
            status = "NORMAL"

            reasons.append(
                "Current FRP and brightness are broadly "
                "consistent with the recent local thermal "
                "baseline."
            )

    # --------------------------------------------------------
    # BASELINE DESCRIPTION
    # --------------------------------------------------------

    reliability_explanation = {
        "INSUFFICIENT":
            "Fewer than 5 paired historical observations.",
        "LOW":
            "5-9 paired historical observations; sparse "
            "baseline, so stronger corroboration is required.",
        "MODERATE":
            "10-19 paired historical observations.",
        "HIGH":
            "At least 20 paired historical observations.",
    }[
        baseline_reliability
    ]

    return {
        "status":
            status,

        "baselineReliability":
            baseline_reliability,

        "baselineReliabilityExplanation":
            reliability_explanation,

        "historyRadiusKm":
            TEMPORAL_RADIUS_KM,

        "historyDays":
            HISTORY_DAYS,

        "historicalObservationCount":
            len(history),

        "pairedHistoricalSamples":
            paired_count,

        "usableFrpSamples":
            int(len(frp_values)),

        "usableBrightnessSamples":
            int(len(brightness_values)),

        "currentFrp":
            current_frp,

        "historicalMeanFrp":
            frp_stats["mean"],

        "historicalMedianFrp":
            frp_stats["median"],

        "historicalMaxFrp":
            frp_stats["max"],

        "frpRatioToHistoricalMedian":
            frp_ratio,

        "frpRobustZScore":
            frp_robust_z,

        "currentBrightness":
            current_brightness,

        "historicalMeanBrightness":
            brightness_stats["mean"],

        "historicalMedianBrightness":
            brightness_stats["median"],

        "historicalMaxBrightness":
            brightness_stats["max"],

        "brightnessDeltaFromHistoricalMedian":
            brightness_delta,

        "brightnessRobustZScore":
            brightness_robust_z,

        "reasons":
            reasons,

        "method":
            (
                "30-day local median/MAD thermal-change "
                "heuristic with sample-size reliability gating"
            ),

        "notice":
            (
                "Compared with the recent local FIRMS thermal baseline."
            ),
    }


def _combined_interpretation(
    source_class: str,
    temporal_status: str,
    thermal_status: str,
) -> str:

    if source_class == "industrial_fire_candidate":

        if thermal_status == "ABNORMAL":
            return (
                "Abnormal thermal escalation at an "
                "industrial-context thermal anomaly; "
                "possible industrial fire candidate "
                "requiring verification."
            )

        if thermal_status == "ELEVATED":
            return (
                "Elevated thermal activity at an "
                "industrial-context thermal anomaly; "
                "additional verification is recommended."
            )

        if temporal_status == "PERSISTENT":
            return (
                "Persistent industrial thermal source "
                "candidate with no strong thermal "
                "escalation detected in the current "
                "observation."
            )

        if temporal_status == "RECURRENT":
            return (
                "Recurrent industrial-context thermal "
                "activity candidate."
            )

        return (
            "Episodic industrial fire candidate requiring "
            "contextual or satellite verification."
        )

    if source_class == "natural_vegetation_fire":
        return (
            "Natural / vegetation fire candidate with "
            f"{thermal_status.lower().replace('_', ' ')} "
            "thermal-change status."
        )

    return (
        "Uncertain thermal anomaly with "
        f"{temporal_status.lower()} temporal behaviour and "
        f"{thermal_status.lower().replace('_', ' ')} "
        "thermal-change status."
    )


# ============================================================
# FEATURE VECTOR
# ============================================================

def build_live_feature_vector(
    hotspot: dict[str, Any],
) -> tuple[
    pd.DataFrame,
    dict[str, Any],
]:

    _load_model()

    hotspot_id = str(
        hotspot.get(
            "id",
            "",
        )
    ).strip()

    if not hotspot_id:

        raise ValueError(
            "Hotspot ID is required."
        )

    lat = _optional_float(
        hotspot.get(
            "lat"
        )
    )

    lng = _optional_float(
        hotspot.get(
            "lng"
        )
    )

    if (
        lat is None
        or lng is None
    ):

        raise ValueError(
            "Hotspot latitude/longitude is missing."
        )

    if not (
        -90.0
        <= lat
        <= 90.0
    ):

        raise ValueError(
            "Invalid latitude."
        )

    if not (
        -180.0
        <= lng
        <= 180.0
    ):

        raise ValueError(
            "Invalid longitude."
        )

    db_row = _get_current_database_row(
        hotspot_id
    )

    firms_features = _build_firms_features(
        hotspot,
        db_row,
    )

    acquired_at = _parse_datetime(
        hotspot.get(
            "acquiredAt"
        )
        or (
            db_row[
                "acquired_at"
            ]
            if db_row
            else None
        )
    )

    temporal_features = (
        _build_temporal_features(
            lat,
            lng,
            acquired_at,
            firms_features[
                "frp"
            ],
        )
    )

    osm_features = (
        _build_osm_features(
            lat,
            lng,
        )
    )

    thermal_change = _build_thermal_change(
        lat=lat,
        lng=lng,
        acquired_at=acquired_at,
        current_frp=firms_features["frp"],
        current_brightness=firms_features["brightness"],
    )

    all_features = {
        **firms_features,
        **temporal_features,
        **osm_features,
    }

    frozen_features = (
        _feature_spec[
            "features"
        ]
    )

    missing_names = [
        name
        for name in frozen_features
        if name not in all_features
    ]

    if missing_names:

        raise RuntimeError(
            "Live feature builder failed to "
            "construct: "
            + ", ".join(
                missing_names
            )
        )

    X = pd.DataFrame(
        [
            {
                name:
                    all_features[
                        name
                    ]
                for name in frozen_features
            }
        ],
        columns=frozen_features,
    )

    for column in frozen_features:

        X[column] = pd.to_numeric(
            X[column],
            errors="coerce",
        )

    missing_before_fill = [
        column
        for column in frozen_features
        if pd.isna(
            X.at[
                0,
                column,
            ]
        )
    ]

    for column in frozen_features:

        if pd.isna(
            X.at[
                0,
                column,
            ]
        ):

            if (
                column
                not in _training_medians
            ):

                raise RuntimeError(
                    "Frozen training median missing "
                    f"for {column}."
                )

            X.at[
                0,
                column
            ] = float(
                _training_medians[
                    column
                ]
            )

    if X.isna().any().any():

        raise RuntimeError(
            "NaN remains after frozen "
            "training-median preprocessing."
        )

    metadata = {
        "hotspotId":
            hotspot_id,

        "lat":
            lat,

        "lng":
            lng,

        "acquiredAt":
            acquired_at.isoformat(),

        "temporalFeatures":
            temporal_features,

        "osmFeatures":
            osm_features,

        "missingFeaturesFilledFromTrainingMedians":
            missing_before_fill,

        "temporalStatus":
            _temporal_status(
                temporal_features
            ),

        "thermalChange":
            thermal_change,
    }

    return (
        X,
        metadata,
    )


# ============================================================
# SHAP EXPLANATION
# ============================================================

SHAP_FEATURE_LABELS = {
    "brightness": "Brightness",
    "bright_t31": "Brightness T31 / VIIRS I5",
    "frp": "Fire Radiative Power (FRP)",
    "scan": "Satellite Scan",
    "track": "Satellite Track",
    "confidence_code": "FIRMS Confidence",
    "hour": "Acquisition Hour",
    "month": "Acquisition Month",
    "brightness_t31_delta": "Brightness Band Difference",
    "log_frp": "Log FRP",
    "hour_sin": "Hour Cycle (sin)",
    "hour_cos": "Hour Cycle (cos)",
    "month_sin": "Month Cycle (sin)",
    "month_cos": "Month Cycle (cos)",
    "detections_3d": "Prior Detections · 3 Days",
    "detections_7d": "Prior Detections · 7 Days",
    "detections_10d": "Prior Detections · 10 Days",
    "detections_30d": "Prior Detections · 30 Days",
    "distinct_active_days_30d": "Distinct Active Days · 30 Days",
    "frp_ratio_to_history": "FRP vs Historical Baseline",
    "active_days_fraction_30d": "30-Day Active-Day Fraction",
    "distance_to_strong_industrial_km": "Strong Industrial Proximity",
    "distance_to_supporting_industrial_km": "Supporting Industrial Proximity",
    "distance_to_infrastructure_km": "Infrastructure Proximity",
    "distance_to_vegetation_km": "Vegetation / Agriculture Proximity",
    "strong_industrial_vs_vegetation_distance_km":
        "Industrial vs Vegetation Proximity",
}


def _build_shap_explanation(
    X: pd.DataFrame,
    predicted_index: int,
    source_class: str,
) -> dict[str, Any]:
    """
    Calculate real CatBoost SHAP values for the selected source class.

    SHAP is calculated on the CatBoost model itself. The final probabilities
    shown by FireWatch are calibrated afterwards, so SHAP explains the
    CatBoost model score that feeds the calibration stage.
    """

    try:
        pool = Pool(
            X,
            feature_names=list(X.columns),
        )

        shap_values = _model.get_feature_importance(
            data=pool,
            type="ShapValues",
        )

        shap_array = np.asarray(
            shap_values,
            dtype=np.float64,
        )

        feature_count = X.shape[1]

        # CatBoost multiclass normally returns:
        # (samples, classes, features + expected value)
        if (
            shap_array.ndim == 3
            and shap_array.shape[0] == 1
            and shap_array.shape[1] == len(CLASS_NAMES)
            and shap_array.shape[2] == feature_count + 1
        ):
            selected = shap_array[
                0,
                predicted_index,
                :feature_count,
            ]
            base_value = float(
                shap_array[
                    0,
                    predicted_index,
                    feature_count,
                ]
            )

        # Defensive support for a transposed multiclass layout.
        elif (
            shap_array.ndim == 3
            and shap_array.shape[0] == 1
            and shap_array.shape[1] == feature_count + 1
            and shap_array.shape[2] == len(CLASS_NAMES)
        ):
            selected = shap_array[
                0,
                :feature_count,
                predicted_index,
            ]
            base_value = float(
                shap_array[
                    0,
                    feature_count,
                    predicted_index,
                ]
            )

        # Binary/single-output defensive path.
        elif (
            shap_array.ndim == 2
            and shap_array.shape[0] == 1
            and shap_array.shape[1] == feature_count + 1
        ):
            selected = shap_array[
                0,
                :feature_count,
            ]
            base_value = float(
                shap_array[
                    0,
                    feature_count,
                ]
            )

        else:
            raise RuntimeError(
                "Unexpected CatBoost SHAP output shape: "
                f"{shap_array.shape}"
            )

        contributions = []

        for index, feature_name in enumerate(X.columns):
            shap_value = float(selected[index])
            feature_value = float(X.iloc[0, index])

            contributions.append(
                {
                    "feature":
                        feature_name,

                    "displayName":
                        SHAP_FEATURE_LABELS.get(
                            feature_name,
                            feature_name,
                        ),

                    "value":
                        feature_value,

                    "shapValue":
                        shap_value,

                    "absoluteShapValue":
                        abs(shap_value),

                    "direction":
                        (
                            "SUPPORTS_SELECTED_CLASS"
                            if shap_value > 0
                            else (
                                "OPPOSES_SELECTED_CLASS"
                                if shap_value < 0
                                else "NEUTRAL"
                            )
                        ),
                }
            )

        contributions.sort(
            key=lambda item: item["absoluteShapValue"],
            reverse=True,
        )

        return {
            "available":
                True,

            "predictedClass":
                source_class,

            "predictedClassLabel":
                CLASS_LABELS[source_class],

            "explainedModel":
                "CatBoost source classifier",

            "probabilityStage":
                (
                    "SHAP explains the CatBoost class score; "
                    "displayed class probabilities are calibrated afterwards."
                ),

            "baseValue":
                base_value,

            "topFeatures":
                contributions[:5],

            "allFeatures":
                contributions,

            "method":
                "CatBoost SHAP values",
        }

    except Exception as exc:
        # Classification must remain available even if explanation generation
        # fails on a particular runtime/model build.
        return {
            "available":
                False,

            "predictedClass":
                source_class,

            "predictedClassLabel":
                CLASS_LABELS[source_class],

            "topFeatures":
                [],

            "allFeatures":
                [],

            "method":
                "CatBoost SHAP values",

            "error":
                str(exc),
        }



def classify_live_hotspot(
    hotspot: dict[str, Any],
) -> dict[str, Any]:

    _load_model()

    X, metadata = (
        build_live_feature_vector(
            hotspot
        )
    )

    # --------------------------------------------------------
    # RAW CATBOOST PROBABILITIES
    # --------------------------------------------------------

    raw_probabilities = (
        _model.predict_proba(
            X
        )
    )

    raw_probabilities = np.asarray(
        raw_probabilities,
        dtype=np.float64,
    )

    if raw_probabilities.shape != (
        1,
        3,
    ):

        raise RuntimeError(
            "Unexpected classifier probability shape: "
            f"{raw_probabilities.shape}"
        )

    # --------------------------------------------------------
    # FROZEN CALIBRATION
    # --------------------------------------------------------
    #
    # Step 25 calibration contract:
    # multinomial logistic regression on
    # log CatBoost probabilities.
    # --------------------------------------------------------

    log_probability_features = np.log(
        np.clip(
            raw_probabilities,
            1e-12,
            1.0,
        )
    )

    calibrated_probabilities = (
        _calibrator.predict_proba(
            log_probability_features
        )
    )

    calibrated_probabilities = np.asarray(
        calibrated_probabilities,
        dtype=np.float64,
    )

    if calibrated_probabilities.shape != (
        1,
        3,
    ):

        raise RuntimeError(
            "Unexpected calibrated probability shape: "
            f"{calibrated_probabilities.shape}"
        )

    probabilities = (
        calibrated_probabilities[
            0
        ]
    )

    predicted_index = int(
        np.argmax(
            probabilities
        )
    )

    source_class = (
        CLASS_NAMES[
            predicted_index
        ]
    )

    confidence = float(
        probabilities[
            predicted_index
        ]
    )

    shap_explanation = _build_shap_explanation(
        X=X,
        predicted_index=predicted_index,
        source_class=source_class,
    )



    probability_map = {
        CLASS_NAMES[i]:
            float(
                probabilities[i]
            )
        for i in range(
            len(
                CLASS_NAMES
            )
        )
    }

    raw_probability_map = {
        CLASS_NAMES[i]:
            float(
                raw_probabilities[
                    0,
                    i,
                ]
            )
        for i in range(
            len(
                CLASS_NAMES
            )
        )
    }

    temporal_status = metadata[
        "temporalStatus"
    ]

    temporal = metadata[
        "temporalFeatures"
    ]

    osm = metadata[
        "osmFeatures"
    ]

    thermal_change = metadata[
        "thermalChange"
    ]

    thermal_status = thermal_change[
        "status"
    ]

    # --------------------------------------------------------
    # FACTUAL EVIDENCE TEXT
    # --------------------------------------------------------

    evidence = []

    evidence.append(
        (
            "Source classification generated from "
            "26 FIRMS, temporal-history and OSM features."
        )
    )

    evidence.append(
        (
            f"{int(temporal['detections_30d'])} "
            "strictly earlier FIRMS detections "
            "were observed within 1 km during "
            "the previous 30 days."
        )
    )

    evidence.append(
        (
            f"{int(temporal['distinct_active_days_30d'])} "
            "distinct historical active dates "
            "were observed in that window."
        )
    )

    evidence.append(
        (
            "Nearest OSM strong-industrial "
            f"context: "
            f"{osm['distance_to_strong_industrial_km']:.2f} km."
        )
    )

    evidence.append(
        (
            "Nearest OSM vegetation/agriculture "
            f"context: "
            f"{osm['distance_to_vegetation_km']:.2f} km."
        )
    )

    if (
        thermal_change[
            "historicalMedianFrp"
        ]
        is not None
        and thermal_change[
            "currentFrp"
        ]
        is not None
    ):
        evidence.append(
            (
                "Current FRP "
                f"{thermal_change['currentFrp']:.2f} MW "
                "versus local 30-day historical median "
                f"{thermal_change['historicalMedianFrp']:.2f} MW."
            )
        )

    evidence.append(
        (
            "Thermal-change status: "
            f"{thermal_status}."
        )
    )

    # --------------------------------------------------------
    # RESULT
    # --------------------------------------------------------

    return {
        "modelVersion":
            _feature_spec[
                "model_version"
            ],

        "architecture":
            _feature_spec[
                "architecture"
            ],

        "sourceClass":
            source_class,

        "label":
            CLASS_LABELS[
                source_class
            ],

        "confidence":
            confidence,

        "confidencePercent":
            round(
                confidence
                * 100.0,
                2,
            ),

        "probabilities": {
            "industrialFireCandidate":
                probability_map[
                    "industrial_fire_candidate"
                ],

            "naturalVegetationFire":
                probability_map[
                    "natural_vegetation_fire"
                ],

            "otherUncertain":
                probability_map[
                    "other_uncertain"
                ],
        },

        "rawProbabilities": {
            "industrialFireCandidate":
                raw_probability_map[
                    "industrial_fire_candidate"
                ],

            "naturalVegetationFire":
                raw_probability_map[
                    "natural_vegetation_fire"
                ],

            "otherUncertain":
                raw_probability_map[
                    "other_uncertain"
                ],
        },

        "temporalStatus":
            temporal_status,

        "temporal": {
            "detections3d":
                int(
                    temporal[
                        "detections_3d"
                    ]
                ),

            "detections7d":
                int(
                    temporal[
                        "detections_7d"
                    ]
                ),

            "detections10d":
                int(
                    temporal[
                        "detections_10d"
                    ]
                ),

            "detections30d":
                int(
                    temporal[
                        "detections_30d"
                    ]
                ),

            "distinctActiveDays30d":
                int(
                    temporal[
                        "distinct_active_days_30d"
                    ]
                ),

            "frpRatioToHistory":
                (
                    temporal[
                        "frp_ratio_to_history"
                    ]
                ),

            "activeDaysFraction30d":
                temporal[
                    "active_days_fraction_30d"
                ],
        },

        "thermalChange":
            thermal_change,

        "combinedInterpretation":
            _combined_interpretation(
                source_class,
                temporal_status,
                thermal_status,
            ),

        "osmContext": {
            "distanceToStrongIndustrialKm":
                osm[
                    "distance_to_strong_industrial_km"
                ],

            "distanceToSupportingIndustrialKm":
                osm[
                    "distance_to_supporting_industrial_km"
                ],

            "distanceToInfrastructureKm":
                osm[
                    "distance_to_infrastructure_km"
                ],

            "distanceToVegetationKm":
                osm[
                    "distance_to_vegetation_km"
                ],

            "industrialVsVegetationDistanceKm":
                osm[
                    "strong_industrial_vs_vegetation_distance_km"
                ],
        },

        "evidence":
            evidence,

        "shapExplanation":
            shap_explanation,

        "featureQuality": {
            "trainingMedianFilled":
                metadata[
                    "missingFeaturesFilledFromTrainingMedians"
                ],

            "trainingMedianFillCount":
                len(
                    metadata[
                        "missingFeaturesFilledFromTrainingMedians"
                    ]
                ),
        },

        "interpretation":
            _combined_interpretation(
                source_class,
                temporal_status,
                thermal_status,
            ),

        "industrialCandidateNotice":
            (
                "Verification recommended."
                if source_class
                == "industrial_fire_candidate"
                else None
            ),
    }


# ============================================================
# SERVICE STATUS
# ============================================================

def get_live_ml_status() -> dict[str, Any]:

    try:

        _load_model()
        _load_osm_context()

        return {
            "available":
                True,

            "modelVersion":
                _feature_spec[
                    "model_version"
                ],

            "architecture":
                _feature_spec[
                    "architecture"
                ],

            "featureCount":
                len(
                    _feature_spec[
                        "features"
                    ]
                ),

            "classes":
                CLASS_NAMES,

            "temporalRadiusKm":
                TEMPORAL_RADIUS_KM,

            "historyDays":
                HISTORY_DAYS,

            "localOsmContext":
                True,

            "calibratedProbabilities":
                True,

            "thermalChangeDetection":
                True,

            "thermalChangeMethod":
                "30-day local median/MAD heuristic with sample-size reliability gating",

            "status":
                "CatBoost source classifier ready",
        }

    except Exception as exc:

        return {
            "available":
                False,

            "error":
                str(exc),
        }