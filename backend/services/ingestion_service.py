import asyncio
import logging
import os

from services.classification_worker import (
    classify_pending_observations,
)

from services.firms_service import (
    get_india_hotspots,
)


logger = logging.getLogger(__name__)


DEFAULT_INTERVAL_SECONDS = 1800
MIN_INTERVAL_SECONDS = 300


def _get_interval_seconds() -> int:

    try:

        interval = int(
            os.getenv(
                "FIRMS_INGESTION_INTERVAL_SECONDS",
                str(
                    DEFAULT_INTERVAL_SECONDS
                ),
            )
        )

    except ValueError:

        interval = (
            DEFAULT_INTERVAL_SECONDS
        )

    return max(
        interval,
        MIN_INTERVAL_SECONDS,
    )


async def run_ingestion_once():
    """
    One complete automatic FireWatch ingestion cycle.

    1. Fetch NASA FIRMS.
    2. Persist/upsert observations.
    3. Classify eligible new observations.
    """

    try:

        hotspots = (
            await get_india_hotspots()
        )

        logger.info(
            "NASA FIRMS ingestion complete. "
            "UI observations returned: %s",
            len(hotspots),
        )

    except asyncio.CancelledError:
        raise

    except Exception:

        logger.exception(
            "NASA FIRMS ingestion failed."
        )

        return {
            "ingestion":
                "failed",

            "classification":
                "not_started",
        }

    try:

        classification_result = (
            await classify_pending_observations()
        )

    except asyncio.CancelledError:
        raise

    except Exception:

        logger.exception(
            "Automatic classification cycle failed."
        )

        classification_result = {
            "successful":
                0,

            "failed":
                0,

            "status":
                "worker_failed",
        }

    return {
        "ingestion":
            "success",

        "uiHotspots":
            len(hotspots),

        "classification":
            classification_result,
    }


async def ingestion_loop():

    interval = (
        _get_interval_seconds()
    )

    logger.info(
        "Automatic FIRMS ingestion enabled. "
        "Interval=%s seconds",
        interval,
    )

    while True:

        try:

            await run_ingestion_once()

            await asyncio.sleep(
                interval
            )

        except asyncio.CancelledError:

            logger.info(
                "Automatic FIRMS ingestion stopped."
            )

            raise

        except Exception:

            logger.exception(
                "Unexpected ingestion-loop error."
            )

            await asyncio.sleep(
                interval
            )