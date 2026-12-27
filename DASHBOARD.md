# ClimateSense dashboard — final integration

The dashboard follows the supplied ClimateSense visual reference: room-photo
glass panels, large temperature readout, circular AC control, temperature chart,
AI reasoning, sensor history and alerts. It uses the supplied photo and font,
plain HTML/CSS/JavaScript, and the same FastAPI server as your ML/IoT backend.
No separate Node/React server, CDN, or frontend build is required.

## Quick start on Windows

Extract the ZIP. Open Command Prompt inside `smart_backend`. Python 3.12
is recommended to match the trained scikit-learn artifacts.

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/dashboard/ in your browser.
The backend API root remains at http://127.0.0.1:8000/ and API documentation
at http://127.0.0.1:8000/docs. The dashboard is not a standalone HTML file:
open it via FastAPI, not by double-clicking index.html.

### Demo (no hardware or broker required)

Select **Demo** (or open http://127.0.0.1:8000/dashboard/?mode=demo).
A fixed held-out synthetic sample at 12:45 IST on 2 Dec 2026 supplies the
observations and timetable. The prediction and advice are calculated by
the existing trained model and control engine, using only history available
at that sample time. Demo data are never inserted in your live database.

The draft setpoint and power controls work in Demo. Applying settings
creates a temporary local simulation log, not an AC command, and does not
alter the synthetic source telemetry. Reload to clear simulated commands.
Use the settings panel to test other schedule and comfort assumptions.
Select **Calculate plan** after changing settings. Enable forecast
explanation before calculating to see approximate Shapley contributions.

### Connect your ESP32 for live use

1. Follow `HARDWARE_INTEGRATION.md` and `../firmware/README.md`. Configure
   both broker credentials and a strong `CLIMATESENSE_CONTROL_TOKEN`.
   The token is entered in the confirmation dialog, not saved by the UI.
2. Configure the firmware `secrets.h` with your own Wi-Fi network,
   PC LAN address, EMQX device credentials and verified CA certificate.
   Upload using Arduino IDE with the specified libraries. Use the updated
   backend and firmware together. Do not change your physical GPIO wiring
   unless required by your actual hardware and sketch configuration.
3. Stop the localhost server and run with `--host 0.0.0.0` for ESP32 LAN
   access. Keep it on a trusted private network only. Legacy telemetry
   routes are unauthenticated and the local HTTP server is not encrypted.
4. Select **Live room**. Snapshot refreshes every five seconds. Historical
   readings are identified as stale; new readings must arrive within 30
   seconds for manual dispatch via the dashboard. A valid recent history,
   including at least 60 minutes for required model inputs, is necessary
   for predictive advice. MQTT and server token must be configured to send.
5. Copy and adapt `config/timetable.example.json` to actual class times,
   holidays and validity dates. Set `CLIMATESENSE_TIMETABLE` to the
   configured file path before starting the backend, or explicitly enter
   schedule details in the dashboard. The example is never auto-loaded.

### Dashboard sections

- **Overview**: newest stored indoor/outdoor temperature, humidity and PIR
  activity, telemetry freshness, tracked AC vs. editable draft, absolute
  temperature from 17–32°C in both power modes, one-point 60-minute RF
  forecast, experimental conditional thermal scenario chart, timetable,
  advisory recommendation and optional feature contributions.
- **History**: latest 60 actual readings, CSV export via backend,
  command queue and ESP32 acknowledgement history. Demo export is separate.
- **Alerts**: connectivity and data problems, unknown AC state, timetable
  status, manual hold, command errors and experimental anomaly flag when
  available; measured offline synthetic-test model metrics.

The displayed forecast is one future endpoint, not a line of multiple RF
predictions; the dashed connector is just a visual guide. The thermal
scenario traces are separate observational estimates. The present system
does not automatically fetch a future weather forecast; the planner's
fallback relies on recorded outdoor temperature. Neither the forecast nor
the thermal model is a real-world validated intervention or energy model.

### Control safety and acknowledgement

Use recommendation copies an intent into the draft only. Every real
dispatch requires an explicit confirmation and server control token,
using POST /api/ac-command with SET_STATE. The interface does not
optimistically change actual sensor or AC state after sending. The history
shows enqueue, acknowledgement, rejection, or unknown/expired status.
IR transmission is not physical confirmation. Do not repeatedly send
commands when acknowledgement is absent; examine the physical AC and
firmware logs. PIR quiet does not establish vacancy. The planner and
backend do not automatically actuate the AC.

## Verification

Run from smart_backend:

```bat
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

20 Python tests passed in the preparation environment, including mocked
MQTT command/ack tests, read-only dashboard snapshots, static HTTP routes
and real model inference on demo data. JavaScript syntax checked using
`node --check dashboard/static/app.js`. See `reports/dashboard_test_results.txt`.
The lightweight JavaScript DOM/fetch smoke test also passed (run
`node tests/dashboard_ui_smoke.cjs`); it checks demo isolation, draft and
confirmation interactions and stale-live dispatch blocking.
The existing native C++ transport guard tests also passed. Full visual
browser rendering, Arduino compilation and physical hardware/broker
verification were not available; test them with the actual setup. The
original SQLite database is included unchanged and migrated only on
server startup. Back it up before updating your running system.
