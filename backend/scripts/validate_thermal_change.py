"""
FireWatch — Thermal Change Validation Scanner V2
=================================================

Purpose
-------
Validate FireWatch thermal-change detection using REAL NASA FIRMS
observations stored in firewatch.db.

Rules:
- Previous 30 days only
- Strictly earlier observations only
- <= 1 km
- No future leakage
- No synthetic observations
- No database modification
- No model retraining

Baseline reliability:
    < 5 samples   -> INSUFFICIENT
    5-9 samples  -> LOW
    10-19         -> MODERATE
    >= 20         -> HIGH

Thermal status:
    INSUFFICIENT_HISTORY
    NORMAL
    ELEVATED
    ABNORMAL

IMPORTANT:
Thermal-change status describes deviation from the recent local
FIRMS baseline. It does NOT independently confirm an industrial fire.
"""

from __future__ import annotations

import math
import sqlite3
import sys

from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np


# ============================================================
# PATHS
# ============================================================

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent

DATABASE_PATH = (
    BACKEND_DIR
    / "data"
    / "firewatch.db"
)


# ============================================================
# CONFIGURATION
# ============================================================

EARTH_RADIUS_KM = 6371.0088

HISTORY_DAYS = 30
RADIUS_KM = 1.0

TOP_RESULTS = 25


# ============================================================
# OPTIONAL TARGET
# ============================================================
#
# Our known real Hazira-area escalation:
#
# 10 Sep 2026
# 21.10014, 72.63404
#
# The scanner will specially report the closest observation
# to this coordinate/date.
# ============================================================

TARGET_DATE = "2026-09-10"

TARGET_LAT = 21.10014
TARGET_LNG = 72.63404


# ============================================================
# DATETIME
# ============================================================

def parse_datetime(
    value: str,
) -> datetime:

    text = str(value).strip()

    if text.endswith("Z"):
        text = (
            text[:-1]
            + "+00:00"
        )

    dt = datetime.fromisoformat(
        text
    )

    if dt.tzinfo is None:
        dt = dt.replace(
            tzinfo=timezone.utc
        )

    return dt.astimezone(
        timezone.utc
    )


# ============================================================
# FLOAT
# ============================================================

def optional_float(
    value: Any,
) -> float | None:

    if value is None:
        return None

    try:
        number = float(value)

    except (
        TypeError,
        ValueError,
    ):
        return None

    if not math.isfinite(number):
        return None

    return number


# ============================================================
# DISTANCE
# ============================================================

