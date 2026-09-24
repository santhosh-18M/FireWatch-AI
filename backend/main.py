import asyncio
import logging
from contextlib import asynccontextmanager

from dotenv import load_dotenv

from fastapi import FastAPI
from fastapi.middleware.cors import (
    CORSMiddleware,
)

from routes import (
    alerts,
    analysis,
    hotspots,
    persistence,
    persistence_scan,
    prediction,
    response,
    satellite,
    storage,
)

from services.database_service import (
    get_classification_storage_status,
    init_database,
    initialize_classification_cutoff,
)

from services.ingestion_service import (
    ingestion_loop,
)

from services.live_ml_service import (
    get_live_ml_status,
)


# =========================================================
# ENVIRONMENT
# =========================================================

load_dotenv()


# =========================================================
# LOGGING
# =========================================================

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s | "
        "%(levelname)s | "
        "%(name)s | "
        "%(message)s"
    ),
)

logger = logging.getLogger(
    __name__
)


# =========================================================
# APPLICATION LIFESPAN
# =========================================================

@asynccontextmanager
async def lifespan(
    app: FastAPI,
):

    # -----------------------------------------------------
    # 1. Initialize/migrate SQLite first.
    # -----------------------------------------------------

    init_database()

    # -----------------------------------------------------
    # 2. Freeze deployment cutoff once.
    #
    # Existing historical FIRMS rows remain historical
    # evidence and are not automatically backfilled.
    # -----------------------------------------------------

    cutoff = (
        initialize_classification_cutoff()
    )

    logger.info(
        "FireWatch classification cutoff: %s",
        cutoff,
    )

    # -----------------------------------------------------
    # 3. Start autonomous ingestion.
    #
    # React/browser does NOT need to be open.
    # -----------------------------------------------------

    ingestion_task = asyncio.create_task(
        ingestion_loop(),
        name="firewatch-firms-ingestion",
    )

    try:

        yield

    finally:

        # -------------------------------------------------
        # Graceful shutdown
        # -------------------------------------------------

        ingestion_task.cancel()

        try:

            await ingestion_task

        except asyncio.CancelledError:

            pass


# =========================================================
# FASTAPI APPLICATION
# =========================================================

app = FastAPI(
    title=
        "FireWatch AI API",

    description=(
        "AI-enabled geospatial thermal monitoring system "
        "integrating NASA FIRMS observations, causal "
        "historical recurrence, OpenStreetMap geospatial "
        "context, a frozen calibrated source classifier, "
        "thermal-change analysis, Copernicus Sentinel-2 "
        "contextual evidence, and persistent GIS storage."
    ),

    version=
        "1.0.0",

    lifespan=
        lifespan,
)


# =========================================================
# CORS
# =========================================================

app.add_middleware(
    CORSMiddleware,

    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],

    allow_credentials=True,

    allow_methods=[
        "*"
    ],

    allow_headers=[
        "*"
    ],
)


# =========================================================
# ROUTES
# =========================================================

app.include_router(
    hotspots.router
)

app.include_router(
    analysis.router
)

app.include_router(
    alerts.router
)

app.include_router(
    response.router
)

app.include_router(
    persistence.router
)

app.include_router(
    persistence_scan.router
)

app.include_router(
    satellite.router
)

app.include_router(
    storage.router
)

# Legacy compatibility route only.
app.include_router(
    prediction.router
)


# =========================================================
# ROOT
# =========================================================

@app.get("/")
async def root():

    ml_status = (
        get_live_ml_status()
    )

    classification_storage = (
        get_classification_storage_status()
    )

    return {
        "name":
            "FireWatch AI",

        "status":
            "online",

        "systemType":
            (
                "AI-enabled geospatial thermal "
                "anomaly monitoring system"
            ),

        "automaticIngestion":
            {
                "enabled":
                    True,

                "browserRequired":
                    False,

                "note":
                    (
                        "Automatic ingestion runs while "
                        "the FireWatch backend process "
                        "is running."
                    ),
            },

        "services": [
            "NASA FIRMS thermal anomaly ingestion",
            "Automatic FIRMS background ingestion",
            "Persistent GIS storage",
            "Automatic frozen-model source classification",
            "OpenStreetMap geospatial context",
            "Reverse geocoding",
            "Causal historical FIRMS recurrence analysis",
            "Frozen ML source classification",
            "Calibrated source probabilities",
            "Temporal behaviour classification",
            "Thermal-change analysis",
            "Copernicus Sentinel-2 contextual evidence",
            "NDVI contextual analysis",
            "Heuristic risk analysis",
            "Incident response support",
            "Rule-based alerts",
        ],

        "modelStatus": {
            "available":
                ml_status.get(
                    "available",
                    False,
                ),

            "modelVersion":
                ml_status.get(
                    "modelVersion"
                ),

            "architecture":
                ml_status.get(
                    "architecture"
                ),

            "featureCount":
                ml_status.get(
                    "featureCount"
                ),

            "classes":
                ml_status.get(
                    "classes"
                ),

            "calibratedProbabilities":
                ml_status.get(
                    "calibratedProbabilities"
                ),

            "temporalRadiusKm":
                ml_status.get(
                    "temporalRadiusKm"
                ),

            "historyDays":
                ml_status.get(
                    "historyDays"
                ),

            "localOsmContext":
                ml_status.get(
                    "localOsmContext"
                ),
        },

        "classificationStorage":
            classification_storage,

        "classificationNotice":
            (
                "Industrial outputs are decision-support "
                "candidates and do not independently "
                "confirm the physical cause of a fire."
            ),

        "satelliteStatus":
            (
                "Sentinel-2 contextual evidence active"
            ),

        "storageStatus":
            (
                "Persistent GIS storage active"
            ),
    }


# =========================================================
# HEALTH
# =========================================================

@app.get("/health")
async def health():

    ml_status = (
        get_live_ml_status()
    )

    classification_storage = (
        get_classification_storage_status()
    )

    return {
        "status":
            "ok",

        "database":
            "available",

        "automaticIngestion":
            "enabled",

        "sourceClassifier":
            (
                "available"
                if ml_status.get(
                    "available",
                    False,
                )
                else
                "unavailable"
            ),

        "modelVersion":
            ml_status.get(
                "modelVersion"
            ),

        "classificationStorage":
            classification_storage,
    }