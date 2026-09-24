from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from services.database_service import (
    MODEL_VERSION,
    get_database_status,
    get_historical_analytics,
    get_hotspots_in_bbox,
    get_repeated_thermal_locations,
    get_source_classification,
)


router = APIRouter(
    prefix="/storage",
    tags=["GIS Storage"],
)


# =========================================================
# STORAGE STATUS
# =========================================================

@router.get("/status")
async def storage_status():

    try:

        return get_database_status()

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Unable to read GIS storage: "
                f"{str(exc)}"
            ),
        ) from exc


# =========================================================
# HISTORICAL GIS ANALYTICS
# =========================================================

@router.get("/analytics")
async def historical_analytics():

    try:

        return get_historical_analytics()

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Unable to build historical analytics: "
                f"{str(exc)}"
            ),
        ) from exc


# =========================================================
# REPEATED THERMAL LOCATIONS
# =========================================================

@router.get("/repeated-locations")
async def repeated_thermal_locations(

    days: int = Query(
        30,
        ge=1,
        le=90,
    ),

    radius_km: float = Query(
        1.0,
        ge=0.1,
        le=5.0,
    ),

    min_active_days: int = Query(
        2,
        ge=2,
        le=30,
    ),

    limit: int = Query(
        100,
        ge=1,
        le=500,
    ),
):

    try:

        # -------------------------------------------------
        # 1. Build repeated-location groups from stored
        #    NASA FIRMS observations.
        # -------------------------------------------------

        result = get_repeated_thermal_locations(
            days=days,
            radius_km=radius_km,
            min_active_days=min_active_days,
            limit=limit,
        )

        # -------------------------------------------------
        # 2. Preserve existing response structure.
        # -------------------------------------------------

        if isinstance(
            result,
            list,
        ):

            locations = result

        elif isinstance(
            result,
            dict,
        ):

            possible_locations = (
                result.get(
                    "locations"
                )
                or
                result.get(
                    "items"
                )
                or
                result.get(
                    "results"
                )
            )

            if isinstance(
                possible_locations,
                list,
            ):

                locations = (
                    possible_locations
                )

            else:

                return result

        else:

            return result

        # -------------------------------------------------
        # 3. Attach STORED classification belonging to
        #    the latest FIRMS observation in each repeated
        #    thermal location.
        #
        #    IMPORTANT:
        #    CatBoost is NOT executed here.
        # -------------------------------------------------

        for location in locations:

            if not isinstance(
                location,
                dict,
            ):

                continue

            latest_hotspot_id = (
                location.get(
                    "latestObservationId"
                )
            )

            # ---------------------------------------------
            # Default state.
            # ---------------------------------------------

            location[
                "classification"
            ] = {

                "sourceClass":
                    None,

                "label":
                    None,

                "confidence":
                    None,

                "confidencePercent":
                    None,

                "probabilities":
                    None,

                "temporalStatus":
                    None,

                "thermalChangeStatus":
                    None,

                "featureCompleteness":
                    None,

                "classificationStatus":
                    "unavailable",

                "modelVersion":
                    MODEL_VERSION,

                "classifiedAt":
                    None,

                "modelStatus":
                    "No stored classification",
            }

            if not latest_hotspot_id:

                location[
                    "classification"
                ][
                    "modelStatus"
                ] = (
                    "Latest observation unavailable"
                )

                continue

            # ---------------------------------------------
            # Read persisted ML result.
            #
            # NO MODEL INFERENCE.
            # ---------------------------------------------

            stored = (
                get_source_classification(
                    hotspot_id=
                        latest_hotspot_id,

                    model_version=
                        MODEL_VERSION,
                )
            )

            if not stored:

                continue

            # ---------------------------------------------
            # Classification exists but failed.
            # ---------------------------------------------

            if (
                stored.get(
                    "classificationStatus"
                )
                != "success"
            ):

                location[
                    "classification"
                ] = {

                    **stored,

                    "modelStatus":
                        (
                            "Stored classification "
                            "not successful"
                        ),
                }

                continue

            # ---------------------------------------------
            # Successful persisted classification.
            # ---------------------------------------------

            location[
                "classification"
            ] = {

                **stored,

                "modelStatus":
                    "Stored classification",
            }

        # -------------------------------------------------
        # 4. Return original repeated-location response.
        # -------------------------------------------------

        return result

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Repeated thermal location analysis "
                "failed: "
                f"{str(exc)}"
            ),
        ) from exc


# =========================================================
# STORED HOTSPOTS BY BOUNDING BOX
# =========================================================

@router.get("/hotspots")
async def stored_hotspots(

    min_lat: float = Query(
        ...,
        ge=-90,
        le=90,
    ),

    max_lat: float = Query(
        ...,
        ge=-90,
        le=90,
    ),

    min_lng: float = Query(
        ...,
        ge=-180,
        le=180,
    ),

    max_lng: float = Query(
        ...,
        ge=-180,
        le=180,
    ),

    limit: int = Query(
        1000,
        ge=1,
        le=5000,
    ),
):

    try:

        # -------------------------------------------------
        # get_hotspots_in_bbox() now performs a LEFT JOIN
        # with source_classifications.
        #
        # Therefore every GIS hotspot can contain its
        # persisted FireWatch ML classification.
        #
        # No CatBoost inference occurs here.
        # -------------------------------------------------

        return get_hotspots_in_bbox(
            min_lat=min_lat,
            max_lat=max_lat,
            min_lng=min_lng,
            max_lng=max_lng,
            limit=limit,
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Stored hotspot query failed: "
                f"{str(exc)}"
            ),
        ) from exc