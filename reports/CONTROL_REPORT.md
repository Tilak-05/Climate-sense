# ClimateSense — phase 2 control engine results

## Thermal response calibration

The new response model was fitted only on healthy, valid, stable AC-state
15-minute blocks in the synthetic training data. Test and validation here
are the existing chronological partitions. Observed temperatures, not
counterfactual scenario targets, are used for evaluation.

| Partition | Healthy stable-control windows | Model MAE (°C) | Persistence MAE (°C) |
|---|---:|---:|---:|
| Train | 1,833 | 0.165 | 0.292 |
| Validation | 498 | 0.163 | 0.320 |
| Test | 502 | 0.170 | 0.319 |

This is observed 15-minute response fit; neither long-horizon rollout nor
different hypothetical AC actions are independently validated.

## Hypothetical classroom example

The included request uses **mock** telemetry: 08:30 IST, room temperature
29°C, lagged outdoor temperature 30°C, AC disabled for at least an hour,
no motion detected, lecture in 30 minutes, comfort setpoint 24°C.

| Output | Result |
|---|---|
| Historical-behavior RF prediction in 60 min | 28.194°C |
| Illustrative temperature at lecture if AC stays off | 29.772°C |
| Illustrative temperature at lecture if AC enabled now, setpoint 24°C | 27.056°C |
| Upper comfort boundary | 26°C |
| Recommendation | TURN_ON (review manually) |
| Estimated arrival comfort reachable | No, in this scenario |
| Commands sent | 0 |

This is a demonstration of the planning algorithm, not a measured classroom
experiment. The model estimates that it may be too late to reach the comfort
band at class start; it does not command an extreme AC temperature or
promise to cool the room by a specific amount.

## Historical policy replay

Run `python -m control.replay` to replay the test partition at 30-minute
sampling intervals. The original human-operated AC states/temperature
trajectory remain unchanged, so a replay is **not** a closed-loop experiment
or a measurement of energy savings.

See `control_replay_summary.json` and `control_replay_test.csv` for the
exact counts and decision rows. Since the replay has no explicit human
vacancy confirmation, it never issues TURN_OFF recommendations based on
PIR silence alone. All decisions are advisory.
