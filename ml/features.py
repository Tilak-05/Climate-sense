"""Identical point-in-time feature construction for offline and live rows."""
from __future__ import annotations
import numpy as np
import pandas as pd

STEP = '3min'
TZ = 'Asia/Kolkata'
SENSORS = ['indoor_temperature', 'indoor_humidity', 'outdoor_temperature',
           'motion', 'ac_power', 'ac_temperature']
SCHEDULE = ['lecture_scheduled', 'minutes_to_next_lecture', 'is_holiday']
TARGET = 'target_indoor_temp_60min'
BOUNDS = {
    'indoor_temperature': (-10, 65), 'indoor_humidity': (0, 100),
    'outdoor_temperature': (-20, 60), 'motion': (0, 1),
    'ac_power': (0, 1), 'ac_temperature': (17, 32),
}
CURRENT = ['indoor_temperature', 'indoor_humidity', 'motion', 'ac_power', 'ac_temperature']

def normalize_rows(raw: pd.DataFrame, *, live: bool = False) -> pd.DataFrame:
    """One room; one 3-minute point per row. Live buckets end at their timestamp.
    Select last observation row in each bucket, never an observation after its end.
    Preserve gaps; do not interpolate, backfill or synthesize telemetry.
    """
    d = raw.copy()
    if d.empty:
        raise ValueError('No sensor rows')
    if 'device_id' in d and d.device_id.nunique(dropna=False) != 1:
        raise ValueError('Process a single room at a time')
    d['timestamp'] = pd.to_datetime(d.timestamp, format='mixed', utc=True, errors='raise')
    d = d.sort_values('timestamp', kind='stable')
    if live:
        d['timestamp'] = d.timestamp.dt.ceil(STEP)
        d = d.drop_duplicates('timestamp', keep='last')
    elif d.timestamp.duplicated().any():
        raise ValueError('Duplicate dataset timestamps; investigate before training')
    d = d.set_index('timestamp')
    if not (d.index == d.index.floor(STEP)).all():
        raise ValueError('Dataset must be on a 3-minute grid')
    d = d.reindex(pd.date_range(d.index.min(), d.index.max(), freq=STEP, name='timestamp'))
    for name, (lo, hi) in BOUNDS.items():
        v = pd.to_numeric(d[name], errors='coerce') if name in d else pd.Series(np.nan, index=d.index)
        valid = v.between(lo, hi)
        if name in ('motion', 'ac_power'):
            valid &= v.isin([0,1])
        d[name] = v.where(valid).astype(float)
    # Legacy datasets have no knowledge flag; new ESP32 explicitly reports
    # false before any remote/IR state is tracked. Never learn or infer from
    # its startup placeholder power/setpoint.
    if 'ac_state_known' in d:
        unknown=pd.to_numeric(d['ac_state_known'],errors='coerce').eq(0)
        d.loc[unknown,['ac_power','ac_temperature']]=np.nan
    return d

def make_features(d: pd.DataFrame) -> pd.DataFrame:
    x = pd.DataFrame(index=d.index)
    for col in CURRENT:
        x[col] = d[col]
    # Archive weather at t can be interpolated using the next hour. Lag 60 min
    # so both endpoints of any historical interpolation are at or before t.
    # Operational weather is the similarly lagged, recorded backend reading.
    x['outdoor_temperature_lag_60'] = d.outdoor_temperature.shift(20)
    x['indoor_outdoor_gap_lagged'] = d.indoor_temperature - x.outdoor_temperature_lag_60
    x['indoor_setpoint_gap'] = d.indoor_temperature - d.ac_temperature
    for col, prefix in [('indoor_temperature','temp'), ('indoor_humidity','humidity')]:
        for n in [1, 5, 10, 20]:
            x[f'{prefix}_lag_{n*3}'] = d[col].shift(n)
        for n in [5, 10, 20]:
            s = d[col].rolling(n, min_periods=max(3,n//2))
            x[f'{prefix}_mean_{n*3}'] = s.mean()
            x[f'{prefix}_std_{n*3}'] = s.std(ddof=0)
            x[f'{prefix}_range_{n*3}'] = s.max() - s.min()
        x[f'{prefix}_change_15'] = d[col] - d[col].shift(5)
        x[f'{prefix}_change_30'] = d[col] - d[col].shift(10)
    for n in [5, 10, 20]:
        for col in ['motion','ac_power']:
            x[f'{col}_fraction_{n*3}'] = d[col].rolling(n, min_periods=max(3,n//2)).mean()
    # Fraction of recent samples present provides missingness context.
    x['dht_coverage_60'] = d.indoor_temperature.notna().rolling(20,min_periods=1).sum()/20
    local = d.index.tz_convert(TZ)
    minute = local.hour*60+local.minute
    x['hour_sin'] = np.sin(2*np.pi*minute/1440)
    x['hour_cos'] = np.cos(2*np.pi*minute/1440)
    x['weekday_sin'] = np.sin(2*np.pi*local.dayofweek/7)
    x['weekday_cos'] = np.cos(2*np.pi*local.dayofweek/7)
    for col in SCHEDULE:
        v = pd.to_numeric(d[col],errors='coerce') if col in d else pd.Series(np.nan,index=d.index)
        if col == 'minutes_to_next_lecture':
            # Missing means no further lecture known; explicit sentinel.
            v = v.clip(0,1440).fillna(1440)
        else:
            v = v.where(v.isin([0,1]))
        x[col] = v
    return x.replace([np.inf,-np.inf],np.nan)

def feature_groups(x):
    core = [c for c in x if c not in SCHEDULE]
    return {'forecast_live':core, 'forecast_schedule':core+SCHEDULE,
            'fault':[c for c in core if c not in ['hour_sin','hour_cos','weekday_sin','weekday_cos']]}

def eligible(d):
    # Avoid pretending to predict when today's sensor/state values are absent.
    # Missing historical features may be imputed by the training-only pipeline.
    return d[CURRENT].notna().all(axis=1)
