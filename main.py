"""
Smart Room IoT Backend
ESP32 + FastAPI + EMQX Cloud + SQLite

HTTP sensor endpoint:
    POST /api/sensor-data

AC commands:
    POST /api/ac-command

Database:
    sensor_data.db
"""

import csv
import io
import json
import os
import sqlite3
import threading
import secrets
import time
from datetime import datetime, timezone
from typing import Optional

import requests
import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from dashboard.api import make_router as make_dashboard_router
from hardware_protocol import ACCommandRequest, payload as command_payload, metadata as sensor_metadata, migrate as migrate_hardware, record_ack, ID_MAX, COMMAND_TTL_S
from ml.api import make_router
from control.api import make_router as make_control_router


# ============================================================
# CONFIGURATION
# ============================================================

APP_NAME = "Smart Room IoT Backend"
DEVICE_ID = "room_01"

# EMQX CLOUD
# Set credentials in your terminal/environment; never commit passwords.
MQTT_HOST = os.getenv("MQTT_HOST", "")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USERNAME = os.getenv("MQTT_USERNAME", "")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")

# MQTT TOPICS
MQTT_SENSOR_TOPIC = f"smartroom/{DEVICE_ID}/sensors"
MQTT_COMMAND_TOPIC = f"smartroom/{DEVICE_ID}/command"
MQTT_STATUS_TOPIC = f"smartroom/{DEVICE_ID}/status"
MQTT_ACK_TOPIC = f"smartroom/{DEVICE_ID}/ack"

# SQLITE DATABASE
DATABASE = os.getenv("CLIMATESENSE_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "sensor_data.db"))

# WEATHER
WEATHER_REFRESH_INTERVAL = 300

# AC TEMPERATURE LIMITS
MIN_AC_TEMPERATURE = 17
MAX_AC_TEMPERATURE = 32


# ============================================================
# GLOBAL VARIABLES
# ============================================================

mqtt_client: Optional[mqtt.Client] = None
mqtt_connected = False

mqtt_lock = threading.Lock()
weather_lock = threading.Lock()

last_weather_temperature = None
last_weather_update = 0


# ============================================================
# FASTAPI
# ============================================================

app = FastAPI(
    title=APP_NAME,
    description="Smart Room IoT backend using EMQX Cloud MQTT",
    version="2.0.0",
)

app.include_router(make_router(DATABASE, DEVICE_ID))
app.include_router(make_control_router(DATABASE, DEVICE_ID))
app.include_router(make_dashboard_router(DATABASE, DEVICE_ID, lambda: {
    "mqtt_connected": mqtt_connected,
    "control_configured": bool(os.getenv("CLIMATESENSE_CONTROL_TOKEN", "")),
}))
app.mount("/dashboard", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "dashboard", "static"), html=True), name="dashboard")


# ============================================================
# PYDANTIC MODELS
# ============================================================

# ============================================================
# DATABASE
# ============================================================

