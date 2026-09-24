import asyncio

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from services.live_ml_service import (
    classify_live_hotspot,
)

from services.geocoding_service import (
    reverse_geocode,
)

from services.osm_service import (
    get_osm_context,
)

from services.persistence_service import (
    get_persistence_analysis,
)

from services.risk_service import (
    recommendation,
    score_fire,
)


router = APIRouter(
    prefix="/analysis",
    tags=["Analysis"],
)


# ==========================================================
# LIGHTWEIGHT LOCATION LOOKUP
# ==========================================================

@router.get("/location")
async def get_hotspot_location(
    lat: float = Query(
        ...,
        ge=-90,
        le=90,
    ),
    lng: float = Query(
        ...,
        ge=-180,
        le=180,
    ),
):
    """
    Lightweight reverse-geocoding endpoint.

    Called when the user selects a FIRMS hotspot.

    Does NOT run:
    - OSM context
    - persistence analysis
    - risk recalculation
    - ML classification
    """

    try:

        location = await reverse_geocode(
            lat,
            lng,
        )

        return {
            "lat": lat,
            "lng": lng,
            "city": location.city,
            "district": location.district,
            "state": location.state,
            "country": location.country,
            "displayName": location.display_name,
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Location lookup failed: "
                f"{str(exc)}"
            ),
        ) from exc


# ==========================================================
# FALLBACK OSM CONTEXT
# ==========================================================

def empty_osm_context(
    message: str | None = None,
):
    """
    Fallback response used when OpenStreetMap
    context lookup is temporarily unavailable.

    IMPORTANT:
    No fake distances are created.
    Missing values stay None.
    """

    return {
        "landType": "Unknown",

        # Existing frontend-compatible fields
        "nearestIndustrialKm": None,
        "nearestFactoryKm": None,
        "nearestRefineryKm": None,
        "nearestPowerPlantKm": None,
        "nearestForestKm": None,
        "nearestAgricultureKm": None,

        # Natural context
        "nearestNaturalKm": None,

        # Existing deployment compatibility
        "industrialWithin1_5Km": False,
        "naturalWithin1_5Km": False,

        # General OSM information
        "nearestFeature": None,
        "nearestFeatureName": None,
        "nearestFeatureDistanceKm": None,

        "osmFeaturesFound": 0,

        "lookupStatus": "unavailable",
        "lookupMessage": message,
    }


# ==========================================================
# FALLBACK PERSISTENCE
# ==========================================================

def unavailable_persistence(
    message: str | None = None,
):
    """
    Persistence failure response.

    Missing historical information is not
    replaced with invented values.
    """

    return {
        "available": False,

        "source": "NASA FIRMS",

        "method": (
            "Historical NASA FIRMS "
            "spatial-temporal matching"
        ),

        "features": None,

        "summary": {
            "activityType": "unavailable",

            "repeatActivity": None,

            "status": (
                "Historical analysis unavailable"
            ),

            "distinctActiveDays": None,

            "observationSpanDays": None,

            "firstObserved": None,

            "latestObserved": None,

            "message": (
                message
                or
                "Historical FIRMS data could "
                "not be analyzed."
            ),
        },
    }


# ==========================================================
# FULL HOTSPOT ANALYSIS
# ==========================================================

