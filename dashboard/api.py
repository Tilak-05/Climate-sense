"""Read-only dashboard data; historical and demo sources never mix."""
from __future__ import annotations

import csv
import json
import math
import sqlite3
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from control import timetable
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
NUMBERS = ('indoor_temperature', 'indoor_humidity', 'outdoor_temperature', 'ac_temperature',
           'manual_override_remaining_s')
FLAGS = ('motion', 'ac_power', 'ac_state_known')


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def reading(row):
    return {'timestamp': row['timestamp'],
            **{k: number(row.get(k)) for k in NUMBERS},
            **{k: None if number(row.get(k)) is None else bool(number(row.get(k))) for k in FLAGS},
            'ac_state_source': row.get('ac_state_source')}


def instant(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)


@lru_cache(maxsize=1)
def demo():
    # Fixed held-out scenario: only past observations; no labels or future target.
    with (ROOT / 'splits/test.csv').open(newline='', encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))[:256]
    current = rows[-1]
    history = [reading(dict(r, ac_state_known=1, ac_state_source='synthetic',
                            manual_override_remaining_s=0)) for r in rows[-61:]]
    schedule = {'lecture_scheduled': bool(int(current['lecture_scheduled'])),
                'minutes_to_next_lecture': int(current['minutes_to_next_lecture']),
                'is_holiday': bool(int(current['is_holiday'])), 'next_60min_known': True,
                'source': 'synthetic test timetable'}
    return history, schedule


@lru_cache(maxsize=1)
def metrics():
    result = {}
    try:
        m = json.loads((ROOT / 'reports/metrics.json').read_text())
        result = {'provenance': m['data_provenance'],
                  'forecast_live': m['forecast']['forecast_live']['test'],
                  'forecast_schedule': m['forecast']['forecast_schedule']['test'],
                  'fault_recall': m['fault']['test']['recall']}
        result['thermal'] = json.loads((ROOT / 'models/thermal_response.json').read_text())['evaluation']['test']
    except (OSError, KeyError, ValueError):
        pass
    return result


def make_router(database, device, connection_info):
    router = APIRouter(prefix='/api/dashboard', tags=['Dashboard'])

    @router.get('/snapshot')
    def snapshot(mode: Literal['live', 'demo'] = 'live'):
        now = datetime.now(timezone.utc)
        connection = connection_info()
        schedule, schedule_error = None, None
        if mode == 'demo':
            try:
                history, schedule = demo()
            except (OSError, ValueError, IndexError) as exc:
                raise HTTPException(503, 'Synthetic test dataset unavailable') from exc
            latest = history[-1]
            recent = list(reversed(history))
        else:
            try:
                with sqlite3.connect(database, timeout=10) as conn:
                    conn.row_factory = sqlite3.Row
                    records = conn.execute('''SELECT * FROM sensor_data WHERE device_id=?
                        AND julianday(timestamp) IS NOT NULL ORDER BY julianday(timestamp) DESC, id DESC LIMIT 60''',
                                           (device,)).fetchall()
                    recent = [reading(dict(r)) for r in records]
                    latest = recent[0] if recent else None
                    history = []
                    if latest:
                        start = (instant(latest['timestamp']) - timedelta(hours=3)).isoformat()
                        rows = conn.execute('''SELECT * FROM sensor_data WHERE device_id=?
                          AND julianday(timestamp)>=julianday(?) AND julianday(timestamp)<=julianday(?)
                          ORDER BY julianday(timestamp) DESC,id DESC LIMIT 3000''',
                                            (device, start, latest['timestamp'])).fetchall()
                        buckets = {}
                        for row in rows:
                            r = reading(dict(row))
                            key = int(instant(r['timestamp']).timestamp()) // 180
                            buckets.setdefault(key, r)
                        history = [buckets[k] for k in sorted(buckets)]
            except (sqlite3.Error, ValueError) as exc:
                raise HTTPException(503, 'Sensor database unavailable') from exc
            try:
                config = timetable.configured(device)
                if config is not None:
                    schedule = config.context(pd.Timestamp(now))
            except (ValueError, OSError):
                schedule_error = 'Invalid timetable configuration; check server configuration.'
        age = (now - instant(latest['timestamp'])).total_seconds() if latest and mode == 'live' else None
        fresh = age is not None and -5 <= age <= 30
        return {'mode': mode, 'device_id': device, 'server_time': now.isoformat(),
                'latest': latest, 'history': history, 'recent': recent, 'age_seconds': age,
                'fresh': fresh, 'schedule': schedule, 'schedule_error': schedule_error,
                'mqtt_connected': bool(connection['mqtt_connected']),
                'control_configured': bool(connection['control_configured']),
                'metrics': metrics(), 'physical_confirmation': False}
    return router
