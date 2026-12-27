# ClimateSense — data dictionary and assumptions

**Purpose:** simulate the present-day, human-operated classroom AC for forecasting
and fault-detection experiments. Only weather is historical; all classroom
readings, controls, occupancy, incidents and energy are simulated. This is not
a measured ESP32 dataset and cannot establish real-world energy savings or model accuracy.

## Data provenance and time axis

- Room: illustrative 60-seat classroom in MIDC Baramati, Maharashtra, India.
- Weather: Open-Meteo Historical Weather API, https://archive-api.open-meteo.com/v1/archive,
  requested at 18.15° N, 74.58° E; gridded/reanalysis estimates, not on-site
  weather station measurements. Requested timezone Asia/Kolkata (+05:30).
- Hourly temperature_2m, relative_humidity_2m and shortwave_radiation are cached
  in `weather_hourly_18.15_74.58_2026-11-04_2026-12-08.csv`. December 8 is requested only for interpolation across December 7's
  final hour; no December 8 records appear in the dataset.
- Linear time interpolation to three minutes is an assumption; it is not
  actual 3-minute weather. Radiation is an hourly radiation value interpolated
  as provided, without a building-specific irradiance correction.
- Historical interpolation uses the next hourly observation. Do not interpret
  interpolated archive weather as an operationally available real-time forecast.
  For deployed models use weather forecasts issued at or before prediction time.
- Fixed seed 20261104. All stochastic components use NumPy's generator.
- November 4 through December 7, 2026 inclusive; exactly 34 days × 480 = 16,320 rows.
  Timestamp represents the start of a 3-minute interval. Missing data are blank,
  including missing targets; no timestamps are dropped or filled.

## Columns (in CSV order)

| Column | Type / unit | Meaning |
|---|---|---|
| timestamp | ISO datetime with +05:30 | Unique ordered local sample time |
| date | YYYY-MM-DD | Local calendar date |
| time | HH:MM:SS | Local wall-clock time |
| day_of_week | text | English weekday |
| is_holiday | binary | Sunday or configured holiday, 1 = closed |
| device_id | text | room_01 |
| lecture_scheduled | binary | Planned lecture active, even if cancelled |
| minutes_to_next_lecture | nullable int, min | Minutes until next planned lecture start (including exact start = 0); crosses date boundaries; blank after last planned start |
| attendance_count | int, people | Single observed classroom roll-count 15 minutes into each held lecture; zero at other rows and cancelled lectures |
| true_occupancy_count | int, people | Simulator's actual occupancy, 0–60; ground truth only |
| motion | nullable binary | PIR output, held after movement; 0 does not prove empty |
| outdoor_temperature | float, °C | Interpolated historical 2 m air temperature |
| outdoor_humidity | float, %RH | Interpolated historical 2 m relative humidity |
| solar_radiation | float, W/m² | Interpolated historical shortwave radiation |
| indoor_temperature | nullable float, °C | Simulated DHT22 reading, 0.1 resolution |
| indoor_humidity | nullable float, %RH | Simulated DHT22 reading, 0.1 resolution |
| ac_power | nullable binary | IR-inferred AC command state, 1 = enabled (not metered compressor duty) |
| ac_temperature | nullable int, °C | Last absolute Daikin setpoint; holds on OFF, allowed device range 17–32, sampled 18–27 |
| ac_runtime_min | nullable int, min | Current uninterrupted enabled duration as of timestamp; zero just switched ON or when OFF |
| estimated_energy_kwh | nullable float, kWh | Estimated electrical energy for interval [timestamp, timestamp+3 min); not measured |
| manual_override | nullable binary | Human IR power or setpoint change at this timestamp |
| fault_label | binary | Ground truth: 1 during injected fault |
| fault_type | text | none, weak_cooling, clogged_filter, door_window_open or stuck_sensor; ground truth |
| target_indoor_temp_60min | nullable float, °C | Observed indoor_temperature exactly 20 rows (60 minutes) later; blank if future reading unavailable |

## Simulation assumptions