def haversine_km(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> float:

    lat1_rad = math.radians(
        lat1
    )

    lat2_rad = math.radians(
        lat2
    )

    delta_lat = math.radians(
        lat2 - lat1
    )

    delta_lng = math.radians(
        lng2 - lng1
    )

    a = (
        math.sin(
            delta_lat / 2
        ) ** 2
        +
        math.cos(
            lat1_rad
        )
        *
        math.cos(
            lat2_rad
        )
        *
        math.sin(
            delta_lng / 2
        ) ** 2
    )

    c = (
        2
        *
        math.atan2(
            math.sqrt(a),
            math.sqrt(1 - a),
        )
    )

    return (
        EARTH_RADIUS_KM
        *
        c
    )


# ============================================================
# STATISTICS
# ============================================================

def calculate_stats(
    values: list[float],
) -> dict[str, float | None]:

    if not values:

        return {
            "mean": None,
            "median": None,
            "max": None,
            "mad": None,
        }

    arr = np.asarray(
        values,
        dtype=np.float64,
    )

    median = float(
        np.median(
            arr
        )
    )

    mad = float(
        np.median(
            np.abs(
                arr - median
            )
        )
    )

    return {
        "mean":
            float(
                np.mean(
                    arr
                )
            ),

        "median":
            median,

        "max":
            float(
                np.max(
                    arr
                )
            ),

        "mad":
            mad,
    }


def robust_z(
    current: float | None,
    median: float | None,
    mad: float | None,
) -> float | None:

    if (
        current is None
        or median is None
        or mad is None
        or mad <= 0
    ):
        return None

    return (
        0.6745
        *
        (
            current
            - median
        )
        /
        mad
    )


# ============================================================
# THERMAL CHANGE V2
# ============================================================

def classify_change(
    current_frp: float | None,
    current_brightness: float | None,
    history: list[dict[str, Any]],
) -> dict[str, Any]:

    frp_values = [
        item["frp"]
        for item in history
        if item["frp"] is not None
    ]

    brightness_values = [
        item["brightness"]
        for item in history
        if item["brightness"] is not None
    ]

    paired = [
        item
        for item in history
        if (
            item["frp"] is not None
            and item["brightness"] is not None
        )
    ]

    paired_count = len(
        paired
    )


    # ========================================================
    # RELIABILITY
    # ========================================================

    if paired_count < 5:

        reliability = (
            "INSUFFICIENT"
        )

    elif paired_count < 10:

        reliability = (
            "LOW"
        )

    elif paired_count < 20:

        reliability = (
            "MODERATE"
        )

    else:

        reliability = (
            "HIGH"
        )


    # ========================================================
    # STATS
    # ========================================================

    frp_stats = (
        calculate_stats(
            frp_values
        )
    )

    brightness_stats = (
        calculate_stats(
            brightness_values
        )
    )


    # ========================================================
    # FRP RATIO
    # ========================================================

    frp_ratio = None

    if (
        current_frp is not None
        and frp_stats[
            "median"
        ] is not None
        and frp_stats[
            "median"
        ] > 0
    ):

        frp_ratio = (
            current_frp
            /
            frp_stats[
                "median"
            ]
        )


    # ========================================================
    # BRIGHTNESS DELTA
    # ========================================================

    brightness_delta = None

    if (
        current_brightness
        is not None
        and
        brightness_stats[
            "median"
        ] is not None
    ):

        brightness_delta = (
            current_brightness
            -
            brightness_stats[
                "median"
            ]
        )


    # ========================================================
    # ROBUST Z
    # ========================================================

    frp_z = robust_z(
        current_frp,
        frp_stats[
            "median"
        ],
        frp_stats[
            "mad"
        ],
    )


    brightness_z = robust_z(
        current_brightness,
        brightness_stats[
            "median"
        ],
        brightness_stats[
            "mad"
        ],
    )


    reasons = []


    # ========================================================
    # INSUFFICIENT
    # ========================================================

    if paired_count < 5:

        status = (
            "INSUFFICIENT_HISTORY"
        )

        reasons.append(
            (
                "Fewer than 5 paired "
                "historical observations."
            )
        )


    # ========================================================
    # LOW RELIABILITY
    # ========================================================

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
            brightness_z is not None
            and brightness_z >= 4.0
        )

        moderate_brightness = (
            brightness_z is not None
            and brightness_z >= 2.5
        )

        strong_frp_z = (
            frp_z is not None
            and frp_z >= 4.0
        )


        # ----------------------------------------------------
        # ABNORMAL
        #
        # Sparse history requires corroboration.
        # ----------------------------------------------------

        if (
            strong_frp_ratio
            and
            (
                strong_brightness
                or
                (
                    brightness_delta
                    is not None
                    and
                    brightness_delta
                    >= 15.0
                )
            )
        ):

            status = (
                "ABNORMAL"
            )

            reasons.append(
                (
                    "FRP is at least 3x "
                    "the historical median."
                )
            )

            reasons.append(
                (
                    "Brightness independently "
                    "supports the escalation."
                )
            )


        # ----------------------------------------------------
        # ELEVATED
        # ----------------------------------------------------

        elif (
            strong_frp_ratio
            or
            (
                moderate_frp_ratio
                and
                (
                    moderate_brightness
                    or
                    strong_frp_z
                )
            )
            or
            (
                strong_brightness
                and
                strong_frp_z
            )
        ):

            status = (
                "ELEVATED"
            )

            reasons.append(
                (
                    "Thermal activity is elevated, "
                    "but the baseline contains fewer "
                    "than 10 paired observations."
                )
            )


        # ----------------------------------------------------
        # NORMAL
        # ----------------------------------------------------

        else:

            status = (
                "NORMAL"
            )

            reasons.append(
                (
                    "No sufficiently corroborated "
                    "thermal escalation detected."
                )
            )


    # ========================================================
    # MODERATE / HIGH RELIABILITY
    # ========================================================

    else:

        abnormal_signals = 0
        elevated_signals = 0


        # ----------------------------------------------------
        # FRP Z
        # ----------------------------------------------------

        if (
            frp_z is not None
            and frp_z >= 4.0
        ):

            abnormal_signals += 1

            reasons.append(
                (
                    "Current FRP is a strong "
                    "robust outlier."
                )
            )

        elif (
            frp_z is not None
            and frp_z >= 2.5
        ):

            elevated_signals += 1

            reasons.append(
                (
                    "Current FRP is elevated "
                    "relative to history."
                )
            )


        # ----------------------------------------------------
        # BRIGHTNESS Z
        # ----------------------------------------------------

        if (
            brightness_z is not None
            and brightness_z >= 4.0
        ):

            abnormal_signals += 1

            reasons.append(
                (
                    "Current brightness is a "
                    "strong robust outlier."
                )
            )

        elif (
            brightness_z is not None
            and brightness_z >= 2.5
        ):

            elevated_signals += 1

            reasons.append(
                (
                    "Current brightness is "
                    "elevated relative to history."
                )
            )


        # ----------------------------------------------------
        # FRP RATIO
        # ----------------------------------------------------

        if (
            frp_ratio is not None
            and frp_ratio >= 3.0
        ):

            abnormal_signals += 1

            reasons.append(
                (
                    "Current FRP is at least "
                    "3x the historical median."
                )
            )

        elif (
            frp_ratio is not None
            and frp_ratio >= 1.75
        ):

            elevated_signals += 1

            reasons.append(
                (
                    "Current FRP is at least "
                    "1.75x the historical median."
                )
            )


        # ----------------------------------------------------
        # STATUS
        # ----------------------------------------------------

        if abnormal_signals >= 1:

            status = (
                "ABNORMAL"
            )

        elif elevated_signals >= 1:

            status = (
                "ELEVATED"
            )

        else:

            status = (
                "NORMAL"
            )

            reasons.append(
                (
                    "Current FRP and brightness "
                    "are consistent with the "
                    "recent local baseline."
                )
            )


    return {

        "status":
            status,

        "baselineReliability":
            reliability,

        "pairedSamples":
            paired_count,

        "frpStats":
            frp_stats,

        "brightnessStats":
            brightness_stats,

        "frpRatio":
            frp_ratio,

        "frpRobustZ":
            frp_z,

        "brightnessDelta":
            brightness_delta,

        "brightnessRobustZ":
            brightness_z,

        "reasons":
            reasons,
    }


