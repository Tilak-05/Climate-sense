"""Read-only control planning endpoints. No MQTT imports or command dispatch."""
from __future__ import annotations
from datetime import datetime, timezone
import sqlite3
from typing import Optional
import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, AwareDatetime
from ml.features import normalize_rows
from ml.api import Reading, Schedule
from control import timetable
from control.engine import decide, POLICY
from control.thermal import load

class WeatherForecast(BaseModel):
    issued_at: AwareDatetime
    next_hour_mean_c: float=Field(ge=-20,le=60)

class PlanRequest(BaseModel):
    history: list[Reading]=Field(min_length=1,max_length=5000)
    schedule: Optional[Schedule]=None
    # Caller asserts full 60m schedule knowledge; explicit schedule still allows
    # preconditioning but no OFF if next-hour coverage is not asserted.
    next_60min_known: bool=False
    vacancy_confirmed: bool=False
    manual_override: bool=False
    weather_forecast: Optional[WeatherForecast]=None
    comfort_target_c: int=Field(default=24,ge=23,le=27)
    explain: bool=False

def context(explicit,known,room,ts):
    if explicit is not None:
        return {**explicit,'source':'caller_supplied_schedule','next_60min_known':known}
    config=timetable.configured(room)
    return None if config is None else config.context(ts)

def history_from_db(db,device):
    now=pd.Timestamp(datetime.now(timezone.utc)); end=now.floor('3min'); start=end-pd.Timedelta(hours=3)
    try:
        with sqlite3.connect(db) as conn:
            frame=pd.read_sql_query('''SELECT * FROM sensor_data
                 WHERE device_id=? AND julianday(timestamp)>=julianday(?) AND julianday(timestamp)<=julianday(?)
                 ORDER BY julianday(timestamp), id''',conn,params=(device,start.isoformat(),end.isoformat()))
            columns={r[1] for r in conn.execute('PRAGMA table_info(ac_commands)')}
            # For legacy DBs read created_at; count even unsuccessful requests
            # to respect human intention. Missing schema is a blocker.
            if 'timestamp' in columns and 'created_at' in columns:
                expr='COALESCE(timestamp, created_at)'
            elif 'timestamp' in columns: expr='timestamp'
            elif 'created_at' in columns: expr='created_at'
            else: raise sqlite3.OperationalError('No command history timestamp')
            held=bool(conn.execute(f'''SELECT 1 FROM ac_commands WHERE device_id=?
                 AND julianday({expr})>=julianday(?) AND julianday({expr})<=julianday(?) LIMIT 1''',
                (device,(now-pd.Timedelta(minutes=POLICY['manual_hold_minutes'])).isoformat(),now.isoformat())).fetchone())
    except (sqlite3.Error,pd.errors.DatabaseError) as exc:
        raise HTTPException(503,'Sensor or manual command history unavailable.') from exc
    if not frame.empty:
        times=pd.to_datetime(frame.timestamp,format='mixed',utc=True)
        frame=frame.loc[times.le(end)]
    if frame.empty or now-pd.to_datetime(frame.timestamp,format='mixed',utc=True).max()>pd.Timedelta(minutes=6):
        raise HTTPException(409,'Stale telemetry: collect fresh readings before a decision.')
    if 'manual_override_remaining_s' in frame:
        # Firmware's physical-remote/local-serial hold is measured on-device.
        # Compare each last reported countdown against the age of its observation.
        ages=(now-pd.to_datetime(frame.timestamp,format='mixed',utc=True)).dt.total_seconds()
        remaining=pd.to_numeric(frame.manual_override_remaining_s,errors='coerce')
        held=held or bool((remaining>ages).any())
    return frame,held

def make_router(db,device):
    router=APIRouter(prefix='/api/control',tags=['Predictive pre-conditioning'])
    @router.get('/status')
    def status():
        try:
            cal=load(); config=timetable.configured(device)
        except (ValueError,FileNotFoundError,OSError) as exc:
            raise HTTPException(503,str(exc)) from exc
        return {'mode':'advisory_only','automatic_actuation':False,'policy':POLICY,'thermal_response':cal,
                'timetable_configured':config is not None,
                'timetable_source':None if config is None else config.source}

    def run(frame,explicit,known,vacancy,override,weather,comfort,explain,source,held=False):
        try:
            grid=normalize_rows(frame,live=True)
            schedule=context(explicit,known,device,grid.index[-1])
            if 'manual_override_remaining_s' in grid:
                remaining=pd.to_numeric(grid.manual_override_remaining_s,errors='coerce').iloc[-1]
                held=held or bool(pd.notna(remaining) and remaining>0)
            return decide(grid,schedule=schedule,vacancy_confirmed=vacancy,manual_override=override,
                          recent_manual_command=held,history_source=source,weather=weather,
                          comfort_target=comfort,explain=explain)
        except FileNotFoundError as exc: raise HTTPException(503,'Missing trained artifacts or timetable configuration') from exc
        except (ValueError, OSError) as exc: raise HTTPException(422,str(exc)) from exc

    @router.post('/plan')
    def plan(req:PlanRequest):
        frame=pd.DataFrame([r.model_dump() for r in req.history])
        times=pd.to_datetime(frame.timestamp,utc=True)
        if times.max()-times.min()>pd.Timedelta(hours=24):
            raise HTTPException(422,'Send at most 24 hours of telemetry.')
        return run(frame,None if req.schedule is None else req.schedule.model_dump(),
                   req.next_60min_known,req.vacancy_confirmed,req.manual_override,
                   None if req.weather_forecast is None else req.weather_forecast.model_dump(),
                   req.comfort_target_c,req.explain,'submitted_history')

    @router.get('/latest')
    def latest(lecture_scheduled:Optional[bool]=None,minutes_to_next_lecture:Optional[int]=None,
               is_holiday:Optional[bool]=None,next_60min_known:bool=False,vacancy_confirmed:bool=False,
               manual_override:bool=False,comfort_target_c:int=24,explain:bool=False):
        explicit=None
        if any(v is not None for v in (lecture_scheduled,minutes_to_next_lecture,is_holiday)):
            if lecture_scheduled is None or is_holiday is None:
                raise HTTPException(422,'Specify lecture_scheduled and is_holiday together.')
            if minutes_to_next_lecture is not None and minutes_to_next_lecture<0:
                raise HTTPException(422,'Minutes to next lecture must be nonnegative.')
            explicit={'lecture_scheduled':lecture_scheduled,'minutes_to_next_lecture':minutes_to_next_lecture,
                      'is_holiday':is_holiday}
        frame,held=history_from_db(db,device)
        return run(frame,explicit,next_60min_known,vacancy_confirmed,manual_override,
                   None,comfort_target_c,explain,'sqlite_latest',held)
    return router
