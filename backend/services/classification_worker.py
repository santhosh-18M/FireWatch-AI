import asyncio
import logging
import math

from services.database_service import (
    MODEL_VERSION,
    get_unclassified_observations,
    save_classification_failure,
    save_source_classification,
)

from services.live_ml_service import (
    classify_live_hotspot,
)


logger = logging.getLogger(__name__)


# Keep each pass bounded.
BATCH_SIZE = 100

# Prevent a permanently broken row from being retried repeatedly
# during the same ingestion cycle.
MAX_PASSES_PER_CYCLE = 20


def _validate_probability(
    value,
    name: str,
) -> float:

    number = float(value)

    if not math.isfinite(number):
        raise ValueError(
            f"{name} probability is not finite."
        )

    if number < 0.0 or number > 1.0:
        raise ValueError(
            f"{name} probability is outside [0, 1]."
        )

    return number


def _extract_classification(
    result: dict,
) -> dict:

    if not isinstance(result, dict):
        raise ValueError(
            "Classifier did not return a dictionary."
        )

    model_version = result.get(
        "modelVersion"
    )

    if model_version != MODEL_VERSION:
        raise ValueError(
            "Unexpected model version: "
            f"{model_version}"
        )

    source_class = result.get(
        "sourceClass"
    )

    allowed_classes = {
        "industrial_fire_candidate",
        "natural_vegetation_fire",
        "other_uncertain",
    }

    if source_class not in allowed_classes:
        raise ValueError(
            f"Unexpected source class: {source_class}"
        )

    probabilities = result.get(
        "probabilities"
    )

    if not isinstance(
        probabilities,
        dict,
    ):
        raise ValueError(
            "Classifier probabilities are missing."
        )

    industrial = _validate_probability(
        probabilities.get(
            "industrialFireCandidate"
        ),
        "industrial",
    )

    natural = _validate_probability(
        probabilities.get(
            "naturalVegetationFire"
        ),
        "natural",
    )

    other = _validate_probability(
        probabilities.get(
            "otherUncertain"
        ),
        "other",
    )

    probability_values = [
        industrial,
        natural,
        other,
    ]

    probability_sum = sum(
        probability_values
    )

    if abs(
        probability_sum - 1.0
    ) > 0.02:
        raise ValueError(
            "Calibrated probabilities do not sum to 1. "
            f"Received {probability_sum}"
        )

    classes = [
        "industrial_fire_candidate",
        "natural_vegetation_fire",
        "other_uncertain",
    ]

    expected_class = classes[
        max(
            range(3),
            key=lambda index:
                probability_values[index],
        )
    ]

    if source_class != expected_class:
        raise ValueError(
            "sourceClass does not match "
            "calibrated-probability argmax."
        )

    temporal_status = result.get(
        "temporalStatus"
    )

    thermal_change = result.get(
        "thermalChange"
    )

    thermal_change_status = None

    if isinstance(
        thermal_change,
        dict,
    ):
        thermal_change_status = (
            thermal_change.get(
                "status"
            )
        )

    feature_quality = result.get(
        "featureQuality"
    )

    missing_count = 0

    if isinstance(
        feature_quality,
        dict,
    ):
        try:
            missing_count = int(
                feature_quality.get(
                    "trainingMedianFillCount",
                    0,
                )
                or 0
            )
        except (
            TypeError,
            ValueError,
        ):
            missing_count = 0

    missing_count = max(
        0,
        min(
            missing_count,
            26,
        ),
    )

    feature_completeness = (
        26 - missing_count
    )

    return {
        "modelVersion":
            model_version,

        "sourceClass":
            source_class,

        "industrialProbability":
            industrial,

        "naturalProbability":
            natural,

        "otherProbability":
            other,

        "temporalStatus":
            temporal_status,

        "thermalChangeStatus":
            thermal_change_status,

        "featureCompleteness":
            feature_completeness,
    }


def _classify_one(
    observation: dict,
) -> bool:

    observation_id = int(
        observation[
            "observationId"
        ]
    )

    hotspot_id = str(
        observation[
            "id"
        ]
    )

    try:

        # This is the SAME frozen production classifier used
        # by interactive FireWatch analysis.
        result = classify_live_hotspot(
            observation
        )

        parsed = _extract_classification(
            result
        )

        save_source_classification(
            observation_id=
                observation_id,

            hotspot_id=
                hotspot_id,

            model_version=
                parsed[
                    "modelVersion"
                ],

            source_class=
                parsed[
                    "sourceClass"
                ],

            industrial_probability=
                parsed[
                    "industrialProbability"
                ],

            natural_probability=
                parsed[
                    "naturalProbability"
                ],

            other_probability=
                parsed[
                    "otherProbability"
                ],

            temporal_status=
                parsed[
                    "temporalStatus"
                ],

            thermal_change_status=
                parsed[
                    "thermalChangeStatus"
                ],

            feature_completeness=
                parsed[
                    "featureCompleteness"
                ],
        )

        logger.info(
            "Classified %s -> %s",
            hotspot_id,
            parsed[
                "sourceClass"
            ],
        )

        return True

    except Exception as exc:

        logger.exception(
            "Classification failed for %s",
            hotspot_id,
        )

        try:

            save_classification_failure(
                observation_id=
                    observation_id,

                hotspot_id=
                    hotspot_id,

                model_version=
                    MODEL_VERSION,

                error_message=
                    str(exc),
            )

        except Exception:

            logger.exception(
                "Could not persist classification "
                "failure for %s",
                hotspot_id,
            )

        return False


async def classify_pending_observations():
    """
    Classify post-deployment FIRMS observations.

    Processing is sequential intentionally:
    - avoids large simultaneous CPU/SQLite load;
    - one failure cannot terminate the entire batch;
    - each observation uses the existing production pipeline.
    """

    processed_ids = set()

    total_success = 0
    total_failed = 0

    for _ in range(
        MAX_PASSES_PER_CYCLE
    ):

        observations = (
            get_unclassified_observations(
                model_version=
                    MODEL_VERSION,

                limit=
                    BATCH_SIZE,
            )
        )

        # Failed rows are eligible for retry on future cycles,
        # but do not retry the same failed row endlessly inside
        # this cycle.
        observations = [
            observation
            for observation
            in observations
            if observation[
                "observationId"
            ]
            not in processed_ids
        ]

        if not observations:
            break

        for observation in observations:

            observation_id = int(
                observation[
                    "observationId"
                ]
            )

            processed_ids.add(
                observation_id
            )

            success = await asyncio.to_thread(
                _classify_one,
                observation,
            )

            if success:
                total_success += 1
            else:
                total_failed += 1

        if len(observations) < BATCH_SIZE:
            break

    logger.info(
        "Automatic classification cycle complete: "
        "success=%s failed=%s",
        total_success,
        total_failed,
    )

    return {
        "successful":
            total_success,

        "failed":
            total_failed,
    }