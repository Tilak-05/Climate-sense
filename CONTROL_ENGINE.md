# ClimateSense — predictive pre-conditioning engine (phase 2)

This extends the previously trained ClimateSense ML backend. The FastAPI
sensor collection, MQTT/manual AC routes, SQLite DB and trained Random Forest
models remain in place. **Every new control route is advisory-only**: it reads
telemetry and gives a structured recommendation; no scheduler, MQTT dispatch,
AC command insert, or physical operation is performed.

## 1. How the engine works

1. Convert irregular ESP32 readings to completed 3-minute buckets. Require a
   valid latest DHT/PIR/AC reading, a recorded outdoor temperature 60 minutes
   earlier, and at least 80% DHT coverage during the last hour. The live route
   rejects telemetry older than six minutes.
2. Determine the next known lecture from the caller's current timetable
   context or a configured validated timetable.
3. Invoke the existing 60-minute Random Forest. It predicts temperature under
   the historical human-operated behavior; not under an alternative AC action.
4. Use a separate bounded five-coefficient observational thermal
   response model to estimate illustrative OFF and ON-at-target temperature
   trajectories up to lecture arrival (maximum 60 minutes). Weather is held
   constant at a lagged reading or supplied issued next-hour-mean forecast.
5. If an upcoming lecture has an overly warm OFF scenario, search 3-minute
   candidate starts for the latest start that reaches the **upper comfort
   boundary** at arrival. Start six minutes earlier as a planning margin.
   If no available start reaches the boundary, recommend starting now and
   state that the goal may be unattainable in the scenario.
6. For motion/active lecture, respond to measured comfort rather than using a
   counterfactual claim from Random Forest. Do not force OFF based on PIR
   silence. Recommend OFF only when vacancy was explicitly confirmed,
   15 minutes of complete quiet PIR history corroborate it, no lecture is
   active or within an hour, and full next-hour timetable coverage is known.
7. Respect explicit manual override, recent backend command attempts, observed
   state/setpoint changes, dwell time and suspected unreliable sensor data.
8. Return the plan, desired AC power and integer setpoint (abstract intent),
   rationale, both forecasts/scenarios and optional ML feature attributions.
   The new endpoints never send commands.

### Default policy (configurable comfort target by request)

| Parameter | Default |
| --- | --- |
| Desired AC setpoint | 24°C (request can select 23–27°C) |
| Room comfort lower / upper | 23°C / 26°C (target −1 / target +2) |
| Planning horizon | 60 min |
| Planning start buffer | 6 min |
| Observed minimum OFF / ON dwell | 10 / 15 min |
| Observed setpoint hold | 15 min |
| Hold after recent manual command or observed change | 20 min |
| Quiet PIR window required for OFF | 15 min |
| Re-evaluation suggestion | 3 min |

These are engineering defaults rather than measured site requirements. AC
state comes from IR/telemetry and may not reflect actual compressor power.
Off/on dwell is a lower bound on unchanged **reported** state, not an
independent compressor protection device. Manual override flags are per
request; no persistent manual-override lock or autonomous loop exists yet.

### Possible recommendations

| Action | Meaning |
| --- | --- |
| TURN_ON | Review enabling AC at proposed target setpoint |
| WAIT_FOR_PRECOOL | Review later start time; re-evaluate every 3 minutes |
| SET_TEMPERATURE | Review an absolute desired temperature |
| TURN_OFF | Verified vacancy, quiet PIR, known no upcoming class, dwell passed |
| KEEP | Retain state, monitor temperature |
| HOLD_MANUAL_OVERRIDE | Recent manual/state change or explicit override |
| HOLD_DWELL | Insufficient known unchanged state |
| REVIEW_SENSOR | Possible stuck DHT: both channels unchanged for 30 min |
| REVIEW_FAULT_SIGNAL | Experimental fault flag; inspect, not a diagnosis |

The fault model still has zero held-out recall and is **not validated for
alerts**. A positive score is used only as a reason to pause and review; a
negative score is not assurance of good equipment health.

## 2. Fit the response model

The model is a constrained additive observed temperature-change model:

    ΔT / Δt = bias + k_exchange × (T_out_lagged - T_room)
              + k_sun × daylight_proxy + k_motion × PIR
              - k_cooling × AC_enabled × min(6, max(0, T_room - setpoint))

The coefficients are fitted by constrained least squares on nonoverlapping
15-minute windows in the original training partition. Windows use stable AC
power/setpoint, valid sensor observations and no injected training faults.
All features are observed at the start; historical weather is lagged one hour
to avoid using interpolation from the future. The response model is saved as
JSON rather than another opaque executable model.

