# ClimateSense — model evaluation

## Data and methodology

Data: 16,320 three-minute records; November 4–December 7, 2026 (34 days). Classroom observations and fault labels are synthetic, based on the supplied generator; weather is historical archive data according to the supplied data dictionary. No actual ESP32 readings were used for training.

The training pipeline uses past and current measurements, 3/15/30/60-minute lags, rolling features, indoor–setpoint gaps and cyclic local time. To avoid historical interpolation looking ahead of the prediction timestamp, outdoor temperature is lagged 60 minutes. The schedule-aware model adds current lecture status, minutes until next scheduled lecture, and holiday status. It does not use future observed attendance, true occupancy, fault labels/types, estimated energy, or target as features. Missing current critical telemetry or insufficient recent history excludes a prediction; historical gaps are kept and the pipeline imputes remaining missing features from training medians. Missing labels are never imputed.

## Eligibility after preprocessing

| Split | Raw rows | Forecast eligible | Fault eligible | Eligible fault positives |
|---|---:|---:|---:|---:|
| train | 10,560 | 10,220 | 10,366 | 422 |
| validation | 2,880 | 2,794 | 2,847 | 40 |
| test | 2,880 | 2,767 | 2,826 | 45 |

## 60-minute forecasting — validation selection

| Model | Existing sensor fields + lagged weather MAE (°C) | Schedule-aware MAE (°C) |
|---|---:|---:|
| Persistence | 1.014 | 1.014 |
| Ridge | 0.695 | 0.683 |
| Random Forest | 0.613 | 0.592 |
| Hist Gradient Boosting | 0.683 | 0.601 |

Random Forest has the lowest validation MAE in both feature modes. No model was trained using validation or test rows. The split eligibility was aligned with the runtime history requirement after an initial test run, so these results should be treated as development results, not an untouched final external evaluation.

## Forecast results — chronological test split

| Model | MAE (°C) | RMSE (°C) | R² | Within ±1°C |
|---|---:|---:|---:|---:|
| Persistence (current temperature) | 1.017 | 1.468 | 0.816 | 69.7% |
| Random Forest — existing sensor fields | 0.568 | 0.926 | 0.927 | 83.6% |
| Random Forest — schedule-aware | 0.556 | 0.906 | 0.930 | 82.8% |

The schedule-aware model reduces MAE by 45.4% relative to the persistence baseline on these simulated records. R² describes explained variance; it is not classification accuracy. The two Random Forests are deployable as advisory prototypes only.

## Binary fault classifier — experimental, not accepted

| Metric | Validation | Test |
|---|---:|---:|
| Accuracy | 0.973 | 0.960 |
| Precision | 0.000 | 0.000 |
| Recall | 0.000 | 0.000 |
| F1 | 0.000 | 0.000 |
| Average precision | 0.082 | 0.029 |
| ROC AUC | 0.925 | 0.719 |
| True negatives | 2771 | 2713 |
| False positives | 36 | 68 |
| False negatives | 40 | 45 |
| True positives | 0 | 0 |

Test all-normal baseline accuracy = 98.4%. At the fixed 0.5 threshold the classifier detected **zero of the 45 held-out fault rows**. The high nominal accuracy is misleading due to severe class imbalance. There were only eight simulated fault episodes in total; validation contains one open-door/window episode and test one stuck-sensor episode. The held-out episode diversity is insufficient to tune a reliable operating threshold. Do not deploy this model as a fault alert or use its score to command the AC.

## Reproducibility and limitations

- All fitted preprocessing and model training use the original chronological train partition only. Forecast model choice uses validation MAE. The fault threshold was fixed, not optimized on test results.
- Forecast outputs concern the next 60 minutes under historical human-operated AC behavior. They do not estimate the causal effect of candidate AC commands. Lagged recorded archive weather is not a true issued weather forecast.
- Local explanations use 24 sampled permutations and training background rows to approximate interventional Shapley contributions. Correlated features can create unrealistic feature combinations; attribution is not causal explanation.
- Data does not establish energy savings or accuracy on actual ESP32 rooms. Real measured data, new independent test days and multiple fault episodes are required.
- ML integration is advisory-only. No network-connected hardware or broker was tested.
