# ClimateSense — complete AI, IoT and dashboard project

**Start here:** [DASHBOARD.md](DASHBOARD.md) explains launching the integrated
reference-inspired frontend at `http://127.0.0.1:8000/dashboard/`, testing with
Demo mode, and connecting your actual ESP32. No separate frontend server is needed.

This is an extended **copy** of the supplied smart_backend project. The original
ESP32 HTTP/MQTT sensor routes, SQLite history/export and manual AC command
routes are retained. The new ML endpoints are read-only and do not send commands.

## What is included

- `main.py`: existing FastAPI backend with ML router, environment-based MQTT
  credentials and a non-destructive migration for the uploaded legacy command table.
- `sensor_data.db`: original uploaded database (1,401 historical sensor rows).
  No synthetic data were inserted into SQLite.
- `data/`: original synthetic master CSV, provenance/data dictionary, generator
  and cached archive weather.
- `splits/`: original chronological train, validation and test CSVs.
- `ml/features.py`: reusable point-in-time feature engineering.
- `ml/train.py`: preprocessing, model comparison, fitting, evaluation, exports.
- `ml/predict.py`: inference and approximate Shapley feature attributions.
- `ml/api.py`: FastAPI endpoints for telemetry history and SQLite.
- `models/`: fitted Random Forest forecast artifacts and experimental fault model.
- `processed/`: engineered CSVs and model-ready numerical CSVs.
- `reports/`: evaluation values, actual/predicted CSVs, chart and example inference.
- `ClimateSense_walkthrough.ipynb`: optional interactive project walkthrough.
- `dashboard/`: static web dashboard and read-only snapshot API.
- `control/`: advisory predictive pre-conditioning, timetable and thermal engine.
- `../firmware/`: updated ESP32 sketch, integration instructions and native guard tests.
- `tests/`: 20 offline tests covering ML, control, hardware protocol and dashboard routes.

## 1. Setup (Windows Command Prompt)

Extract the ZIP and open a terminal **inside** the smart_backend directory.
Use Python 3.11 or 3.12. Do not copy the old Windows virtual environment.
For example:

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The trained artifacts were generated with Python 3.12 and scikit-learn 1.8.0.
Install the pinned requirements to load them, or retrain if you use a different
compatible environment. On PowerShell activation is
`.\.venv\Scripts\Activate.ps1`. If the launcher is unavailable, use a compatible
`python -m venv .venv`.

## 2. Use the trained model immediately (no ESP32 needed)

```bat
python -m ml.predict --split test --row 500 --explain
```

This reads the supplied test row and only earlier readings to predict observed
indoor temperature 60 minutes later. The actual observed future temperature is
displayed separately for offline comparison. To use only existing backend
sensor fields, add `--sensor-only`. Some rows near outages will be rejected
because there is insufficient fresh input history.

## 3. Recreate the preprocessing and train the models

```bat
python -m ml.train
```

No internet or external API requests are required. This rewrites the files in
`models/`, `processed/`, and the model evaluation files in `reports/`.
Restart the backend after retraining (models are cached in the server process).
Use the original chronological split, with the last 20 (one-hour) forecasting
labels masked in each split. The Random Forest and all baseline candidates are
fit on the training split only. The lowest **validation MAE** selects the
forecast model, then the test split is scored.

### Preprocessed data

- `*_engineered.csv`: timestamp, all 52 engineered features, eligible flags, and
  the two labels. NaNs intentionally represent unavailable readings/labels.
- `forecast_live_*_ready.csv`: fully numeric sensor/time-feature matrix after
  the fitted train-only imputer (plus missingness indicators), with untouched
  temperature labels. Includes only eligible rows.
- `forecast_schedule_*_ready.csv`: same, with timetable context.
- `fault_*_ready.csv`: numeric fault classifier inputs and binary label.
  These use an experimental classifier which failed fault recall.

Do NOT feed timestamps, target columns, fault truth or eligibility columns to
an ML model as features. Do NOT use model-ready test rows to fit a model.
The joblib files contain the complete fitted preprocessing pipeline and model;
send raw history through the inference code instead of manually building
features. Only load locally trusted joblib files.

## 4. Start the integrated backend

