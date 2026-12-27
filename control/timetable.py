"""Validated explicit timetable config; example is never loaded implicitly."""
from __future__ import annotations
from datetime import date, datetime, time, timedelta
from pathlib import Path
import json, math, os
from zoneinfo import ZoneInfo
import pandas as pd
from pydantic import BaseModel, Field, model_validator
from ml.features import TZ

class Interval(BaseModel):
    start: time
    end: time
    @model_validator(mode='after')
    def valid(self):
        if self.start.tzinfo or self.end.tzinfo or self.start>=self.end:
            raise ValueError('Intervals must be local same-day start < end')
        return self

class Timetable(BaseModel):
    room_id: str
    source: str
    valid_from: date
    valid_until: date
    timezone: str=TZ
    weekly: dict[int,list[Interval]]
    holidays: list[date]=Field(default_factory=list)
    overrides: dict[date,list[Interval]]=Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if self.timezone!=TZ: raise ValueError('Only Asia/Kolkata is supported by trained models')
        if self.valid_until<self.valid_from or (self.valid_until-self.valid_from).days>366:
            raise ValueError('Timetable validity must be 0–366 days')
        if any(k not in range(7) for k in self.weekly): raise ValueError('Weekday must be 0..6 (Monday=0)')
        for slots in list(self.weekly.values())+list(self.overrides.values()):
            slots.sort(key=lambda x:x.start)
            if any(a.end>b.start for a,b in zip(slots,slots[1:])):
                raise ValueError('Overlapping lectures in timetable')
        if set(self.holidays)&set(self.overrides): raise ValueError('Holiday and override conflict')
        return self

    def context(self,ts):
        now=ts.tz_convert(TZ).to_pydatetime()
        today=now.date()
        if not self.valid_from<=today<=self.valid_until:
            return None
        active=False; next_min=None; holiday=today in self.holidays or not self.weekly.get(today.weekday()) and today not in self.overrides
        # Search full validity; no invented next lecture outside it.
        for n in range((self.valid_until-today).days+1):
            day=today+timedelta(days=n)
            if day in self.holidays: continue
            slots=self.overrides.get(day,self.weekly.get(day.weekday(),[]))
            for s in slots:
                start=datetime.combine(day,s.start,ZoneInfo(TZ)); end=datetime.combine(day,s.end,ZoneInfo(TZ))
                if start<=now<end: active=True
                if start>=now and next_min is None: next_min=math.ceil((start-now).total_seconds()/60)
            if next_min is not None and n>0: break
        # Null next lecture only means absence in configured validity. Require lookahead
        # coverage before declaring no near-term lecture.
        covers_horizon=datetime.combine(self.valid_until+timedelta(days=1),time.min,ZoneInfo(TZ))>=now+timedelta(minutes=60)
        return {'lecture_scheduled':active,'minutes_to_next_lecture':next_min,
                'is_holiday':bool(holiday and not active),'source':self.source,
                'next_60min_known':covers_horizon}

def configured(room_id):
    path=os.environ.get('CLIMATESENSE_TIMETABLE')
    if not path: return None
    d=Timetable.model_validate_json(Path(path).read_text())
    if d.room_id!=room_id: raise ValueError('Timetable room does not match device')
    return d