# ============================================================
# DATABASE
# ============================================================

def load_observations() -> list[dict[str, Any]]:

    if not DATABASE_PATH.exists():

        raise FileNotFoundError(
            DATABASE_PATH
        )


    connection = (
        sqlite3.connect(
            DATABASE_PATH
        )
    )

    connection.row_factory = (
        sqlite3.Row
    )


    try:

        rows = (
            connection.execute(
                """
                SELECT
                    id,
                    hotspot_id,
                    latitude,
                    longitude,
                    brightness,
                    frp,
                    confidence,
                    raw_confidence,
                    satellite,
                    instrument,
                    acquired_at
                FROM firms_observations
                WHERE
                    latitude IS NOT NULL
                    AND longitude IS NOT NULL
                    AND acquired_at IS NOT NULL
                ORDER BY
                    acquired_at ASC,
                    id ASC
                """
            )
            .fetchall()
        )

    finally:

        connection.close()


    observations = []


    for row in rows:

        try:

            acquired_at = (
                parse_datetime(
                    row[
                        "acquired_at"
                    ]
                )
            )

            lat = float(
                row[
                    "latitude"
                ]
            )

            lng = float(
                row[
                    "longitude"
                ]
            )

        except (
            TypeError,
            ValueError,
        ):

            continue


        observations.append(
            {

                "id":
                    row["id"],

                "hotspot_id":
                    row[
                        "hotspot_id"
                    ],

                "latitude":
                    lat,

                "longitude":
                    lng,

                "brightness":
                    optional_float(
                        row[
                            "brightness"
                        ]
                    ),

                "frp":
                    optional_float(
                        row[
                            "frp"
                        ]
                    ),

                "confidence":
                    optional_float(
                        row[
                            "confidence"
                        ]
                    ),

                "raw_confidence":
                    row[
                        "raw_confidence"
                    ],

                "satellite":
                    row[
                        "satellite"
                    ],

                "instrument":
                    row[
                        "instrument"
                    ],

                "acquired_at":
                    acquired_at,
            }
        )


    return observations


# ============================================================
# SCANNER
# ============================================================