```bat
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs. The app starts without MQTT credentials for
offline development. To use your actual EMQX broker, set credentials in your
terminal before starting it. The original uploaded source contained a plaintext
broker password; it is intentionally removed from this copy. Rotate it in
EMQX and use the new secret, not a password committed to code.

Windows Command Prompt examples (replace placeholders, do not include angle
brackets):

```bat
set MQTT_HOST=YOUR_EMQX_HOST
set MQTT_PORT=8883
set MQTT_USERNAME=YOUR_USERNAME
set MQTT_PASSWORD=YOUR_NEW_PASSWORD
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

Use LAN binding only on a trusted network when the ESP32 needs HTTP access;
the existing backend does not implement authentication. Do not expose it
directly to the internet. No broker or physical AC was contacted while testing.
Set `CLIMATESENSE_DB` if your live database is stored at another path; back it
up before starting an upgraded backend. The supplied old command table has
`created_at`/ `consumed`, while the supplied backend expects
`timestamp`/ `mqtt_sent`. The new startup adds the latter columns, preserving
the old schema and rows. Existing legacy manual command behavior is preserved;
MQTT publish success is not a device acknowledgement.

### New ML routes

| Method | Route | Purpose |
|---|---|---|
| GET | /api/ml/status | Model evaluation summary and limitations |
| GET | /api/ml/latest | Read recent SQLite telemetry, predict from last completed 3-minute bucket |
| GET | /api/ml/latest?lecture_scheduled=true&minutes_to_next_lecture=15&is_holiday=false&explain=true | Weather + timetable-aware advisory (caller supplies actual schedule) |
| POST | /api/ml/predict | Predict from a submitted list of timestamped readings; useful without hardware |

The `/latest` route needs fresh telemetry, roughly 60 minutes of history,
a valid outdoor temperature reading 60 minutes ago and at least 80% DHT
coverage in the past 60 minutes. It may return HTTP 409 for stale/no recent
data, or 422 when inputs are incomplete. Your uploaded database has October
2026 observations, so it will not produce a *live* prediction on its own.
The backend uses only existing recorded fields (no invented occupancy or
weather forecast). When timetable context is available it must be supplied at
the time of the prediction; live college timetable integration is not included.
PIR motion is not proof of occupancy or absence.

For a complete POST body, use the included `reports/example_api_request.json`
in Swagger under POST /api/ml/predict, or run:

```bat
curl -X POST http://127.0.0.1:8000/api/ml/predict -H "Content-Type: application/json" --data-binary "@reports/example_api_request.json"
```

Use `"explain": true` to request local approximate Shapley attributions. These
estimate contribution in °C for the forecast and raw score for the fault model;
they are not official SHAP package output or causal evidence.

## 5. Run the tests

```bat
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Tests mock broker publishing and create a temporary DB copy. They never send
physical AC commands.

## Important limitations and next steps

The dataset documentation states that the classroom, AC behavior, occupancy
and faults were simulated; only historical weather is supplied. It reflects
human operation, **not** a tested autonomous control policy. Neither the
forecast metrics nor the fault model establish real-world accuracy or energy
savings. The experimental fault classifier does not identify the fault
types reliably and is not accepted for real fault alerts. Collect actual,
timestamped ESP32 data and multiple labeled fault episodes, then evaluate on
new days/rooms and unseen complete episodes.

Temperature forecasts predict the room trajectory under the historical
human-operated behavior. They do not tell what would happen after a different
AC command. The advisory is deliberately not an autonomous ON/OFF controller.
The next development phase should add real schedule/issued weather forecast
integration, thermal-response calibration, control-policy validation,
minimum on/off timing and manual override protections before any automatic
MQTT actuation. The existing manual AC endpoint remains separate.

## Phase 2: Predictive pre-conditioning engine

The new `control/` package includes an observational thermal-response
calibration, timetable parsing, explainable planning, safety guards and
read-only FastAPI control endpoints. Start with [CONTROL_ENGINE.md](CONTROL_ENGINE.md).

```bat
python -m control.replay --demo
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

See `/api/control/plan`, `/api/control/latest`, and `/api/control/status`.
Recommendations are not transmitted to the AC. The original models and
manual endpoint remain separate.

## Phase 3: Updated ESP32 protocol and manual network commands

Read [HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md). The new ESP32
uses MQTT for commands and HTTP for telemetry. **Set
CLIMATESENSE_CONTROL_TOKEN** before using the manual command endpoint;
the Swagger header is x-control-token. Its ACK history distinguishes
MQTT enqueue from reported IR transmission. Existing ML/control routes
remain advisory-only. Both updated backend and firmware are required.