- Timetable and holiday dates are illustrative and editable (not an official
  college schedule). Cancellations remain on the planned calendar. Sundays and
  configured holidays have no classes. Unscheduled use only occurs on working
  days in free periods; no occupancy overnight. Attendance is not a continuous
  occupancy sensor. A lower attendance factor applies to Saturday and days
  before explicitly listed holidays; a normal Sunday alone does not trigger it.
- Late arrival and early departure are simulated per student, without carry-over
  between classes. PIR has probabilistic detection, stationary misses, rare
  false triggers and 6-minute hold; PIR is not a people counter.
- One well-mixed zone, no explicit wall nodes, air volume, measured U-values,
  infiltration rates, detailed AC compressor curve or local indoor calibration.
  Effective temperature coefficients are engineering scenario assumptions.
  At each row, the previous step's dynamics have already produced the indoor
  latent state. Current human controls are evaluated using that state.
  Then Euler integration computes the next state:
  T_next = T + dt × [(Tout − T) × exchange/tau +
  occupancy × person_gain + irradiance × solar_gain − cooling].
  Cooling = maximum_rate × clamp((T − setpoint)/ramp, 0, 1) × outdoor_derating
  × fault_factor when AC enabled; otherwise 0. No artificial snapping to
  setpoint or clipping of latent temperature.
- RH is a simplified percentage-point balance: relax toward outdoor RH,
  add occupant moisture, subtract AC dehumidification proportional to load,
  and clip latent RH to configured bounds. Not a psychrometric model.
- Occupants turn AC on only after a human delay and a varying hot threshold,
  with occasional random pre-cooling before the first held class; this is not
  the proposed predictive controller. People sometimes leave AC running after
  occupancy ends. Manual setpoint adjustments are stochastic. Minimum on/off
  time is applied to the commanded state, not an independently modeled compressor.
  Initial AC off/setpoint 24; initial indoor temperature outdoor + 1°C.
- IR events are abstracted as command/state observations, not raw DAIKIN200
  frames. IR is assumed decoded successfully outside Wi-Fi outages. No separate
  electrical measurement or inverter duty sensor exists.
- Sensor noise and slow bounded drift approximate DHT22 accuracy; combined
  pre-quantization temperature error ≤0.45°C and RH error ≤1.8 percentage
  points in normal operation (quantization adds up to 0.05).
  About 1% independent missing DHT samples (both channels together). Five
  short synthetic Wi-Fi outages additionally obscure DHT, PIR and IR-derived
  telemetry, including runtime/energy estimates and human commands. The model
  continues evolving during outages. Scheduled data, true labels and archive
  weather remain available. No imputation is performed.
- Eight non-overlapping fault episodes: low-gas weak cooling reduces capacity;
  clogged filter reduces cooling and moisture removal; open door/window
  increases outdoor air exchange; stuck DHT freezes both observed channels
  without altering true temperature. Fault periods are supplied in CONFIG
  and may include intervals when the AC is off; effect is conditional on AC
  operation for cooling faults. Fault labels are simulation truth.
- Energy = rated input kW × [fan fraction + load fraction × cooling load]
  × interval hours when enabled, and zero when off. The estimated load is
  computed from the latent room state, a simulation convenience: exclude
  estimated_energy_kwh from forecasting inputs unless a real causal estimate
  is implemented from available telemetry. Summing observed estimates omits
  outage intervals; simulator summary also reports full latent estimated total.
- Physical plausibility checks are not empirical validation. The cooling
  assertion compares exact one-step same-state counterfactuals and requires
  actual healthy one-hour observations showing at least 1°C reduction.
  Parameters need calibration against measured classroom telemetry before use.

## Leakage-safe forecasting and splits

Never use true_occupancy_count, fault_label, or fault_type as model inputs.
They are ground truth, reserved for simulation diagnostics and supervised
labels where appropriate. Never include target_indoor_temp_60min as a feature.
Keep only causal, point-in-time available observations. Raw timestamp and
device ID can be used for indexing; derive hour/weekday features. Use schedule,
past roll-counts and PIR rather than future attendance. In deployment, do not
use realized future weather or interpolated archive weather as a known forecast.
Consider excluding interval energy for the reason above. Do not fill missing
targets. Fit scalers, encoders and imputation only on training data. Use strictly
past-only lags/rolling features; never backfill with future observations.