def scan(
    observations: list[dict[str, Any]],
) -> tuple[
    list[dict[str, Any]],
    dict[str, Any] | None,
]:

    history_window = deque()

    results = []

    target_result = None

    target_distance = float(
        "inf"
    )


    for index, current in enumerate(
        observations
    ):

        current_time = (
            current[
                "acquired_at"
            ]
        )


        cutoff = (
            current_time
            -
            timedelta(
                days=HISTORY_DAYS
            )
        )


        while (
            history_window
            and
            history_window[0][
                "acquired_at"
            ]
            < cutoff
        ):

            history_window.popleft()


        local_history = []


        for historical in history_window:

            if (
                historical[
                    "acquired_at"
                ]
                >= current_time
            ):
                continue


            distance = (
                haversine_km(
                    current[
                        "latitude"
                    ],
                    current[
                        "longitude"
                    ],
                    historical[
                        "latitude"
                    ],
                    historical[
                        "longitude"
                    ],
                )
            )


            if distance > RADIUS_KM:
                continue


            local_history.append(
                historical
            )


        change = classify_change(

            current_frp=current[
                "frp"
            ],

            current_brightness=current[
                "brightness"
            ],

            history=local_history,
        )


        result = {

            **current,

            "historyCount":
                len(
                    local_history
                ),

            "change":
                change,
        }


        if change[
            "status"
        ] in {
            "ELEVATED",
            "ABNORMAL",
        }:

            results.append(
                result
            )


        # ====================================================
        # TARGET HAZIRA OBSERVATION
        # ====================================================

        if (
            current_time
            .date()
            .isoformat()
            ==
            TARGET_DATE
        ):

            distance_to_target = (
                haversine_km(
                    current[
                        "latitude"
                    ],
                    current[
                        "longitude"
                    ],
                    TARGET_LAT,
                    TARGET_LNG,
                )
            )


            if (
                distance_to_target
                <
                target_distance
            ):

                target_distance = (
                    distance_to_target
                )

                target_result = (
                    result
                )


        # ====================================================
        # CAUSAL INSERT
        # ====================================================
        #
        # Current observation becomes history only AFTER its
        # own features are calculated.
        # ====================================================

        history_window.append(
            current
        )


        if (
            (index + 1)
            % 500
            == 0
        ):

            print(
                (
                    f"Scanned "
                    f"{index + 1:,}"
                    "/"
                    f"{len(observations):,}"
                    " observations..."
                )
            )


    return (
        results,
        target_result,
    )


# ============================================================
# RANKING
# ============================================================

def result_score(
    result: dict[str, Any],
) -> tuple:

    change = (
        result[
            "change"
        ]
    )


    status_rank = {

        "ABNORMAL":
            2,

        "ELEVATED":
            1,

    }.get(
        change[
            "status"
        ],
        0,
    )


    reliability_rank = {

        "HIGH":
            3,

        "MODERATE":
            2,

        "LOW":
            1,

        "INSUFFICIENT":
            0,

    }.get(
        change[
            "baselineReliability"
        ],
        0,
    )


    ratio = (
        change[
            "frpRatio"
        ]
        or 0
    )


    return (
        status_rank,
        reliability_rank,
        ratio,
        result[
            "historyCount"
        ],
    )


# ============================================================
# FORMAT
# ============================================================

def fmt(
    value: float | None,
    digits: int = 2,
) -> str:

    if value is None:
        return "-"

    return (
        f"{value:.{digits}f}"
    )


# ============================================================
# PRINT SINGLE RESULT
# ============================================================

def print_result(
    result: dict[str, Any],
    title: str,
) -> None:

    change = (
        result[
            "change"
        ]
    )


    frp_stats = (
        change[
            "frpStats"
        ]
    )


    brightness_stats = (
        change[
            "brightnessStats"
        ]
    )


    print()

    print(
        "=" * 90
    )

    print(
        title
    )

    print(
        "=" * 90
    )


    print(
        (
            "Hotspot ID: "
            f"{result['hotspot_id']}"
        )
    )


    print(
        (
            "Acquired: "
            f"{result['acquired_at'].isoformat()}"
        )
    )


    print(
        (
            "Coordinate: "
            f"{result['latitude']:.5f}, "
            f"{result['longitude']:.5f}"
        )
    )


    print(
        (
            "Satellite: "
            f"{result['satellite']}"
        )
    )


    print(
        (
            "Instrument: "
            f"{result['instrument']}"
        )
    )


    print()


    print(
        (
            "Thermal Change:       "
            f"{change['status']}"
        )
    )


    print(
        (
            "Baseline Reliability: "
            f"{change['baselineReliability']}"
        )
    )


    print(
        (
            "Prior observations:   "
            f"{result['historyCount']}"
        )
    )


    print(
        (
            "Paired samples:       "
            f"{change['pairedSamples']}"
        )
    )


    print()


    print(
        (
            "Current FRP:          "
            f"{fmt(result['frp'])} MW"
        )
    )


    print(
        (
            "Historical median:    "
            f"{fmt(frp_stats['median'])} MW"
        )
    )


    print(
        (
            "Historical mean:      "
            f"{fmt(frp_stats['mean'])} MW"
        )
    )


    print(
        (
            "Historical max:       "
            f"{fmt(frp_stats['max'])} MW"
        )
    )


    print(
        (
            "FRP ratio:            "
            f"{fmt(change['frpRatio'])}x"
        )
    )


    print(
        (
            "FRP robust z:         "
            f"{fmt(change['frpRobustZ'])}"
        )
    )


    print()


    print(
        (
            "Current brightness:   "
            f"{fmt(result['brightness'])} K"
        )
    )


    print(
        (
            "Historical median:    "
            f"{fmt(brightness_stats['median'])} K"
        )
    )


    print(
        (
            "Brightness delta:     "
            f"{fmt(change['brightnessDelta'])} K"
        )
    )


    print(
        (
            "Brightness robust z:  "
            f"{fmt(change['brightnessRobustZ'])}"
        )
    )


    print()

    print(
        "Evidence:"
    )


    for reason in change[
        "reasons"
    ]:

        print(
            f"  - {reason}"
        )