def get_db_connection():
    conn = sqlite3.connect(
        DATABASE,
        timeout=30,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    return conn


def initialize_database():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sensor_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            indoor_temperature REAL,
            indoor_humidity REAL,
            outdoor_temperature REAL,
            motion INTEGER,
            ac_power INTEGER,
            ac_temperature REAL,
            timestamp TEXT NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ac_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            command TEXT NOT NULL,
            mqtt_sent INTEGER DEFAULT 0,
            timestamp TEXT NOT NULL
        )
    """)

    # The uploaded database uses an earlier command schema. Add columns
    # non-destructively and preserve existing rows and created_at.
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(ac_commands)")}
    if "mqtt_sent" not in columns:
        cursor.execute("ALTER TABLE ac_commands ADD COLUMN mqtt_sent INTEGER DEFAULT 0")
    if "timestamp" not in columns:
        cursor.execute("ALTER TABLE ac_commands ADD COLUMN timestamp TEXT")
        if "created_at" in columns:
            cursor.execute("UPDATE ac_commands SET timestamp=created_at WHERE timestamp IS NULL")

    migrate_hardware(conn)
    conn.commit()
    conn.close()

    print("[DB] Database initialized successfully")


# ============================================================
# OUTDOOR WEATHER
# ============================================================

def get_outdoor_temperature():
    global last_weather_temperature, last_weather_update

    current_time = time.time()

    with weather_lock:
        if (
            last_weather_temperature is not None
            and current_time - last_weather_update
            < WEATHER_REFRESH_INTERVAL
        ):
            return last_weather_temperature

    try:
        response = requests.get(
            "https://wttr.in/Baramati?format=j1",
            timeout=10,
            headers={"User-Agent": "SmartRoom-IoT/1.0"},
        )
        response.raise_for_status()

        data = response.json()
        temperature = float(
            data["current_condition"][0]["temp_C"]
        )

        with weather_lock:
            last_weather_temperature = temperature
            last_weather_update = current_time

        print(
            f"[WEATHER] Baramati outdoor temperature: "
            f"{temperature} °C"
        )

        return temperature

    except Exception as exc:
        print(f"[WEATHER] Failed to get temperature: {exc}")

        with weather_lock:
            return last_weather_temperature


# ============================================================
# SAVE SENSOR DATA
# ============================================================

def save_sensor_data(data: dict):
    extra = sensor_metadata(data)
    outdoor_temperature = get_outdoor_temperature()

    timestamp = datetime.now(timezone.utc).isoformat()

    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            INSERT INTO sensor_data (
                device_id,
                indoor_temperature,
                indoor_humidity,
                outdoor_temperature,
                motion,
                ac_power,
                ac_temperature,
                timestamp, ac_state_known, ac_state_source, manual_override_remaining_s, last_command_id, firmware_version
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data.get("device_id"),
            data.get("indoor_temperature"),
            data.get("indoor_humidity"),
            outdoor_temperature,
            1 if data.get("motion") else 0,
            1 if data.get("ac_power") else 0,
            data.get("ac_temperature"),
            timestamp,
            *extra,
        ))

        conn.commit()
        inserted_id = cursor.lastrowid

        return inserted_id

    finally:
        conn.close()


# ============================================================
# MQTT CALLBACKS
# ============================================================

def on_connect(
    client,
    userdata,
    flags,
    reason_code,
    properties,
):
    global mqtt_connected

    if reason_code == 0:
        mqtt_connected = True

        print("[MQTT] Connected to EMQX Cloud successfully")
        print(f"[MQTT] Host: {MQTT_HOST}")
        print(f"[MQTT] Port: {MQTT_PORT}")

        result, _ = client.subscribe(
            MQTT_SENSOR_TOPIC,
            qos=1,
        )

        if result == mqtt.MQTT_ERR_SUCCESS:
            print(f"[MQTT] Subscribed: {MQTT_SENSOR_TOPIC}")
        else:
            print(f"[MQTT] Subscription failed: {result}")

        result, _ = client.subscribe(MQTT_ACK_TOPIC, qos=1)
        if result != mqtt.MQTT_ERR_SUCCESS:
            print(f"[MQTT] ACK subscription failed: {result}")

        client.publish(
            MQTT_STATUS_TOPIC,
            json.dumps({
                "device_id": DEVICE_ID,
                "backend": "online",
                "timestamp": datetime.now(
                    timezone.utc
                ).isoformat(),
            }),
            qos=1,
            retain=True,
        )

    else:
        mqtt_connected = False
        print(f"[MQTT] Connection failed: {reason_code}")


def on_disconnect(
    client,
    userdata,
    disconnect_flags,
    reason_code,
    properties,
):
    global mqtt_connected

    mqtt_connected = False
    print(f"[MQTT] Disconnected: {reason_code}")


def on_message(client, userdata, msg):
    print(f"[MQTT] Message received: {msg.topic}")

    try:
        data = json.loads(msg.payload.decode("utf-8"))

        if msg.topic == MQTT_SENSOR_TOPIC:
            process_sensor_message(data)
        elif msg.topic == MQTT_ACK_TOPIC:
            conn = get_db_connection()
            try:
                stored = record_ack(conn, data, DEVICE_ID, datetime.now(timezone.utc).isoformat())
                conn.commit()
                print(f"[MQTT] Acknowledgement stored: {stored}")
            finally:
                conn.close()
        else:
            print(f"[MQTT] Unknown topic: {msg.topic}")

    except json.JSONDecodeError:
        print("[MQTT] ERROR: Invalid JSON received")

    except Exception as exc:
        print(f"[MQTT] ERROR processing message: {exc}")


# ============================================================
# PROCESS MQTT SENSOR DATA
# ============================================================

def process_sensor_message(data: dict):
    required_fields = [
        "device_id",
        "indoor_temperature",
        "indoor_humidity",
        "motion",
        "ac_power",
        "ac_temperature",
    ]

    missing_fields = [
        field for field in required_fields
        if field not in data
    ]

    if missing_fields:
        print(f"[SENSOR] Missing fields: {missing_fields}")
        return

    if data["device_id"] != DEVICE_ID:
        print(f"[SENSOR] Unknown device: {data['device_id']}")
        return

    try:
        inserted_id = save_sensor_data(data)
        print(
            f"[SENSOR] MQTT data stored successfully. "
            f"Database ID: {inserted_id}"
        )

    except Exception as exc:
        print(f"[SENSOR] Database error: {exc}")


# ============================================================
# MQTT CLIENT
# ============================================================

def create_mqtt_client():
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"fastapi-backend-{DEVICE_ID}",
        protocol=mqtt.MQTTv5,
    )

    client.username_pw_set(
        MQTT_USERNAME,
        MQTT_PASSWORD,
    )

    client.tls_set()

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    client.reconnect_delay_set(
        min_delay=2,
        max_delay=30,
    )

    return client


def start_mqtt():
    global mqtt_client, mqtt_connected

    if not (MQTT_HOST and MQTT_USERNAME and MQTT_PASSWORD):
        print("[MQTT] Skipped: configure MQTT_HOST, MQTT_USERNAME, MQTT_PASSWORD to enable.")
        return

    try:
        print("[MQTT] Starting MQTT client")

        mqtt_client = create_mqtt_client()

        print(f"[MQTT] Connecting to {MQTT_HOST}:{MQTT_PORT}")

        mqtt_client.connect(
            MQTT_HOST,
            MQTT_PORT,
            keepalive=60,
        )

        mqtt_client.loop_start()

    except Exception as exc:
        mqtt_connected = False
        print(f"[MQTT] Initial connection failed: {exc}")


def stop_mqtt():
    global mqtt_client

    if mqtt_client is None:
        return

    try:
        mqtt_client.publish(
            MQTT_STATUS_TOPIC,
            json.dumps({
                "device_id": DEVICE_ID,
                "backend": "offline",
                "timestamp": datetime.now(
                    timezone.utc
                ).isoformat(),
            }),
            qos=1,
            retain=True,
        )

        time.sleep(0.5)

        mqtt_client.loop_stop()
        mqtt_client.disconnect()

        print("[MQTT] MQTT stopped")

    except Exception as exc:
        print(f"[MQTT] Shutdown error: {exc}")


# ============================================================
# PUBLISH AC COMMAND THROUGH MQTT
# ============================================================

def publish_ac_command(request: ACCommandRequest, command_id: int, issued_at_epoch: int):
    """Broker enqueue is not physical AC delivery; track device ACK separately."""
    if mqtt_client is None or not mqtt_connected:
        return False
    message = command_payload(request, command_id, issued_at_epoch)
    if time.time() >= message["expires_at_epoch"]:
        return False
    try:
        result = mqtt_client.publish(MQTT_COMMAND_TOPIC, json.dumps(message), qos=1, retain=False)
        return result.rc == mqtt.MQTT_ERR_SUCCESS
    except Exception as exc:
        print(f"[MQTT] Publish error: {exc}")
        return False


# ============================================================
# STARTUP / SHUTDOWN
# ============================================================

@app.on_event("startup")
def startup_event():
    print(f"[SYSTEM] Starting {APP_NAME}")

    initialize_database()
    start_mqtt()

    print(f"[SYSTEM] Sensor topic: {MQTT_SENSOR_TOPIC}")
    print(f"[SYSTEM] Command topic: {MQTT_COMMAND_TOPIC}")
    print("[SYSTEM] Backend started")


@app.on_event("shutdown")
def shutdown_event():
    print("[SYSTEM] Shutting down")
    stop_mqtt()


# ============================================================
# ROOT / HEALTH
# ============================================================

@app.get("/")
def root():
    return {
        "application": APP_NAME,
        "dashboard": "/dashboard/",
        "status": "running",
        "device_id": DEVICE_ID,
        "mqtt": {
            "host": MQTT_HOST,
            "port": MQTT_PORT,
            "connected": mqtt_connected,
        },
        "topics": {
            "sensor": MQTT_SENSOR_TOPIC,
            "command": MQTT_COMMAND_TOPIC,
            "status": MQTT_STATUS_TOPIC,
            "ack": MQTT_ACK_TOPIC,
        },
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "mqtt_connected": mqtt_connected,
        "device_id": DEVICE_ID,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ============================================================
# AC COMMAND API
# ============================================================

@app.post("/api/ac-command")
def send_ac_command(request: ACCommandRequest, x_control_token: Optional[str] = Header(default=None)):
    """Explicit human-approved command only; read-only planner never invokes this."""
    configured_token = os.getenv("CLIMATESENSE_CONTROL_TOKEN", "")
    if not configured_token:
        raise HTTPException(503, "Configure CLIMATESENSE_CONTROL_TOKEN before enabling manual network commands")
    if not isinstance(x_control_token, str) or not secrets.compare_digest(x_control_token.encode(), configured_token.encode()):
        raise HTTPException(401, "Invalid control token")
    if request.device_id != DEVICE_ID:
        raise HTTPException(404, "Unknown device")
    if not mqtt_connected:
        raise HTTPException(503, "MQTT broker is not connected")
    issued = int(time.time())
    timestamp = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        columns = {row[1] for row in cursor.execute("PRAGMA table_info(ac_commands)")}
        names = ["device_id", "command", "mqtt_sent", "timestamp", "desired_ac_power",
                 "desired_ac_temperature", "issued_at_epoch", "expires_at_epoch"]
        values = [request.device_id, request.command, 0, timestamp,
                  None if request.ac_power is None else int(request.ac_power), request.ac_temperature,
                  issued, issued + COMMAND_TTL_S]
        if "created_at" in columns:
            names.append("created_at")
            values.append(timestamp)
        cursor.execute(f"INSERT INTO ac_commands ({','.join(names)}) VALUES ({','.join('?' for _ in values)})", values)
        command_id = cursor.lastrowid
        if not 0 < command_id <= ID_MAX:
            conn.rollback()
            raise HTTPException(503, "Command ID exceeds firmware range; service required")
        conn.commit()
    finally:
        conn.close()
    mqtt_success = publish_ac_command(request, command_id, issued)
    conn = get_db_connection()
    try:
        conn.execute("UPDATE ac_commands SET mqtt_sent=? WHERE id=?", (int(mqtt_success), command_id))
        conn.commit()
    finally:
        conn.close()
    if not mqtt_success:
        raise HTTPException(503, {"message": "Command saved but broker enqueue failed", "command_id": command_id})
    # Device ACK may arrive very quickly. Still report enqueue rather than claiming it was sent to AC.
    return {"status": "success", "message": "Command queued to MQTT; check command history for ESP32 acknowledgement",
            "device_id": request.device_id, "command_id": command_id, "command": request.command,
            "expires_at_epoch": issued + COMMAND_TTL_S, "physical_confirmation": False}


@app.get("/api/ac-command/{device_id}/history")
def get_ac_command_history(
    device_id: str,
    limit: int = 50,
):
    if device_id != DEVICE_ID:
        raise HTTPException(
            status_code=404,
            detail="Unknown device",
        )

    limit = min(max(limit, 1), 500)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, device_id, command, mqtt_sent, timestamp, desired_ac_power, desired_ac_temperature,
                   issued_at_epoch, expires_at_epoch, ack_status, ack_reason, ack_timestamp, ack_ac_state_known,
                   ack_ac_power, ack_ac_temperature, ack_manual_override_remaining_s, ack_firmware_version
            FROM ac_commands
            WHERE device_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (device_id, limit))

        rows = cursor.fetchall()

    finally:
        conn.close()

    commands = []
    for row in rows:
        item = dict(row)
        if item["ack_status"]:
            item["delivery_status"] = item["ack_status"]
        elif not item["mqtt_sent"]:
            item["delivery_status"] = "not_queued"
        elif item["expires_at_epoch"] is not None and time.time() >= item["expires_at_epoch"]:
            item["delivery_status"] = "ack_unknown_expired"
        else:
            item["delivery_status"] = "awaiting_device_ack"
        item["physical_confirmation"] = False
        commands.append(item)
    return {"device_id": device_id, "count": len(commands), "commands": commands}


# ============================================================
# FIX: RECEIVE HTTP POST FROM ESP32
# ============================================================

@app.post("/api/sensor-data")
def receive_sensor_data(data: dict):
    """
    Receives the ESP32 sensor JSON over HTTP
    and saves it to the existing SQLite database.
    """

    required_fields = [
        "device_id",
        "indoor_temperature",
        "indoor_humidity",
        "motion",
        "ac_power",
        "ac_temperature",
    ]

    missing_fields = [
        field for field in required_fields
        if field not in data
    ]

    if missing_fields:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "Missing required fields",
                "fields": missing_fields,
            },
        )

    if data["device_id"] != DEVICE_ID:
        raise HTTPException(
            status_code=404,
            detail="Unknown device",
        )

    try:
        inserted_id = save_sensor_data(data)

    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    except Exception as exc:
        print(f"[HTTP SENSOR] Database error: {exc}")

        raise HTTPException(
            status_code=500,
            detail="Failed to store sensor data",
        )

    print(
        f"[HTTP SENSOR] Data stored successfully. "
        f"Database ID: {inserted_id}"
    )

    return {
        "status": "success",
        "message": "Sensor data stored",
        "id": inserted_id,
        "device_id": DEVICE_ID,
    }


# ============================================================
# LATEST SENSOR DATA
# ============================================================

@app.get("/api/sensor-data/latest")
def get_latest_sensor_data():
    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT *
            FROM sensor_data
            ORDER BY id DESC
            LIMIT 1
        """)

        row = cursor.fetchone()

    finally:
        conn.close()

    if row is None:
        return {
            "status": "no_data",
            "message": "No sensor data available yet",
        }

    result = dict(row)

    if result["motion"] is not None:
        result["motion"] = bool(result["motion"])

    if result["ac_power"] is not None:
        result["ac_power"] = bool(result["ac_power"])

    return result


