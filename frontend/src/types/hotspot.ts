/* ========================================================
   RISK
======================================================== */

export type RiskLevel =
    | "Low"
    | "Moderate"
    | "High"
    | "Extreme";


/* ========================================================
   STORED GIS CLASSIFICATION
======================================================== */

export type StoredMLSourceClass =
    | "industrial_fire_candidate"
    | "natural_vegetation_fire"
    | "other_uncertain";


export type StoredTemporalStatus =
    | "EPISODIC"
    | "RECURRENT"
    | "PERSISTENT";


export type ThermalChangeStatus =
    | "INSUFFICIENT_HISTORY"
    | "NORMAL"
    | "ELEVATED"
    | "ABNORMAL";


export interface StoredGISProbabilities {

    industrialFireCandidate:
    number | null;

    naturalVegetationFire:
    number | null;

    otherUncertain:
    number | null;
}


export interface StoredGISClassification {

    sourceClass:
    StoredMLSourceClass | null;

    label:
    string | null;

    confidence:
    number | null;

    confidencePercent:
    number | null;

    probabilities:
    StoredGISProbabilities | null;

    temporalStatus:
    StoredTemporalStatus | null;

    thermalChangeStatus:
    ThermalChangeStatus | null;

    featureCompleteness:
    number | null;

    classificationStatus:
    | "success"
    | "failed"
    | "pending"
    | "unavailable";

    modelVersion:
    string | null;

    classifiedAt:
    string | null;

    error?:
    string | null;
}


/* ========================================================
   RISK
======================================================== */

export type RiskLevel =
    | "Low"
    | "Moderate"
    | "High"
    | "Extreme";


/* ========================================================
   HOTSPOT
======================================================== */

export interface Hotspot {

    id: string;

    name: string;

    state: string;

    lat: number;
    lng: number;

    satellite?: string;

    brightness: number;

    brightTi5?: number;

    frp: number;

    confidence: number;

    scan: number;

    track: number;

    rawConfidence:
    string | number;

    instrument?: string;

    dayNight: string;

    version?: string;

    sourceProduct?: string;

    acquiredAt: string;

    riskScore: number;

    riskLevel: RiskLevel;

    fireType: string;

    landType: string;

    vegetation?:
    number | null;

    nearbyHotspots: number;

    recommendation: string;

    riskExplanation:
    string[];

    riskContributors:
    Record<string, number>;

    /*
     * Persisted FireWatch classification.
     *
     * null/undefined is valid for observations
     * predating automatic classification.
     */
    classification?:
    StoredGISClassification | null;
}
/* ========================================================
   LOCATION
======================================================== */

export interface LocationInfo {
    city: string | null;

    district: string | null;

    state: string | null;

    country: string | null;

    displayName: string | null;
}


/* ========================================================
   OSM CONTEXT
======================================================== */

export interface OSMContext {
    landType: string;

    nearestIndustrialKm: number | null;

    nearestFactoryKm: number | null;

    nearestRefineryKm: number | null;

    nearestPowerPlantKm: number | null;

    nearestForestKm: number | null;

    nearestAgricultureKm: number | null;

    nearestNaturalKm?: number | null;

    industrialWithin1_5Km?: boolean;

    naturalWithin1_5Km?: boolean;

    nearestFeature: string | null;

    nearestFeatureName: string | null;

    nearestFeatureDistanceKm: number | null;

    osmFeaturesFound: number;

    lookupStatus?: string;

    lookupMessage?: string | null;
}


/* ========================================================
   FIRMS ANALYSIS
======================================================== */

export interface FIRMSAnalysisInput {
    brightness: number | null;

    frp: number | null;

    confidence: number | null;

    scan: number | null;

    track: number | null;

    rawConfidence: string | null;

    nearbyHotspots: number;

    referenceDate?: string | null;
}


/* ========================================================
   PERSISTENCE FEATURES
======================================================== */

export interface PersistenceFeatures {
    detections3d: number;

    detections7d: number;

    detections10d: number;

    detections30d: number;

    distinctActiveDays3d: number;

    distinctActiveDays7d: number;

    distinctActiveDays10d: number;

    distinctActiveDays30d: number;

    observationSpanDays: number;

    activeDayFraction30d: number;

    meanDetectionDistanceM: number | null;

    maxDetectionDistanceM: number | null;

    meanGapDays: number | null;

    maxGapDays: number | null;

    minGapDays: number | null;
}


/* ========================================================
   PERSISTENCE SUMMARY
======================================================== */

export type PersistenceActivityType =
    | "none"
    | "single"
    | "repeated"
    | "unavailable";


export interface PersistenceSummary {
    activityType: PersistenceActivityType;

    repeatActivity: boolean | null;

    status: string;

    distinctActiveDays: number | null;

    observationSpanDays: number | null;

    firstObserved: string | null;

    latestObserved: string | null;

    message: string;
}


/* ========================================================
   PERSISTENCE ANALYSIS
======================================================== */

export interface PersistenceAnalysis {
    available: boolean;

    lat?: number;

    lng?: number;

    referenceDate?: string;

    requestedHistoryDays?: number;

    requestedFrom?: string;

    requestedTo?: string;

    matchRadiusKm?: number;

    source: string;

    firmsProduct?: string;

    method: string;

    historicalRecordsDownloaded?: number;

    historicalRecordsStored?: number;

    matchingDetections?: number;

    currentObservationExcluded?: boolean;

    features:
    PersistenceFeatures | null;

