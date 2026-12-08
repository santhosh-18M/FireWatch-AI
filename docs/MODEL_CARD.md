# FireWatch Source Classifier Model Card

## Production model

- Version: `source_classifier_v1_final`
- Family: CatBoost multiclass classifier
- Inputs: 26 FIRMS, causal temporal-history and OpenStreetMap proximity features
- Outputs: industrial-fire candidate, natural/vegetation-fire candidate, or other/uncertain
- Probability stage: multinomial logistic calibration applied to log CatBoost probabilities

The model artifact, probability calibrator, training medians, feature specification and local OSM context files in the application have SHA-256 parity with the frozen ML project artifacts.

## Independent 2025 temporal holdout

The locked model was evaluated once on 20,000 observations from 2025 after development was frozen.

| Metric | Calibrated result |
| --- | ---: |
| Accuracy | 90.47% |
| Balanced accuracy | 77.66% |
| Macro F1 | 76.02% |
| Log loss | 0.3024 |
| Top-label calibration error (10 bins) | 1.34% |
| Industrial precision | 68.04% |
| Industrial recall | 63.77% |
| Industrial F1 | 65.84% |
| Natural/vegetation F1 | 94.99% |
| Other/uncertain F1 | 67.24% |

These metrics measure agreement with contextual weak labels, not independently confirmed real-world fire causes. The holdout was deliberately sampled for diversity and does not estimate natural class prevalence.

## Feature groups

- 14 FIRMS thermal/time features: brightness, I5/T31 brightness, FRP, scan, track, confidence code, hour, month, thermal difference, log FRP and cyclical time encodings.
- 7 causal history features: prior detections over 3/7/10/30 days, distinct active days, FRP-to-history ratio and active-day fraction.
- 5 OSM features: proximity to strong industrial, supporting industrial, infrastructure and vegetation context, plus their relative distance.

Only observations strictly earlier than the selected FIRMS acquisition time are used for temporal features. The live replay validator checks this causal rule and reports any future leakage.

## Deliberate exclusions

Latitude/longitude, Sentinel spectral evidence, WorldCover evidence and WRI/GEM label-generating distances are excluded from the classifier to reduce location memorisation and target leakage. Sentinel-2 is used as separate supporting evidence in the investigation workflow.

## Operational interpretation

- A source class is an investigation candidate, not confirmation of a physical cause.
- Temporal status (`EPISODIC`, `RECURRENT`, `PERSISTENT`) is reported separately from source class.
- Thermal-change status is a separate local-history heuristic.
- Missing live predictors are filled only with frozen training medians and are disclosed as feature completeness.
- OSM or Sentinel evidence may be unavailable; the application must display that state instead of creating substitute values.

## Evidence files

The `reports/model/` directory contains the frozen-model summary, final 2025 evaluation, calibrated confusion matrix and development model comparison used to support the statements above.