@router.get("")
@router.get("/")
async def analyze(

    # ------------------------------------------------------
    # HOTSPOT ID
    # ------------------------------------------------------

    hotspot_id: str = Query(
        ...,
        description="Unique NASA FIRMS hotspot ID",
    ),

    # ------------------------------------------------------
    # LOCATION
    # ------------------------------------------------------

    lat: float = Query(
        ...,
        ge=-90,
        le=90,
    ),

    lng: float = Query(
        ...,
        ge=-180,
        le=180,
    ),

    # ------------------------------------------------------
    # FIRMS THERMAL FEATURES
    # ------------------------------------------------------

    brightness: float | None = Query(
        None,
        description=(
            "NASA FIRMS brightness temperature"
        ),
    ),

    frp: float | None = Query(
        None,
        ge=0,
        description=(
            "NASA FIRMS Fire Radiative Power"
        ),
    ),

    confidence: float | None = Query(
        None,
        ge=0,
        le=100,
        description=(
            "Normalized FIRMS confidence value "
            "used by the heuristic risk system"
        ),
    ),

    scan: float | None = Query(
        None,
        ge=0,
        description="NASA FIRMS scan value",
    ),

    track: float | None = Query(
        None,
        ge=0,
        description="NASA FIRMS track value",
    ),

    raw_confidence: str | None = Query(
        None,
        description=(
            "Raw NASA FIRMS confidence code: "
            "l, n or h"
        ),
    ),

    # ------------------------------------------------------
    # EXISTING RISK FEATURES
    # ------------------------------------------------------

    nearby: int = Query(
        0,
        ge=0,
        description=(
            "Number of nearby FIRMS hotspots"
        ),
    ),

    vegetation: float | None = Query(
        None,
        ge=0,
        le=1,
        description=(
            "Optional real vegetation value. "
            "Leave empty until Sentinel "
            "analysis is available."
        ),
    ),

    # ------------------------------------------------------
    # ACQUISITION TIME
    # ------------------------------------------------------

    reference_date: str | None = Query(
        None,
        description=(
            "FIRMS hotspot acquisition timestamp. "
            "Use acquiredAt ISO timestamp."
        ),
    ),
):
    """
    Complete investigation of one NASA FIRMS
    thermal anomaly.

    Combines:

    1. Reverse geocoding
    2. OpenStreetMap UI/context lookup
    3. Historical NASA FIRMS persistence analysis
    4. Heuristic FIRMS risk assessment
    5. Frozen 26-feature ML source classification
    6. Frozen-model causal temporal classification

    IMPORTANT:

    The heuristic risk score and the ML source
    classification are separate outputs.

    The ML classifier uses its own frozen local
    OSM feature dataset and causal historical
    FIRMS features.
    """

    try:

        # ==================================================
        # 1. RUN EXISTING LOOKUPS IN PARALLEL
        # ==================================================

        (
            location_result,
            osm_result,
            persistence_result,
        ) = await asyncio.gather(

            reverse_geocode(
                lat,
                lng,
            ),

            get_osm_context(
                lat,
                lng,
            ),

            get_persistence_analysis(
                lat=lat,
                lng=lng,
                reference_date=reference_date,
            ),

            return_exceptions=True,
        )


        # ==================================================
        # 2. LOCATION
        # ==================================================

        if isinstance(
            location_result,
            BaseException,
        ):

            raise RuntimeError(
                "Reverse geocoding failed: "
                f"{str(location_result)}"
            )


        location = location_result


        # ==================================================
        # 3. OSM UI / CONTEXT LOOKUP
        # ==================================================

        if isinstance(
            osm_result,
            BaseException,
        ):

            osm_context = empty_osm_context(
                str(osm_result)
            )

        else:

            osm_context = osm_result


        land = osm_context.get(
            "landType",
            "Unknown",
        )


        # ==================================================
        # 4. EXISTING HISTORICAL PERSISTENCE ANALYSIS
        # ==================================================

        if isinstance(
            persistence_result,
            BaseException,
        ):

            persistence = unavailable_persistence(
                str(
                    persistence_result
                )
            )

        else:

            persistence = {
                "available": True,
                **persistence_result,
            }


        # ==================================================
        # 5. HEURISTIC RISK
        # ==================================================
        #
        # IMPORTANT:
        #
        # This is NOT the ML classifier.
        #
        # Risk score remains an independent
        # operational severity indicator.
        # ==================================================

        risk = score_fire(
            brightness=brightness,
            frp=frp,
            confidence=confidence,

            land_type=(
                land
                if land != "Unknown"
                else None
            ),

            vegetation=vegetation,

            nearby=nearby,
        )


        # ==================================================
        # 6. RECOMMENDATION
        # ==================================================

        rec = recommendation(
            land,
            risk["riskLevel"],
        )


        # ==================================================
        # 7. FROZEN ML SOURCE CLASSIFICATION
        # ==================================================
        #
        # Production model:
        #
        # FIRMS thermal/time features
        # + causal historical FIRMS features
        # + frozen local OSM context
        #
        # Exactly 26 frozen predictors.
        #
        # The normalized display confidence above is NOT
        # used as the ML confidence code.
        #
        # raw_confidence (l/n/h) is supplied to the model.
        # ==================================================

        live_hotspot = {
            "id": hotspot_id,

            "lat": lat,
            "lng": lng,

            "brightness": brightness,
            "frp": frp,

            "scan": scan,
            "track": track,

            "rawConfidence":
                raw_confidence,

            "acquiredAt":
                reference_date,
        }


        classification = (
            classify_live_hotspot(
                live_hotspot
            )
        )


        # ==================================================
        # 8. RESPONSE
        # ==================================================

        return {

            # ------------------------------------------------
            # HOTSPOT
            # ------------------------------------------------

            "hotspotId":
                hotspot_id,

            "lat":
                lat,

            "lng":
                lng,


            # ------------------------------------------------
            # LOCATION
            # ------------------------------------------------

            "location": {

                "city":
                    location.city,

                "district":
                    location.district,

                "state":
                    location.state,

                "country":
                    location.country,

                "displayName":
                    location.display_name,
            },


            # Existing frontend compatibility

            "city":
                location.city,

            "district":
                location.district,

            "state":
                location.state,

            "country":
                location.country,


            # ------------------------------------------------
            # OSM CONTEXT
            #
            # This is the existing UI/Overpass context.
            #
            # Frozen-model OSM distances are available
            # separately inside classification.osmContext.
            # ------------------------------------------------

            "landType":
                land,

            "osm":
                osm_context,


            # ------------------------------------------------
            # CURRENT FIRMS OBSERVATION
            # ------------------------------------------------

            "firms": {

                "brightness":
                    brightness,

                "frp":
                    frp,

                "confidence":
                    confidence,

                "scan":
                    scan,

                "track":
                    track,

                "rawConfidence":
                    raw_confidence,

                "nearbyHotspots":
                    nearby,

                "referenceDate":
                    reference_date,
            },


            # ------------------------------------------------
            # EXISTING HISTORICAL FIRMS ANALYSIS
            # ------------------------------------------------

            "persistence":
                persistence,


            # ------------------------------------------------
            # HEURISTIC RISK
            # ------------------------------------------------

            **risk,


            "recommendation":
                rec,


            # ------------------------------------------------
            # FROZEN AI CLASSIFICATION
            # ------------------------------------------------

            "classification":
                classification,


            # ------------------------------------------------
            # FRONTEND COMPATIBILITY
            # ------------------------------------------------

            "fireType":
                classification.get(
                    "label",
                    "Other / Uncertain Thermal Anomaly",
                ),

            "modelStatus":
                (
                    "Frozen production classifier active"
                ),
        }


    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc


    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                f"Analysis failed: {str(exc)}"
            ),
        ) from exc