# ============================================================
# SUMMARY
# ============================================================

def print_summary(
    observations: list[dict[str, Any]],
    results: list[dict[str, Any]],
    target: dict[str, Any] | None,
) -> None:

    abnormal = [
        result
        for result in results
        if result[
            "change"
        ][
            "status"
        ]
        == "ABNORMAL"
    ]


    elevated = [
        result
        for result in results
        if result[
            "change"
        ][
            "status"
        ]
        == "ELEVATED"
    ]


    print()

    print(
        "=" * 90
    )

    print(
        "FIREWATCH THERMAL CHANGE VALIDATION V2"
    )

    print(
        "=" * 90
    )


    print(
        (
            "Observations scanned: "
            f"{len(observations):,}"
        )
    )


    print(
        (
            "ABNORMAL: "
            f"{len(abnormal):,}"
        )
    )


    print(
        (
            "ELEVATED: "
            f"{len(elevated):,}"
        )
    )


    if target is not None:

        print_result(
            target,
            (
                "TARGET REAL HAZIRA OBSERVATION "
                "— 10 SEPTEMBER 2026"
            ),
        )


    ranked = sorted(
        results,
        key=result_score,
        reverse=True,
    )


    print()

    print(
        "=" * 90
    )

    print(
        (
            "TOP REAL THERMAL ESCALATIONS "
            "(RELIABILITY-AWARE)"
        )
    )

    print(
        "=" * 90
    )


    for index, result in enumerate(
        ranked[
            :TOP_RESULTS
        ],
        start=1,
    ):

        print_result(
            result,
            (
                f"#{index} "
                f"{result['change']['status']} "
                f"— "
                f"{result['change']['baselineReliability']} "
                "BASELINE"
            ),
        )


    print()

    print(
        "=" * 90
    )

    print(
        "IMPORTANT INTERPRETATION"
    )

    print(
        "=" * 90
    )


    print(
        (
            "ABNORMAL means the current NASA FIRMS "
            "thermal observation is substantially different "
            "from its recent local thermal baseline."
        )
    )


    print(
        (
            "It does NOT independently confirm an "
            "industrial fire."
        )
    )


    print(
        (
            "FireWatch evaluates source context, temporal "
            "behaviour and thermal change separately."
        )
    )


# ============================================================
# MAIN
# ============================================================

def main() -> None:

    print(
        "FireWatch Thermal Change Validation V2"
    )

    print(
        f"Database: {DATABASE_PATH}"
    )

    print(
        (
            f"History: previous {HISTORY_DAYS} days"
        )
    )

    print(
        (
            f"Radius: <= {RADIUS_KM} km"
        )
    )

    print(
        "Current observation excluded from its own history."
    )

    print()


    try:

        observations = (
            load_observations()
        )

    except Exception as exc:

        print(
            (
                "Database error: "
                f"{exc}"
            )
        )

        sys.exit(
            1
        )


    print(
        (
            f"Loaded "
            f"{len(observations):,} "
            "real FIRMS observations."
        )
    )


    results, target = (
        scan(
            observations
        )
    )


    print_summary(
        observations,
        results,
        target,
    )


if __name__ == "__main__":
    main()