| Split | Date range (inclusive) | Rows before dropping unavailable labels |
|---|---|---:|
| Train | 2026-11-04 – 2026-11-25 | 10,560 |
| Validation | 2026-11-26 – 2026-12-01 | 2,880 |
| Test | 2026-12-02 – 2026-12-07 | 2,880 |

The master CSV preserves the true exact forward shift. The script writes
separate CSVs into splits/ with each split's last 20 targets masked so a
training or validation target never crosses its date boundary. Drop rows with
missing target only when fitting/evaluating a supervised model. For fault
classification, ensure fault episodes do not span split boundaries. The
34-day span and synthetic labels constrain generalizability.

```python
import pandas as pd
train = pd.read_csv("splits/train.csv").dropna(subset=["target_indoor_temp_60min"])
excluded = ["true_occupancy_count", "fault_label", "fault_type",
            "target_indoor_temp_60min", "estimated_energy_kwh"]
X_train = train.drop(columns=excluded)
y_train = train["target_indoor_temp_60min"]
# Build causal features and fit preprocessing only on X_train.
```

## Reproduction

Python 3.10+ with pandas, numpy, requests, matplotlib (and tzdata if timezone
data is missing, e.g. on some Windows installations).

```bash
python -m pip install pandas numpy requests matplotlib tzdata
python climatesense_generate_nov_dec_2026.py --output-dir .
# Force a new weather download (no silent fallback):
python climatesense_generate_nov_dec_2026.py --output-dir . --refresh-weather
```

The script writes the dataset, validated hourly archive cache, this dictionary,
three-day PNG, split CSVs and summary statistics (stdout). It aborts before
writing a fresh dataset if weather is unavailable/invalid or validation fails.

## Exact simulation configuration