# ============================================================
# SENSOR DATA HISTORY
# ============================================================

@app.get("/api/sensor-data")
def get_sensor_data(limit: int = 100):
    limit = min(max(limit, 1), 1000)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT *
            FROM sensor_data
            ORDER BY id DESC
            LIMIT ?
        """, (limit,))

        rows = cursor.fetchall()

    finally:
        conn.close()

    result = []

    for row in rows:
        item = dict(row)

        if item["motion"] is not None:
            item["motion"] = bool(item["motion"])

        if item["ac_power"] is not None:
            item["ac_power"] = bool(item["ac_power"])

        result.append(item)

    return {
        "count": len(result),
        "data": result,
    }


@app.get("/api/sensor-data/device/{device_id}")
def get_sensor_data_by_device(
    device_id: str,
    limit: int = 100,
):
    if device_id != DEVICE_ID:
        raise HTTPException(
            status_code=404,
            detail="Unknown device",
        )

    limit = min(max(limit, 1), 1000)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT *
            FROM sensor_data
            WHERE device_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (device_id, limit))

        rows = cursor.fetchall()

    finally:
        conn.close()

    result = []

    for row in rows:
        item = dict(row)

        if item["motion"] is not None:
            item["motion"] = bool(item["motion"])

        if item["ac_power"] is not None:
            item["ac_power"] = bool(item["ac_power"])

        result.append(item)

    return {
        "device_id": device_id,
        "count": len(result),
        "data": result,
    }


# ============================================================
# STATISTICS
# ============================================================

@app.get("/api/statistics")
def get_statistics():
    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_records,
                AVG(indoor_temperature) AS avg_indoor_temperature,
                MIN(indoor_temperature) AS min_indoor_temperature,
                MAX(indoor_temperature) AS max_indoor_temperature,
                AVG(indoor_humidity) AS avg_humidity,
                AVG(outdoor_temperature) AS avg_outdoor_temperature,
                SUM(motion) AS motion_count,
                SUM(ac_power) AS ac_on_count
            FROM sensor_data
        """)

        sensor_stats = cursor.fetchone()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_commands,
                SUM(CASE WHEN command = 'ON' THEN 1 ELSE 0 END)
                    AS on_commands,
                SUM(CASE WHEN command = 'OFF' THEN 1 ELSE 0 END)
                    AS off_commands,
                SUM(CASE WHEN command = 'TEMP_UP' THEN 1 ELSE 0 END)
                    AS temp_up_commands,
                SUM(CASE WHEN command = 'TEMP_DOWN' THEN 1 ELSE 0 END)
                    AS temp_down_commands
            FROM ac_commands
        """)

        command_stats = cursor.fetchone()

    finally:
        conn.close()

    return {
        "sensor_statistics": dict(sensor_stats) if sensor_stats else {},
        "command_statistics": dict(command_stats) if command_stats else {},
    }


# ============================================================
# WEATHER API
# ============================================================

@app.get("/api/weather")
def get_weather():
    temperature = get_outdoor_temperature()

    if temperature is None:
        raise HTTPException(
            status_code=503,
            detail="Unable to get outdoor temperature",
        )

    return {
        "location": "Baramati",
        "outdoor_temperature": temperature,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ============================================================
# CSV EXPORT
# ============================================================

@app.get("/api/export/csv")
def export_csv():
    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT
                id,
                device_id,
                indoor_temperature,
                indoor_humidity,
                outdoor_temperature,
                motion,
                ac_power,
                ac_temperature,
                timestamp
            FROM sensor_data
            ORDER BY id ASC
        """)

        rows = cursor.fetchall()

    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "id",
        "device_id",
        "indoor_temperature",
        "indoor_humidity",
        "outdoor_temperature",
        "motion",
        "ac_power",
        "ac_temperature",
        "timestamp",
    ])

    for row in rows:
        writer.writerow([
            row["id"],
            row["device_id"],
            row["indoor_temperature"],
            row["indoor_humidity"],
            row["outdoor_temperature"],
            row["motion"],
            row["ac_power"],
            row["ac_temperature"],
            row["timestamp"],
        ])

    output.seek(0)

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=sensor_data.csv"
        },
    )


# ============================================================
# RUN BACKEND
# ============================================================

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        reload=False,
    )