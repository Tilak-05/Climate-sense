"""Read-only ML endpoints. Never publishes an MQTT message or writes a command."""
from __future__ import annotations
from datetime import datetime, timezone
import json
import sqlite3
from typing import Optional
import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, AwareDatetime
from ml.features import normalize_rows
from ml.predict import infer_grid, ROOT

class Reading(BaseModel):
    timestamp: AwareDatetime
    indoor_temperature: Optional[float]=None
    indoor_humidity: Optional[float]=None
    outdoor_temperature: Optional[float]=None
    motion: Optional[bool]=None
    ac_power: Optional[bool]=None
    ac_temperature: Optional[float]=None
    ac_state_known: Optional[bool]=None
    ac_state_source: Optional[str]=None
    manual_override_remaining_s: Optional[int]=Field(default=None,ge=0,le=1200)

class Schedule(BaseModel):
    lecture_scheduled: bool
    minutes_to_next_lecture: Optional[int]=Field(default=None,ge=0)
    is_holiday: bool

class PredictionRequest(BaseModel):
    history: list[Reading]=Field(min_length=1,max_length=5000)
    schedule: Optional[Schedule]=None
    explain: bool=False

def make_router(database, device_id):
    router=APIRouter(prefix='/api/ml',tags=['ClimateSense ML'])
    @router.get('/status')
    def status():
        try:
            metrics=json.loads((ROOT/'reports/metrics.json').read_text())
        except FileNotFoundError:
            raise HTTPException(503,'Run python -m ml.train first.')
        return {'mode':'advisory_only','metrics':metrics}

    def run(frame,schedule,explain):
        try:
            grid=normalize_rows(frame,live=True)
            return infer_grid(grid,schedule=schedule,explain_predictions=explain)
        except FileNotFoundError:
            raise HTTPException(503,'Run python -m ml.train first.')
        except ValueError as exc:
            raise HTTPException(422,str(exc))

    @router.post('/predict')
    def predict(request:PredictionRequest):
        """Offline/historical inference using caller-supplied telemetry and optional timetable."""
        frame=pd.DataFrame([r.model_dump() for r in request.history])
        times=pd.to_datetime(frame.timestamp,utc=True)
        if (times.max()-times.min())>pd.Timedelta(hours=24):
            raise HTTPException(422,'Send at most 24 hours of history.')
        schedule=None if request.schedule is None else request.schedule.model_dump()
        return run(frame,schedule,request.explain)

    @router.get('/latest')
    def latest(lecture_scheduled:Optional[bool]=None, minutes_to_next_lecture:Optional[int]=None,
               is_holiday:Optional[bool]=None, explain:bool=False):
        """Latest completed 3-minute bucket from existing SQLite telemetry; no data writes."""
        if minutes_to_next_lecture is not None and minutes_to_next_lecture<0:
            raise HTTPException(422,'minutes_to_next_lecture must be nonnegative')
        schedule=None
        if any(v is not None for v in [lecture_scheduled,minutes_to_next_lecture,is_holiday]):
            if lecture_scheduled is None or is_holiday is None:
                raise HTTPException(422,'Provide lecture_scheduled and is_holiday together; omit minutes if no next lecture is known.')
            schedule={'lecture_scheduled':lecture_scheduled,'minutes_to_next_lecture':minutes_to_next_lecture,'is_holiday':is_holiday}
        now=pd.Timestamp(datetime.now(timezone.utc))
        end=now.floor('3min')
        start=end-pd.Timedelta(hours=3)
        try:
            with sqlite3.connect(database) as conn:
                frame=pd.read_sql_query('''SELECT * FROM sensor_data
                  WHERE device_id=? AND julianday(timestamp)>=julianday(?) AND julianday(timestamp)<=julianday(?)
                  ORDER BY julianday(timestamp), id''',conn,params=(device_id,start.isoformat(),end.isoformat()))
        except (sqlite3.Error,pd.errors.DatabaseError):
            raise HTTPException(503,'Sensor database unavailable')
        if not frame.empty:
            frame=frame.loc[pd.to_datetime(frame.timestamp,format='mixed',utc=True).le(end)]
        if frame.empty or now-pd.to_datetime(frame.timestamp,format='mixed',utc=True).max()>pd.Timedelta(minutes=6):
            raise HTTPException(409,'No recent completed sensor bucket. Connect the ESP32 and collect fresh history.')
        return run(frame,schedule,explain)
    return router