Validation/test MAE concerns observed stable-state **15-minute** temperature
change only. For illustrative plans it rolls forward in up-to-three-minute
Euler steps with current motion and an assumed constant outdoor value.
The parameters do not identify a causal AC treatment effect because human
controls were not randomized; both the known dataset and its fault labels
are synthetic. The results are not a claim that a 60-minute counterfactual
trajectory or real HVAC response is accurate.

To rebuild the artifact (already fitted):

```bat
python -m control.thermal
```

## 3. Timetable

Use the explicit request fields `lecture_scheduled`, `minutes_to_next_lecture`
and `is_holiday`, or provide a timetable JSON file. For example, edit
`config/timetable.example.json`, copy it to `config/timetable.json`,
replace the illustrative validity dates, lecture intervals and holidays with
the actual classroom schedule, and set the environment variable before
starting FastAPI (Windows Command Prompt):

```bat
set CLIMATESENSE_TIMETABLE=config\timetable.json
```

The example is copied from the synthetic generator, valid Nov 4–Dec 7 2026;
it is never loaded automatically. The format supports weekly intervals,
holiday dates and special per-date overrides. Intervals are local IST,
Monday=0 through Sunday=6. Overlapping periods, incompatible timezone and
contradictory override/holiday entries are rejected. Outside the validity
range timetable context is considered unknown. No actual attendance or live
college schedule is inferred.

## 4. Run the engine

From the smart_backend folder, install requirements as in README.md.
The previous model artifacts and new thermal-response artifact are included.

Run the provided example **without ESP32 or broker**:

```bat
python -m control.replay --demo
```

Run historical test-period policy replay (every 30 minutes):

```bat
python -m control.replay
```

The replay does not overwrite historical temperatures or AC states and does
not simulate feedback from decisions. Do not calculate energy saved from it.

## 5. FastAPI routes

Start with:

```bat
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs and see **Predictive pre-conditioning**.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | /api/control/status | Policy defaults, timetable status, model calibration report |
| POST | /api/control/plan | Submit past readings and context; return plan |
| GET | /api/control/latest | Read latest completed buckets from existing SQLite DB, return plan |

Example call:

```bat
curl -X POST http://127.0.0.1:8000/api/control/plan -H "Content-Type: application/json" --data-binary "@reports/example_control_request.json"
```

Example live request, using manually known lecture context:

```
GET /api/control/latest?lecture_scheduled=false&minutes_to_next_lecture=30&is_holiday=false
```

The live route returns 409 when the uploaded historical DB has no fresh data.
Connect ESP32 and collect at least an hour before testing. The live database
is read-only for the new routes; any recent manual attempt (including a failed
publish), from `ac_commands` history, protects the operator's intent. The
code supports the existing legacy and newer timestamp schemas.

POST optionally accepts a caller-supplied issued forecast:
```json
{"weather_forecast":{"issued_at":"2026-12-26T08:00:00+05:30","next_hour_mean_c":30.0}}
```
It must have been issued by the decision timestamp and within six hours.
This is context for the thermal scenarios; it does not change the trained
Random Forest's feature definition. No external forecast API is fetched
automatically. If omitted, the engine uses recorded outdoor temperature
from an hour before the decision, explicitly labeled.

Use `next_60min_known=true` only if the caller really knows the next hour's
schedule, and `vacancy_confirmed=true` only after a responsible person
confirms the room is empty. A manual_override flag supports per-request
protection. The response always includes `command_sent: false`.

## 6. Why no automatic commands yet?

The original manual MQTT endpoint supports ON/OFF/TEMP_UP/TEMP_DOWN; the
new absolute setpoint intent is not a verified MQTT firmware protocol.
Do not send the advisory JSON directly to the ESP32. The new APIs are
read-only, and therefore cannot physically change the AC.

Before enabling autonomous operation: calibrate the response on real data
using controlled cooling experiments and independent test periods; confirm
manufacturer limits and the exact ESP32 absolute-setpoint/ack protocol;
implement authenticated control, persisted manual override and emergency
stop, a restart-safe command/dwell state machine, acknowledgements,
idempotency, and an opt-in scheduler. Keep the legacy manual commands
separate. Avoid exposing the existing unauthenticated server to the internet.

## 7. Tests

```bat
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The tests use mock/manual telemetry and temporary DB copies; no physical AC
or MQTT broker is contacted.