```json
{
  "seed": 20261104,
  "start": "2026-11-04",
  "end": "2026-12-07",
  "timezone": "Asia/Kolkata",
  "step_min": 3,
  "capacity": 60,
  "latitude": 18.15,
  "longitude": 74.58,
  "device_id": "room_01",
  "url": "https://archive-api.open-meteo.com/v1/archive",
  "http_timeout_s": 45,
  "holidays": [
    "2026-11-09",
    "2026-11-10",
    "2026-11-11",
    "2026-11-24"
  ],
  "timetable": {
    "0": [
      [
        "09:00",
        "10:00"
      ],
      [
        "10:00",
        "11:00"
      ],
      [
        "11:15",
        "12:15"
      ],
      [
        "13:15",
        "14:15"
      ],
      [
        "14:15",
        "15:15"
      ],
      [
        "15:30",
        "16:30"
      ]
    ],
    "1": [
      [
        "09:00",
        "10:30"
      ],
      [
        "10:45",
        "12:15"
      ],
      [
        "13:15",
        "14:45"
      ],
      [
        "15:00",
        "16:30"
      ]
    ],
    "2": [
      [
        "09:00",
        "10:00"
      ],
      [
        "10:00",
        "11:00"
      ],
      [
        "11:15",
        "12:15"
      ],
      [
        "13:15",
        "14:15"
      ],
      [
        "14:30",
        "16:00"
      ]
    ],
    "3": [
      [
        "09:00",
        "10:30"
      ],
      [
        "10:45",
        "12:15"
      ],
      [
        "13:15",
        "14:45"
      ],
      [
        "15:00",
        "17:00"
      ]
    ],
    "4": [
      [
        "09:00",
        "10:00"
      ],
      [
        "10:00",
        "11:00"
      ],
      [
        "11:15",
        "12:15"
      ],
      [
        "13:15",
        "14:45"
      ],
      [
        "15:00",
        "16:30"
      ]
    ],
    "5": [
      [
        "09:00",
        "10:00"
      ],
      [
        "10:15",
        "11:15"
      ],
      [
        "11:30",
        "12:30"
      ],
      [
        "13:30",
        "14:30"
      ]
    ],
    "6": []
  },
  "attendance_fraction": [
    0.55,
    0.9
  ],
  "saturday_factor": [
    0.65,
    0.85
  ],
  "before_holiday_factor": [
    0.72,
    0.88
  ],
  "cancel_probability": 0.065,
  "late_fraction": 0.22,
  "early_exit_fraction": 0.12,
  "late_arrival_min": 15,
  "early_exit_min": 12,
  "attendance_record_min": 15,
  "unscheduled_daily_probability": 0.32,
  "unscheduled_people": [
    3,
    16
  ],
  "unscheduled_duration_min": [
    15,
    45
  ],
  "unscheduled_hours": [
    8,
    18
  ],
  "pir_active_probability": 0.85,
  "pir_still_probability": 0.3,
  "pir_empty_probability": 0.004,
  "pir_hold_min": 6,
  "pir_active_ramp_min": 12,
  "thermal_tau_min": 180.0,
  "occupant_gain_c_per_person_min": 0.00085,
  "solar_gain_c_per_wm2_min": 3.2e-05,
  "cooling_max_c_per_min": 0.165,
  "cooling_ramp_c": 5.0,
  "cooling_reference_outdoor_c": 30.0,
  "cooling_derate_per_c": 0.018,
  "cooling_derate_floor": 0.5,
  "initial_indoor_offset_c": 1.0,
  "humidity_tau_min": 230.0,
  "occupant_rh_gain_per_person_min": 0.0018,
  "ac_rh_removal_per_min": 0.2,
  "initial_rh_offset": 0.0,
  "latent_rh_limits": [
    18.0,
    95.0
  ],
  "hot_threshold_c": [
    27.0,
    30.5
  ],
  "human_delay_min": [
    6,
    24
  ],
  "normal_off_delay_min": [
    0,
    18
  ],
  "forget_off_probability": 0.23,
  "forgotten_off_delay_min": [
    30,
    105
  ],
  "precool_probability": 0.3,
  "precool_min": [
    15,
    45
  ],
  "setpoint_range_c": [
    18,
    27
  ],
  "initial_setpoint_c": 24,
  "min_on_min": 6,
  "min_off_min": 6,
  "cleanup_hour": 20,
  "manual_setpoint_change_probability_per_step": 0.006,
  "rated_power_kw": 1.65,
  "fan_power_fraction": 0.07,
  "load_power_fraction": 0.93,
  "temp_noise_sd": 0.12,
  "rh_noise_sd": 0.55,
  "temp_drift_step_sd": 0.007,
  "rh_drift_step_sd": 0.025,
  "temp_drift_limit": 0.2,
  "rh_drift_limit": 0.65,
  "temp_error_limit": 0.45,
  "rh_error_limit": 1.8,
  "dht_missing_probability": 0.01,
  "wifi_outage_count": 5,
  "wifi_outage_min": [
    9,
    24
  ],
  "faults": [
    [
      "2026-11-05 10:00",
      "2026-11-05 14:15",
      "weak_cooling"
    ],
    [
      "2026-11-07 10:15",
      "2026-11-07 11:15",
      "door_window_open"
    ],
    [
      "2026-11-12 11:00",
      "2026-11-12 15:00",
      "clogged_filter"
    ],
    [
      "2026-11-13 13:15",
      "2026-11-13 14:45",
      "stuck_sensor"
    ],
    [
      "2026-11-16 09:15",
      "2026-11-16 16:30",
      "weak_cooling"
    ],
    [
      "2026-11-21 09:00",
      "2026-11-21 12:30",
      "clogged_filter"
    ],
    [
      "2026-11-27 13:15",
      "2026-11-27 15:15",
      "door_window_open"
    ],
    [
      "2026-12-04 10:00",
      "2026-12-04 12:15",
      "stuck_sensor"
    ]
  ],
  "weak_cooling_factor": 0.3,
  "clogged_filter_factor": 0.58,
  "clogged_filter_dehumidification_factor": 0.65,
  "door_exchange_multiplier": 4.0,
  "horizon_min": 60,
  "train_end": "2026-11-25",
  "validation_end": "2026-12-01",
  "sample_days": [
    "2026-11-06",
    "2026-11-16",
    "2026-12-04"
  ],
  "max_sensor_temp_step_c": 1.5
}
```