    summary:
    PersistenceSummary;
}


/* ========================================================
   SATELLITE SELECTED SCENE
======================================================== */

export interface SatelliteSelectedScene {
    id: string;

    acquisitionDatetime: string;

    platform: string | null;

    cloudCover: number | null;

    temporalDifferenceDays: number;
}


/* ========================================================
   SATELLITE LOCAL ANALYSIS
======================================================== */

export interface SatelliteLocalAnalysis {
    meanNdvi: number | null;

    minimumNdvi: number | null;

    maximumNdvi: number | null;

    vegetationContext: string;

    validPixels: number;

    excludedPixels: number;

    sampleCount: number;

    usablePixelPercentage: number;

    analysisBbox: number[];
}


/* ========================================================
   SATELLITE EVIDENCE
======================================================== */

export interface SatelliteEvidence {
    available: boolean;

    source: string;

    product: string;

    firmsReferenceDate?: string;

    selectedScene?: SatelliteSelectedScene;

    localAnalysis?: SatelliteLocalAnalysis;

    candidateScenes?: number;

    method?: string;

    note?: string;

    message?: string;
}


/* ========================================================
   ML SOURCE CLASSES
======================================================== */

export type MLSourceClass =
    | "industrial_fire_candidate"
    | "natural_vegetation_fire"
    | "other_uncertain";


export type TemporalStatus =
    | "EPISODIC"
    | "RECURRENT"
    | "PERSISTENT";


/* ========================================================
   ML PROBABILITIES
======================================================== */

export interface MLProbabilities {
    industrialFireCandidate: number;

    naturalVegetationFire: number;

    otherUncertain: number;
}


/* ========================================================
   ML TEMPORAL FEATURES
======================================================== */

export interface MLTemporalFeatures {
    detections3d: number;

    detections7d: number;

    detections10d: number;

    detections30d: number;

    distinctActiveDays30d: number;

    frpRatioToHistory: number | null;

    activeDaysFraction30d: number;
}


/* ========================================================
   ML OSM CONTEXT
======================================================== */

export interface MLOSMContext {
    distanceToStrongIndustrialKm: number;

    distanceToSupportingIndustrialKm: number;

    distanceToInfrastructureKm: number;

    distanceToVegetationKm: number;

    industrialVsVegetationDistanceKm: number;
}


/* ========================================================
   ML FEATURE QUALITY
======================================================== */

export interface MLFeatureQuality {
    trainingMedianFilled: string[];

    trainingMedianFillCount: number;
}


/* ========================================================
   FROZEN ML CLASSIFICATION
======================================================== */

export interface ClassificationResult {
    modelVersion: string;

    architecture: string;

    sourceClass: MLSourceClass;

    label: string;

    confidence: number;

    confidencePercent: number;

    probabilities: MLProbabilities;

    rawProbabilities: MLProbabilities;

    temporalStatus: TemporalStatus;

    temporal: MLTemporalFeatures;

    osmContext: MLOSMContext;

    evidence: string[];

    featureQuality: MLFeatureQuality;

    interpretation: string;

    industrialCandidateNotice: string | null;
}


/* ========================================================
   ANALYSIS
======================================================== */

export interface Analysis {
    hotspotId: string;

    lat: number;

    lng: number;

    location: LocationInfo;

    city: string | null;

    district: string | null;

    state: string | null;

    country: string | null;

    landType: string;

    osm: OSMContext;

    firms: FIRMSAnalysisInput;

    persistence: PersistenceAnalysis;

    riskScore: number;

    riskLevel: RiskLevel;

    riskMethod: string;

    riskExplanation: string[];

    riskContributors:
    Record<string, number>;

    recommendation: string;

    classification: ClassificationResult;

    fireType: string;

    modelStatus: string;
}


/* ========================================================
   RESPONSE FACILITY
======================================================== */

export interface ResponseFacility {
    name: string;

    type:
    | "Fire Station"
    | "Police Station"
    | "Hospital";

    distanceKm: number;

    lat: number;

    lng: number;

    osmId: number;

    osmType: string;

    phone: string | null;

    emergencyPhone: string | null;

    website: string | null;

    source: string;
}


/* ========================================================
   RESPONSE NAVIGATION
======================================================== */

export interface ResponseNavigation {
    destinationLat: number;

    destinationLng: number;

    originLat?: number;

    originLng?: number;

    googleMapsUrl: string;
}


/* ========================================================
   INCIDENT RESPONSE
======================================================== */

export interface IncidentResponse {
    lat: number;

    lng: number;

    nearestFireStation:
    ResponseFacility | null;

    nearestPoliceStation:
    ResponseFacility | null;

    nearestHospital:
    ResponseFacility | null;

    suggestedResponsePoint:
    ResponseFacility | null;

    navigation:
    ResponseNavigation;

    source: string;

    searchRadiusKm: number;

    facilitiesFound: number;

    lookupStatus?: string;

    lookupMessage?: string | null;
}


/* ========================================================
   ALERTS
======================================================== */

export type AlertStatus =
    "Active";


export type AlertPriority =
    | "Critical"
    | "High";


export interface FireAlert {
    id: string;

    hotspotId: string;

    title: string;

    location: string;

    lat: number;

    lng: number;

    riskScore: number;

    riskLevel: RiskLevel;

    priority: AlertPriority;

    status: AlertStatus;

    createdAt?: string;

    brightness?: number;

    frp?: number;

    confidence?: number;
}