# ClimateSense Phase 3 — ESP32 hardware integration

The previous ESP32 sketch used HTTP polling for commands, but the previous
server lacked that GET route and published MQTT. The updated sketch keeps
HTTP telemetry but receives commands from MQTT. Configure the ESP32 sketch
in the sibling `firmware/ClimateSense_ESP32/` folder using its README.
Your original database and the earlier ML/pre-conditioning modules are included.

## Windows setup

1. Extract the complete ZIP. Open a terminal in `smart_backend`. Install
   Python 3.11/3.12 dependencies:

```bat
python -m pip install -r requirements.txt
```

2. Set broker credentials as in the earlier backend plus a private manual
   control token. Use actual credentials and a strong random token (do not
   use the placeholder). For example in Windows Command Prompt:

```bat
set MQTT_HOST=YOUR_EMQX_HOST
set MQTT_PORT=8883
set MQTT_USERNAME=YOUR_BACKEND_USERNAME
set MQTT_PASSWORD=YOUR_BACKEND_PASSWORD
set CLIMATESENSE_CONTROL_TOKEN=YOUR_LONG_RANDOM_SECRET
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

Generate a token locally using `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
Use a trusted private LAN only; this HTTP server is not suitable for public
exposure. These settings are per-shell; backend manual network commands
fail closed when the token is absent. The existing legacy sensor endpoint
is still unauthenticated: do not expose it to untrusted networks.
The token protects the manual AC API, but is not a substitute for HTTPS,
network isolation and broker ACLs. Use TLS MQTT with verified certificates.

3. Enter the PC LAN address and valid TLS MQTT settings in the ESP32's
   `secrets.h`, upload the full sketch and observe Serial Monitor.
   The backend subscribes to `smartroom/room_01/ack`, ESP32 subscribes to
   `smartroom/room_01/command`. The ESP32 still posts sensors via the
   existing `/api/sensor-data` every five seconds.

4. Open the FastAPI docs at http://127.0.0.1:8000/docs.
   In **POST /api/ac-command**, enter your secret as x-control-token and
   a request body like:

```json
{"device_id":"room_01","command":"SET_STATE","ac_power":true,"ac_temperature":24}
```

   This is a manual, deliberate request to turn the AC ON at 24°C. It will
   publish only if the broker is connected. Test on hardware under your
   supervision. For OFF: use `ac_power:false` and the chosen retained
   setpoint. Accepts 17–32°C integer setpoints; old ON, OFF, TEMP_UP,
   TEMP_DOWN and strings ON:18, OFF:24, SET_TEMP:26 work too.

5. Query `GET /api/ac-command/room_01/history`. A response with
   `mqtt_sent:1` means the broker client enqueue succeeded, not that the device
   received it. Check ack_status, ack_reason, ack_timestamp and
   ack_ac_state_known/power/temperature. Only `ir_sent` means the ESP32
   reported IR transmission. `physical_confirmation` is always false.
   If ack_unknown_expired, don't auto-retry. Confirm physical state/Serial
   Monitor before creating another manual request.

## Decision engine usage (still advisory)

```
GET /api/control/latest?lecture_scheduled=false&minutes_to_next_lecture=30&is_holiday=false
```

Check its recommendation and proposed_intent. Have a responsible person
review it and choose a manual command using POST. No new endpoint sends
commands automatically, and firmware rejects automation by default.
The controller honors physical/serial manual overrides reported in
telemetry along with recent backend manual command attempts. It masks
explicitly unknown AC state from features instead of treating it as OFF.

## Backward compatibility and migrations

The SQLite file included in the ZIP has unchanged original bytes. On startup,
the backend automatically adds nullable sensor telemetry and acknowledgement
columns without replacing rows or tables. Back up your actual database
before starting. Use the same DB for the same ESP32 so command IDs remain
monotonically increasing across process restarts.

Old firmware data can still be ingested (new metadata is optional), but
historical rows lacking the state flag cannot establish confirmed AC
state. Old server MQTT payloads lacking source/expiry cannot actuate new
firmware. Configure both updated components together.

## Test results and limitations

See reports/hardware_test_results.txt and firmware/tests/native_test_results.txt.
The backend tests mock all broker publishing and acknowledgement delivery;
no network commands were sent. Native host C++ tests exercise the
transport guard helpers but are not full ESP32 firmware compilation.
The full Arduino sketch was not built/flashed in the available environment.
The original sketch uses DAIKIN200 custom decoding and DAIKIN176 TX; that
choice has been preserved pending actual hardware confirmation.

Real room calibration, absolute setpoint reception verification, actual
compressor feedback, measured energy savings, persistent emergency stop
and an authenticated, restart-safe scheduler remain future work. Prior
fault model is experimental, and all thermal model calibration so far
uses synthetic room data.
