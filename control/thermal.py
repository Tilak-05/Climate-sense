"""Empirical 15-minute thermal-response model for illustrative planning.

Fits bounded coefficients on chronological TRAIN data only. Rollouts are
observational scenario estimates, not identified causal AC effects.
"""
from __future__ import annotations
from pathlib import Path
import json
import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear
from ml.features import normalize_rows, TZ
ROOT=Path(__file__).resolve().parents[1]
FILE=ROOT/'models/thermal_response.json'
NAMES=['bias_c_per_min','exchange_per_min','daylight_gain_c_per_min',
       'occupancy_proxy_gain_c_per_min','cooling_per_min_per_c']
def daylight(ts):
    t=ts.tz_convert(TZ)
    return max(0.,float(np.sin(np.pi*((t.hour+t.minute/60)-6)/12)))
def vector(temp,outdoor,motion,ts,power,setpoint):
    return [1.,outdoor-temp,daylight(ts),float(motion),
            -float(power)*min(6.,max(0.,temp-setpoint))]
def blocks(split):
    d=normalize_rows(pd.read_csv(ROOT/'splits'/f'{split}.csv'))
    features=[]; targets=[]; actual=[]; current=[]; times=[]
    # 15-minute non-overlapping intervals, observations at both endpoints.
    # Label known injected faults only to exclude unhealthy calibration windows.
    for i in range(20,len(d)-5,5):
        w=d.iloc[i:i+6]; start=w.iloc[0]
        outside=d.outdoor_temperature.iloc[i-20] # causal archive lag
        if (w.indoor_temperature.isna().any() or not np.isfinite(outside)
            or not w.motion.notna().all() or not w.ac_power.notna().all()
            or not w.ac_temperature.notna().all() or w.ac_power.nunique()!=1
            or w.ac_temperature.nunique()!=1 or not w.fault_label.eq(0).all()):
            continue
        t=float(start.indoor_temperature); y=float(w.indoor_temperature.iloc[-1])
        features.append(vector(t,float(outside),start.motion,w.index[0],start.ac_power,start.ac_temperature))
        targets.append((y-t)/15); actual.append(y); current.append(t); times.append(w.index[0])
    return np.asarray(features),np.asarray(targets),np.asarray(current),np.asarray(actual),times

def fit():
    x,y,*_=blocks('train')
    # Coefficients constrain physical signs; small regularizer to reduce instability.
    out=lsq_linear(np.vstack([x,np.eye(len(NAMES))*.05]),np.r_[y,np.zeros(len(NAMES))],
                  bounds=([-0.08,0,0,0,0],[.08,.03,.08,.08,.1]))
    if not out.success: raise RuntimeError('Thermal fit failed')
    c=out.x; metrics={}
    for split in ('train','validation','test'):
        xx,_,cur,actual,_=blocks(split); pred=cur+15*(xx@c)
        metrics[split]={'windows':len(cur),'mae_c':float(np.mean(abs(pred-actual))),
                        'persistence_mae_c':float(np.mean(abs(cur-actual))),
                        'rmse_c':float(np.sqrt(np.mean((pred-actual)**2)))}
    data={'coefficients':dict(zip(NAMES,[float(a) for a in c])),
          'fit_interval_min':15,'training_source':'synthetic_train_only',
          'evaluation':metrics,'status':'experimental_not_calibrated_on_real_room',
          'limitations':'Observed stable-control healthy synthetic windows only; no causal identification, no real HVAC calibration. Archive temperature lagged one hour.'}
    FILE.write_text(json.dumps(data,indent=2))
    return data
def load():
    d=json.loads(FILE.read_text())
    if d.get('training_source')!='synthetic_train_only' or set(d.get('coefficients',{}))!=set(NAMES):
        raise ValueError('Invalid thermal response artifact')
    if not all(np.isfinite(d['coefficients'][k]) for k in NAMES):
        raise ValueError('Non-finite thermal response coefficients')
    return d

def rollout(profile,*,temp,outdoor,motion,ts,minutes,on_after,setpoint):
    """3-minute (or final partial) Euler steps with 15-minute-fitted rates.
    on_after=None represents OFF throughout, otherwise enabled from that time.
    """
    c=np.asarray([profile['coefficients'][k] for k in NAMES])
    cur=float(temp); t=0; points=[{'minute':0,'temperature_c':round(cur,3)}]
    while t<minutes-1e-8:
        dt=min(3.,minutes-t)
        if on_after is not None and t<on_after<t+dt: dt=on_after-t
        power=on_after is not None and t>=on_after-1e-8
        v=vector(cur,outdoor,motion,ts+pd.Timedelta(minutes=t),power,setpoint)
        cur+=dt*float(np.dot(v,c)); t+=dt
        points.append({'minute':round(t,3),'temperature_c':round(cur,3)})
    return points
if __name__=='__main__': print(json.dumps(fit(),indent=2))
