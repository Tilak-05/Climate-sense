#!/usr/bin/env python3
"""ClimateSense reproducible hybrid historical-weather/synthetic IoT simulator."""
from pathlib import Path
import argparse
import json
import sys
import pandas as pd
import numpy as np
import requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

CONFIG = {
    # Dataset identity and sampling.
    "seed": 20261104, "start": "2026-11-04", "end": "2026-12-07",
    "timezone": "Asia/Kolkata", "step_min": 3, "capacity": 60,
    "latitude": 18.15, "longitude": 74.58, "device_id": "room_01",
    "url": "https://archive-api.open-meteo.com/v1/archive",
    "http_timeout_s": 45,
    # Illustrative college calendar, NOT a verified official holiday list.
    "holidays": ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-24"],
    # Half-open planned classes (start inclusive, end exclusive), Monday=0.
    "timetable": {
        0: [("09:00","10:00"),("10:00","11:00"),("11:15","12:15"),("13:15","14:15"),("14:15","15:15"),("15:30","16:30")],
        1: [("09:00","10:30"),("10:45","12:15"),("13:15","14:45"),("15:00","16:30")],
        2: [("09:00","10:00"),("10:00","11:00"),("11:15","12:15"),("13:15","14:15"),("14:30","16:00")],
        3: [("09:00","10:30"),("10:45","12:15"),("13:15","14:45"),("15:00","17:00")],
        4: [("09:00","10:00"),("10:00","11:00"),("11:15","12:15"),("13:15","14:45"),("15:00","16:30")],
        5: [("09:00","10:00"),("10:15","11:15"),("11:30","12:30"),("13:30","14:30")],
        6: [],
    },
    # Occupancy: proportions, cancellation probability, arrival/exit windows (min).
    "attendance_fraction": (0.55, 0.90), "saturday_factor": (0.65, 0.85),
    "before_holiday_factor": (0.72, 0.88), "cancel_probability": 0.065,
    "late_fraction": 0.22, "early_exit_fraction": 0.12,
    "late_arrival_min": 15, "early_exit_min": 12, "attendance_record_min": 15,
    "unscheduled_daily_probability": 0.32, "unscheduled_people": (3, 16),
    "unscheduled_duration_min": (15, 45), "unscheduled_hours": (8, 18),
    # PIR detection per 3-minute interval, motion hold; stationary students can be missed.
    "pir_active_probability": 0.85, "pir_still_probability": 0.30,
    "pir_empty_probability": 0.004, "pir_hold_min": 6,
    "pir_active_ramp_min": 12,
    # Lumped thermal model: effective heat capacity and aggregate gains.
    "thermal_tau_min": 180.0,  # 3 h envelope time constant
    "occupant_gain_c_per_person_min": 0.00085,  # 60 people => 3.06 C/h
    "solar_gain_c_per_wm2_min": 0.000032,  # effective gain, not incident power
    "cooling_max_c_per_min": 0.165,  # effective full-load cooling rate
    "cooling_ramp_c": 5.0,  # proportional approach to setpoint
    "cooling_reference_outdoor_c": 30.0,
    "cooling_derate_per_c": 0.018,
    "cooling_derate_floor": 0.50,
    "initial_indoor_offset_c": 1.0,
    # RH is a simplified moisture proxy (percentage points, not a mass balance).
    "humidity_tau_min": 230.0,
    "occupant_rh_gain_per_person_min": 0.0018,
    "ac_rh_removal_per_min": 0.20,
    "initial_rh_offset": 0.0,
    "latent_rh_limits": (18.0, 95.0),
    # Current human operation, not predictive control.
    "hot_threshold_c": (27.0, 30.5), "human_delay_min": (6, 24),
    "normal_off_delay_min": (0, 18), "forget_off_probability": 0.23,
    "forgotten_off_delay_min": (30, 105),
    "precool_probability": 0.30, "precool_min": (15, 45),
    "setpoint_range_c": (18, 27), "initial_setpoint_c": 24,
    "min_on_min": 6, "min_off_min": 6, "cleanup_hour": 20,
    "manual_setpoint_change_probability_per_step": 0.006,
    # Power estimate: one AC, effective input kW, not measured electricity.
    "rated_power_kw": 1.65, "fan_power_fraction": 0.07,
    "load_power_fraction": 0.93,
    # DHT22: 0.1 resolution, bounded combined error; slow random walk drift.
    "temp_noise_sd": 0.12, "rh_noise_sd": 0.55,
    "temp_drift_step_sd": 0.007, "rh_drift_step_sd": 0.025,
    "temp_drift_limit": 0.20, "rh_drift_limit": 0.65,
    "temp_error_limit": 0.45, "rh_error_limit": 1.8,
    "dht_missing_probability": 0.01,
    "wifi_outage_count": 5, "wifi_outage_min": (9, 24),
    # Labelled fault intervals. These dates and durations are synthetic.
    "faults": [
        ("2026-11-05 10:00", "2026-11-05 14:15", "weak_cooling"),
        ("2026-11-07 10:15", "2026-11-07 11:15", "door_window_open"),
        ("2026-11-12 11:00", "2026-11-12 15:00", "clogged_filter"),
        ("2026-11-13 13:15", "2026-11-13 14:45", "stuck_sensor"),
        ("2026-11-16 09:15", "2026-11-16 16:30", "weak_cooling"),
        ("2026-11-21 09:00", "2026-11-21 12:30", "clogged_filter"),
        ("2026-11-27 13:15", "2026-11-27 15:15", "door_window_open"),
        ("2026-12-04 10:00", "2026-12-04 12:15", "stuck_sensor"),
    ],
    "weak_cooling_factor": 0.30, "clogged_filter_factor": 0.58,
    "clogged_filter_dehumidification_factor": 0.65,
    "door_exchange_multiplier": 4.0,
    # Time-based evaluation; purge horizon-crossing targets in exported splits.
    "horizon_min": 60, "train_end": "2026-11-25", "validation_end": "2026-12-01",
    "sample_days": ["2026-11-06", "2026-11-16", "2026-12-04"],
    "max_sensor_temp_step_c": 1.5,
}
C = CONFIG
WEATHER_FIELDS = ["temperature_2m", "relative_humidity_2m", "shortwave_radiation"]
COLUMNS = """timestamp date time day_of_week is_holiday device_id lecture_scheduled
minutes_to_next_lecture attendance_count true_occupancy_count motion outdoor_temperature
outdoor_humidity solar_radiation indoor_temperature indoor_humidity ac_power
ac_temperature ac_runtime_min estimated_energy_kwh manual_override fault_label
fault_type target_indoor_temp_60min""".split()
GROUND_TRUTH = ["true_occupancy_count", "fault_label", "fault_type"]
# Non-input target and ground truth are explicitly removed in modeling examples.
MODEL_EXCLUDE = GROUND_TRUTH + ["target_indoor_temp_60min"]


def local(value):
    return pd.Timestamp(value, tz=C["timezone"])


def weather(timestamps, out, refresh=False):
    """Strict cache validation. No fabricated weather, gap filling or extrapolation."""
    extra = (pd.Timestamp(C["end"]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    cache = out / (f"weather_hourly_{C['latitude']}_{C['longitude']}_"
                   f"{C['start']}_{extra}.csv")
    expected = pd.date_range(local(C["start"]), local(extra)+pd.Timedelta(hours=23),
                             freq="h")
    try:
        if cache.exists() and not refresh:
            raw = pd.read_csv(cache)
            ix = pd.DatetimeIndex(pd.to_datetime(raw.pop("timestamp"), utc=True)).tz_convert(C["timezone"])
            print(f"Using validated hourly cache: {cache.name}")
        else:
            params = dict(latitude=C["latitude"], longitude=C["longitude"],
                          start_date=C["start"], end_date=extra,
                          hourly=",".join(WEATHER_FIELDS), timezone=C["timezone"])
            response = requests.get(C["url"], params=params, timeout=C["http_timeout_s"])
            response.raise_for_status()
            payload = response.json()
            if payload.get("utc_offset_seconds") != 19800 or payload.get("timezone") != C["timezone"]:
                raise ValueError("Unexpected timezone in archive response")
            hourly = payload["hourly"]
            ix = pd.DatetimeIndex(pd.to_datetime(hourly["time"])).tz_localize(C["timezone"])
            raw = pd.DataFrame({k: hourly[k] for k in WEATHER_FIELDS})
        if not ix.equals(expected):
            raise ValueError("Hourly weather timestamps incomplete, duplicated or mismatched")
        raw = raw[WEATHER_FIELDS].apply(pd.to_numeric, errors="raise")
        if not np.isfinite(raw.to_numpy()).all():
            raise ValueError("Missing or non-finite weather values")
        for k, lo, hi in [(WEATHER_FIELDS[0], -20, 60), (WEATHER_FIELDS[1], 0, 100), (WEATHER_FIELDS[2], 0, 1500)]:
            if not raw[k].between(lo, hi).all():
                raise ValueError(f"Invalid weather values: {k}")
        raw.index = ix
        raw.index.name = "timestamp"
        if not cache.exists() or refresh:
            raw.to_csv(cache)
            print(f"Downloaded historical weather: {cache.name} ({len(raw)} hours)")
        interpolated = raw.reindex(raw.index.union(timestamps)).interpolate(method="time").loc[timestamps]
        if interpolated.isna().any().any():
            raise ValueError("Weather interpolation incomplete")
        return interpolated, cache
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
        raise RuntimeError(f"Historical weather unavailable or invalid: {exc}. STOP: no synthetic weather fallback.") from exc


def minute_of_day(s):
    h, m = map(int, s.split(":"))
    return h * 60 + m


def random_steps(rng, bounds):
    dt = C["step_min"]
    return int(rng.integers(int(np.ceil(bounds[0]/dt)), int(np.floor(bounds[1]/dt))+1))


def schedule(ts, rng):
    dt = C["step_min"]; n = len(ts); cap = C["capacity"]
    planned = np.zeros(n, dtype=np.int8)
    attendance = np.zeros(n, dtype=int)
    actual = np.zeros(n, dtype=int)
    holiday = np.zeros(n, dtype=np.int8)
    precool = np.zeros(n, dtype=bool)
    active_movement = np.zeros(n, dtype=bool)
    starts = []
    cancelled = 0; total = 0; unscheduled = 0
    for d in ts.normalize().unique():
        first = ts.get_loc(d)
        last = first + 1440 // dt
        closed = d.dayofweek == 6 or str(d.date()) in C["holidays"]
        holiday[first:last] = int(closed)
        if closed:
            continue
        before_holiday = str((d + pd.Timedelta(days=1)).date()) in C["holidays"]
        active_starts = []
        for a, b in C["timetable"][d.dayofweek]:
            a_min, b_min = minute_of_day(a), minute_of_day(b)
            assert 540 <= a_min < b_min <= 1020 and a_min % dt == b_min % dt == 0
            i, j = first+a_min//dt, first+b_min//dt
            assert not planned[i:j].any(), "Timetable overlaps"
            planned[i:j] = 1; starts.append(i); total += 1
            if rng.random() < C["cancel_probability"]:
                cancelled += 1
                continue
            active_starts.append(i)
            fraction = rng.uniform(*C["attendance_fraction"])
            if d.dayofweek == 5:
                fraction *= rng.uniform(*C["saturday_factor"])
            if before_holiday:
                fraction *= rng.uniform(*C["before_holiday_factor"])
            count = int(np.clip(round(cap*fraction), 1, cap))
            # Per-person arrivals and exits create gradual changes, no occupancy double counting.
            late = rng.random(count) < C["late_fraction"]
            early = rng.random(count) < C["early_exit_fraction"]
            arrival = np.where(late, rng.integers(1, C["late_arrival_min"]//dt+1, count), 0)
            exit_before = np.where(early, rng.integers(1, C["early_exit_min"]//dt+1, count), 0)
            for start, exit_ in zip(arrival, exit_before):
                actual[i+start:j-exit_] += 1
            record = i + C["attendance_record_min"]//dt
            if record < j:
                attendance[record] = actual[record]
            ramp = C["pir_active_ramp_min"]//dt
            active_movement[i:min(j,i+ramp)] = True
            active_movement[max(i,j-ramp):j] = True
        if active_starts and rng.random() < C["precool_probability"]:
            a = active_starts[0]
            precool[max(first,a-random_steps(rng,C["precool_min"])):a] = True
        if rng.random() < C["unscheduled_daily_probability"]:
            duration = random_steps(rng, C["unscheduled_duration_min"])
            lo, hi = C["unscheduled_hours"]
            candidates = [i for i in range(first+lo*60//dt, first+hi*60//dt-duration+1)
                          if not planned[i:i+duration].any() and not precool[i:i+duration].any()]
            if candidates:
                i = int(rng.choice(candidates)); j = i+duration
                actual[i:j] = rng.integers(C["unscheduled_people"][0], C["unscheduled_people"][1]+1)
                active_movement[i:j] = True; unscheduled += 1
    starts = np.array(sorted(starts), dtype=int)
    pos = np.searchsorted(starts, np.arange(n), side="left")
    minutes = np.full(n, np.nan)
    valid = pos < len(starts)
    minutes[valid] = (starts[pos[valid]]-np.arange(n)[valid])*dt
    return holiday, planned, minutes, attendance, actual, precool, active_movement, (total,cancelled,unscheduled)


def simulate(ts, w):
    rng = np.random.default_rng(C["seed"])
    n, dt = len(ts), C["step_min"]
    holiday, planned, next_lecture, attendance, occ, precool, movement, schedule_stats = schedule(ts,rng)
    outdoor, outdoor_rh, solar = w.to_numpy().T
    fault = np.full(n, "none", dtype=object)
    for a,b,kind in C["faults"]:
        mask = (ts>=local(a)) & (ts<local(b))
        assert mask.any() and np.all(fault[mask]=="none"), "Invalid/overlapping fault"
        fault[mask] = kind
    power = np.zeros(n,dtype=int); setpoint = np.zeros(n,dtype=int)
    runtime = np.zeros(n,dtype=int); energy = np.zeros(n); override = np.zeros(n,dtype=int)
    t = np.zeros(n); rh = np.zeros(n); motion = np.zeros(n,dtype=int)
    # Deterministic latent physics; only observation and human actions are noisy.
    t[0] = outdoor[0]+C["initial_indoor_offset_c"]
    rh[0] = np.clip(outdoor_rh[0]+C["initial_rh_offset"], *C["latent_rh_limits"])
    state=False; sp=C["initial_setpoint_c"]; last_change=-C["min_off_min"]//dt
    occupied_since = None; empty_since = 0; hold_until = -1
    threshold = 29.; delay = 0; off_delay = 0
    cool = np.zeros(n); passive = np.zeros(n)
    p_lo,p_hi=C["setpoint_range_c"]
    for i in range(n):
        occupied = occ[i]>0
        if occupied and (i==0 or occ[i-1]==0):
            occupied_since=i; threshold=rng.uniform(*C["hot_threshold_c"])
            delay=random_steps(rng,C["human_delay_min"])
        if not occupied and (i==0 or occ[i-1]>0):
            empty_since=i
            delay_range=C["forgotten_off_delay_min"] if rng.random()<C["forget_off_probability"] else C["normal_off_delay_min"]
            off_delay=random_steps(rng,delay_range)
        desired=state
        if not state and (precool[i] or (occupied and i-occupied_since>=delay and t[i]>=threshold)):
            desired=True
        elif state and not occupied and not precool[i] and (i-empty_since>=off_delay or ts[i].hour>=C["cleanup_hour"]):
            desired=False
        min_duration=C["min_on_min"] if state else C["min_off_min"]
        if desired != state and (i-last_change)*dt>=min_duration:
            state=desired; last_change=i; override[i]=1
            if state: sp=int(rng.integers(p_lo,p_hi+1))
        elif state and occupied and rng.random()<C["manual_setpoint_change_probability_per_step"]:
            new=int(np.clip(sp+rng.choice([-1,1]),p_lo,p_hi))
            if new!=sp: sp=new; override[i]=1
        power[i]=int(state); setpoint[i]=sp
        runtime[i]=(i-last_change)*dt if state else 0
        p=C["pir_active_probability"] if movement[i] else C["pir_still_probability"]
        if rng.random() < (p if occupied else C["pir_empty_probability"]):
            hold_until=i+int(np.ceil(C["pir_hold_min"]/dt))
        motion[i]=int(i<hold_until)
        # Cooling, envelope and gain rates, all in deg C/min.
        kind=fault[i]
        exchange=C["door_exchange_multiplier"] if kind=="door_window_open" else 1.
        cooling_factor={"weak_cooling":C["weak_cooling_factor"],"clogged_filter":C["clogged_filter_factor"]}.get(kind,1.)
        load=float(np.clip((t[i]-sp)/C["cooling_ramp_c"],0,1)) if state else 0.
        derate=float(np.clip(1-C["cooling_derate_per_c"]*max(0,outdoor[i]-C["cooling_reference_outdoor_c"]),C["cooling_derate_floor"],1))
        cool[i]=C["cooling_max_c_per_min"]*load*derate*cooling_factor
        passive[i]=(outdoor[i]-t[i])*exchange/C["thermal_tau_min"] + occ[i]*C["occupant_gain_c_per_person_min"] + solar[i]*C["solar_gain_c_per_wm2_min"]
        energy[i]=C["rated_power_kw"]*(C["fan_power_fraction"]+C["load_power_fraction"]*load)*dt/60 if state else 0.
        if i+1<n:
            t[i+1]=t[i]+dt*(passive[i]-cool[i])
            moisture_factor=C["clogged_filter_dehumidification_factor"] if kind=="clogged_filter" else cooling_factor
            rh_rate=(outdoor_rh[i]-rh[i])*exchange/C["humidity_tau_min"]+occ[i]*C["occupant_rh_gain_per_person_min"]-C["ac_rh_removal_per_min"]*load*moisture_factor
            rh[i+1]=np.clip(rh[i]+dt*rh_rate,*C["latent_rh_limits"])
    def observed(latent, noise, drift_sd, drift_limit, err_limit):
        drift=np.zeros(n)
        for i in range(1,n):
            drift[i]=np.clip(drift[i-1]+rng.normal(0,drift_sd),-drift_limit,drift_limit)
        return np.round(latent+np.clip(drift+rng.normal(0,noise,n),-err_limit,err_limit),1)
    temp=observed(t,C["temp_noise_sd"],C["temp_drift_step_sd"],C["temp_drift_limit"],C["temp_error_limit"])
    hum=observed(rh,C["rh_noise_sd"],C["rh_drift_step_sd"],C["rh_drift_limit"],C["rh_error_limit"])
    for i in range(1,n):
        if fault[i]=="stuck_sensor": temp[i]=temp[i-1]; hum[i]=hum[i-1]
    dht_missing=rng.random(n)<C["dht_missing_probability"]
    wifi=np.zeros(n,dtype=bool)
    for i in rng.choice(np.arange(10,n-10),size=C["wifi_outage_count"],replace=False):
        wifi[i:i+random_steps(rng,C["wifi_outage_min"])]=True
    df=pd.DataFrame(dict(timestamp=ts,date=ts.strftime("%Y-%m-%d"),time=ts.strftime("%H:%M:%S"),
        day_of_week=ts.day_name(),is_holiday=holiday,device_id=C["device_id"],
        lecture_scheduled=planned,minutes_to_next_lecture=next_lecture,attendance_count=attendance,
        true_occupancy_count=occ,motion=motion,outdoor_temperature=outdoor.round(2),
        outdoor_humidity=outdoor_rh.round(2),solar_radiation=solar.round(2),indoor_temperature=temp,
        indoor_humidity=hum,ac_power=power,ac_temperature=setpoint,ac_runtime_min=runtime,
        estimated_energy_kwh=energy.round(5),manual_override=override,fault_label=(fault!="none").astype(int),
        fault_type=fault))
    for col in ["indoor_temperature","indoor_humidity"]:
        df.loc[dht_missing|wifi,col]=np.nan
    for col in ["motion","ac_power","ac_temperature","ac_runtime_min","manual_override","estimated_energy_kwh"]:
        df.loc[wifi,col]=np.nan
    for col in ["motion","ac_power","ac_temperature","ac_runtime_min","manual_override","minutes_to_next_lecture"]:
        df[col]=df[col].astype("Int64")
    df["target_indoor_temp_60min"]=df["indoor_temperature"].shift(-C["horizon_min"]//dt)
    debug=dict(t=t,rh=rh,power=power,setpoint=setpoint,cool=cool,passive=passive,
               energy=energy,wifi=wifi,dht_missing=dht_missing,schedule_stats=schedule_stats)
    return df[COLUMNS], debug


def validate(df, dbg):
    dt=C["step_min"]; ts=df.timestamp
    assert len(df)==16320 and ts.is_unique and ts.is_monotonic_increasing
    assert ts.diff().dropna().eq(pd.Timedelta(minutes=dt)).all()
    assert df.groupby("date").size().eq(480).all()
    assert len(df.date.unique())==34 and list(df.columns)==COLUMNS
    for col,lo,hi in [
        ("outdoor_temperature",-20,60),("outdoor_humidity",0,100),("solar_radiation",0,1500),
        ("indoor_temperature",0,60),("indoor_humidity",0,100),
        ("attendance_count",0,C["capacity"]),("true_occupancy_count",0,C["capacity"]),
        ("ac_temperature",17,32),("ac_runtime_min",0,1440),
        ("estimated_energy_kwh",0,C["rated_power_kw"]*dt/60+0.00001),
        ("target_indoor_temp_60min",0,60)]:
        assert df[col].dropna().between(lo,hi).all(), col
    for col in ["motion","ac_power","manual_override","lecture_scheduled","is_holiday","fault_label"]:
        assert df[col].dropna().isin([0,1]).all(), col
    delta=df.indoor_temperature.diff().abs()
    stuck=df.fault_type.eq("stuck_sensor")
    assert not ((delta>C["max_sensor_temp_step_c"]) & ~(stuck|stuck.shift(fill_value=False))).any()
    assert np.max(np.abs(np.diff(dbg["t"])))<=C["max_sensor_temp_step_c"]
    assert df.loc[df.is_holiday.eq(1),"lecture_scheduled"].eq(0).all()
    assert (df.loc[df.attendance_count.gt(0),"lecture_scheduled"]==1).all()
    transitions=np.flatnonzero(np.diff(dbg["power"])!=0)+1
    assert len(transitions)>2
    for a,b in zip(transitions[:-1],transitions[1:]):
        assert (b-a)*dt >= (C["min_on_min"] if dbg["power"][a] else C["min_off_min"])
    off=(dbg["power"][1:]==0)
    assert np.all(dbg["setpoint"][1:][off]==dbg["setpoint"][:-1][off])
    assert np.all(dbg["energy"][dbg["power"]==0]==0)
    fault_episodes=(df.fault_label.eq(1)&df.fault_label.shift(fill_value=0).eq(0)).sum()
    assert 6<=fault_episodes<=10
    assert df.fault_label.eq(df.fault_type.ne("none").astype(int)).all()
    # Compare exact one-step no-AC counterfactual under identical thermal gains.
    # Also require observed cooling windows (1 hour, continuous healthy AC).
    active=dbg["cool"][:-1]>0
    counterfactual=dbg["t"][:-1]+dt*dbg["passive"][:-1]
    benefit=counterfactual[active]-dbg["t"][1:][active]
    assert active.any() and (benefit>0).all() and np.mean(benefit)>0.05
    h=C["horizon_min"]//dt
    healthy_run=(pd.Series(dbg["power"]).rolling(h).sum().shift(-(h-1)).eq(h)
                 & df.fault_label.rolling(h+1).sum().shift(-h).eq(0))
    reduction=df.indoor_temperature-df.indoor_temperature.shift(-h)
    drops=reduction[healthy_run].dropna()
    assert (drops>=1.0).sum()>=5, "No visible >=1 C cooling over healthy AC hours"
    assert df.target_indoor_temp_60min.equals(df.indoor_temperature.shift(-h))
    assert df.target_indoor_temp_60min.tail(h).isna().all()
    return float(benefit.mean()), int((drops>=1.0).sum())


def export_splits(df,out):
    split_dir=out/"splits"; split_dir.mkdir(exist_ok=True)
    h=C["horizon_min"]
    train_end=local(C["train_end"])+pd.Timedelta(days=1)
    val_end=local(C["validation_end"])+pd.Timedelta(days=1)
    end=local(C["end"])+pd.Timedelta(days=1)
    boundaries=[("train",local(C["start"]),train_end),("validation",train_end,val_end),("test",val_end,end)]
    for name,a,b in boundaries:
        part=df.loc[(df.timestamp>=a)&(df.timestamp<b)].copy()
        part.loc[part.timestamp+pd.Timedelta(minutes=h)>=b,"target_indoor_temp_60min"]=np.nan
        part.to_csv(split_dir/f"{name}.csv",index=False)
        print(f"{name}: {len(part):,} rows, {part.target_indoor_temp_60min.notna().sum():,} usable labels")


def plot_days(df,out):
    days=C["sample_days"]
    fig, axes=plt.subplots(len(days),3,figsize=(17,10),layout="constrained",sharex="col")
    for r,day in enumerate(days):
        d=df[df.date==day]; x=(d.timestamp.dt.hour+d.timestamp.dt.minute/60).to_numpy()
        a,b,c=axes[r]
        a.plot(x,d.outdoor_temperature,label="Outdoor",color="#d97706")
        a.plot(x,d.indoor_temperature,label="Indoor (DHT22)",color="#126b9e")
        a.plot(x,d.ac_temperature.where(d.ac_power.eq(1)),label="Active setpoint",color="#159578",ls="--")
        a.set_ylabel("Temperature (°C)"); a.set_title(day,loc="left",fontweight="bold")
        b.plot(x,d.indoor_humidity,color="#126b9e",label="Indoor RH")
        b.plot(x,d.outdoor_humidity,color="#d97706",label="Outdoor RH",alpha=.8)
        b.set_ylabel("Relative humidity (%)")
        c.fill_between(x,0,d.true_occupancy_count,color="#b6cbdc",label="True occupancy")
        c.step(x,d.ac_power.astype(float)*C["capacity"],where="post",color="#159578",label="AC ON (scaled)")
        c.set_ylabel("People / scaled AC"); c.set_ylim(0,C["capacity"]+4)
        for ax in (a,b,c):
            ax.fill_between(x,0,1,where=d.fault_label.eq(1),transform=ax.get_xaxis_transform(),color="#dc2626",alpha=.12,label="Fault interval")
            ax.set_xlim(0,24); ax.set_xticks(range(0,25,4)); ax.grid(alpha=.2)
        if r==0:
            for ax in (a,b,c): ax.legend(fontsize=8,loc="upper left")
    for ax in axes[-1]: ax.set_xlabel("Local time (hour, IST)")
    fig.suptitle("ClimateSense | Historical weather + simulated classroom telemetry",fontsize=16,fontweight="bold")
    fig.savefig(out/"climatesense_sample_days_nov_dec_2026.png",dpi=160)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,default=Path("."))
    parser.add_argument("--refresh-weather",action="store_true",help="Re-download even if cache exists; fail if unavailable.")
    args=parser.parse_args()
    out=args.output_dir.resolve(); out.mkdir(parents=True,exist_ok=True)
    ts=pd.date_range(local(C["start"]),local(C["end"])+pd.Timedelta(days=1),freq=f"{C['step_min']}min",inclusive="left")
    w,cache=weather(ts,out,args.refresh_weather)
    df,dbg=simulate(ts,w)
    benefit,visible=validate(df,dbg)
    df.to_csv(out/"climatesense_synthetic_nov_dec_2026.csv",index=False)
    export_splits(df,out)
    plot_days(df,out)
    write_dictionary(out,cache)
    print("\nVALIDATION PASSED")
    print(f"Rows: {len(df):,}; unique timestamps: {df.timestamp.nunique():,}; columns: {len(df.columns)}")
    total,cancelled,unscheduled=dbg["schedule_stats"]
    print(f"Planned lectures: {total}; cancelled: {cancelled}; unscheduled sessions: {unscheduled}")
    print(f"Fault episodes: {len(C['faults'])}; Wi-Fi missing rows: {dbg['wifi'].sum()}; DHT missing rows: {df.indoor_temperature.isna().sum()}")
    print(f"AC on: {dbg['power'].mean():.1%}; simulated estimated energy: {dbg['energy'].sum():.2f} kWh")
    print(f"Mean 3-min cooling benefit vs same-state no-AC: {benefit:.3f} C; healthy one-hour observed drops >=1 C: {visible}")
    print("\nNumeric summary (not data rows):")
    print(df.select_dtypes(include="number").describe().round(3).to_string())
    print("\nMissing readings by column:")
    print(df.isna().sum().to_string())
    print(f"\nFiles saved to {out}")


# Dictionary embedded so the single runnable script recreates all deliverables.
def write_dictionary(out,cache):
    (out/"climatesense_data_dictionary_nov_dec_2026.md").write_text(DICTIONARY.replace("{CACHE}",cache.name)
        + "\n## Exact simulation configuration\n\n```json\n"
        + json.dumps(C,indent=2,ensure_ascii=False)+"\n```\n",encoding="utf-8")


DICTIONARY = r"""# ClimateSense — data dictionary and assumptions

**Purpose:** simulate the present-day, human-operated classroom AC for forecasting
and fault-detection experiments. Only weather is historical; all classroom
readings, controls, occupancy, incidents and energy are simulated. This is not
a measured ESP32 dataset and cannot establish real-world energy savings or model accuracy.

## Data provenance and time axis

- Room: illustrative 60-seat classroom in MIDC Baramati, Maharashtra, India.
- Weather: Open-Meteo Historical Weather API, https://archive-api.open-meteo.com/v1/archive,
  requested at 18.15° N, 74.58° E; gridded/reanalysis estimates, not on-site
  weather station measurements. Requested timezone Asia/Kolkata (+05:30).
- Hourly temperature_2m, relative_humidity_2m and shortwave_radiation are cached
  in `{CACHE}`. December 8 is requested only for interpolation across December 7's
  final hour; no December 8 records appear in the dataset.
- Linear time interpolation to three minutes is an assumption; it is not
  actual 3-minute weather. Radiation is an hourly radiation value interpolated
  as provided, without a building-specific irradiance correction.
- Historical interpolation uses the next hourly observation. Do not interpret
  interpolated archive weather as an operationally available real-time forecast.
  For deployed models use weather forecasts issued at or before prediction time.
- Fixed seed 20261104. All stochastic components use NumPy's generator.
- November 4 through December 7, 2026 inclusive; exactly 34 days × 480 = 16,320 rows.
  Timestamp represents the start of a 3-minute interval. Missing data are blank,
  including missing targets; no timestamps are dropped or filled.

## Columns (in CSV order)

| Column | Type / unit | Meaning |
|---|---|---|
| timestamp | ISO datetime with +05:30 | Unique ordered local sample time |
| date | YYYY-MM-DD | Local calendar date |
| time | HH:MM:SS | Local wall-clock time |
| day_of_week | text | English weekday |
| is_holiday | binary | Sunday or configured holiday, 1 = closed |
| device_id | text | room_01 |
| lecture_scheduled | binary | Planned lecture active, even if cancelled |
| minutes_to_next_lecture | nullable int, min | Minutes until next planned lecture start (including exact start = 0); crosses date boundaries; blank after last planned start |
| attendance_count | int, people | Single observed classroom roll-count 15 minutes into each held lecture; zero at other rows and cancelled lectures |
| true_occupancy_count | int, people | Simulator's actual occupancy, 0–60; ground truth only |
| motion | nullable binary | PIR output, held after movement; 0 does not prove empty |
| outdoor_temperature | float, °C | Interpolated historical 2 m air temperature |
| outdoor_humidity | float, %RH | Interpolated historical 2 m relative humidity |
| solar_radiation | float, W/m² | Interpolated historical shortwave radiation |
| indoor_temperature | nullable float, °C | Simulated DHT22 reading, 0.1 resolution |
| indoor_humidity | nullable float, %RH | Simulated DHT22 reading, 0.1 resolution |
| ac_power | nullable binary | IR-inferred AC command state, 1 = enabled (not metered compressor duty) |
| ac_temperature | nullable int, °C | Last absolute Daikin setpoint; holds on OFF, allowed device range 17–32, sampled 18–27 |
| ac_runtime_min | nullable int, min | Current uninterrupted enabled duration as of timestamp; zero just switched ON or when OFF |
| estimated_energy_kwh | nullable float, kWh | Estimated electrical energy for interval [timestamp, timestamp+3 min); not measured |
| manual_override | nullable binary | Human IR power or setpoint change at this timestamp |
| fault_label | binary | Ground truth: 1 during injected fault |
| fault_type | text | none, weak_cooling, clogged_filter, door_window_open or stuck_sensor; ground truth |
| target_indoor_temp_60min | nullable float, °C | Observed indoor_temperature exactly 20 rows (60 minutes) later; blank if future reading unavailable |

## Simulation assumptions

- Timetable and holiday dates are illustrative and editable (not an official
  college schedule). Cancellations remain on the planned calendar. Sundays and
  configured holidays have no classes. Unscheduled use only occurs on working
  days in free periods; no occupancy overnight. Attendance is not a continuous
  occupancy sensor. A lower attendance factor applies to Saturday and days
  before explicitly listed holidays; a normal Sunday alone does not trigger it.
- Late arrival and early departure are simulated per student, without carry-over
  between classes. PIR has probabilistic detection, stationary misses, rare
  false triggers and 6-minute hold; PIR is not a people counter.
- One well-mixed zone, no explicit wall nodes, air volume, measured U-values,
  infiltration rates, detailed AC compressor curve or local indoor calibration.
  Effective temperature coefficients are engineering scenario assumptions.
  At each row, the previous step's dynamics have already produced the indoor
  latent state. Current human controls are evaluated using that state.
  Then Euler integration computes the next state:
  T_next = T + dt × [(Tout − T) × exchange/tau +
  occupancy × person_gain + irradiance × solar_gain − cooling].
  Cooling = maximum_rate × clamp((T − setpoint)/ramp, 0, 1) × outdoor_derating
  × fault_factor when AC enabled; otherwise 0. No artificial snapping to
  setpoint or clipping of latent temperature.
- RH is a simplified percentage-point balance: relax toward outdoor RH,
  add occupant moisture, subtract AC dehumidification proportional to load,
  and clip latent RH to configured bounds. Not a psychrometric model.
- Occupants turn AC on only after a human delay and a varying hot threshold,
  with occasional random pre-cooling before the first held class; this is not
  the proposed predictive controller. People sometimes leave AC running after
  occupancy ends. Manual setpoint adjustments are stochastic. Minimum on/off
  time is applied to the commanded state, not an independently modeled compressor.
  Initial AC off/setpoint 24; initial indoor temperature outdoor + 1°C.
- IR events are abstracted as command/state observations, not raw DAIKIN200
  frames. IR is assumed decoded successfully outside Wi-Fi outages. No separate
  electrical measurement or inverter duty sensor exists.
- Sensor noise and slow bounded drift approximate DHT22 accuracy; combined
  pre-quantization temperature error ≤0.45°C and RH error ≤1.8 percentage
  points in normal operation (quantization adds up to 0.05).
  About 1% independent missing DHT samples (both channels together). Five
  short synthetic Wi-Fi outages additionally obscure DHT, PIR and IR-derived
  telemetry, including runtime/energy estimates and human commands. The model
  continues evolving during outages. Scheduled data, true labels and archive
  weather remain available. No imputation is performed.
- Eight non-overlapping fault episodes: low-gas weak cooling reduces capacity;
  clogged filter reduces cooling and moisture removal; open door/window
  increases outdoor air exchange; stuck DHT freezes both observed channels
  without altering true temperature. Fault periods are supplied in CONFIG
  and may include intervals when the AC is off; effect is conditional on AC
  operation for cooling faults. Fault labels are simulation truth.
- Energy = rated input kW × [fan fraction + load fraction × cooling load]
  × interval hours when enabled, and zero when off. The estimated load is
  computed from the latent room state, a simulation convenience: exclude
  estimated_energy_kwh from forecasting inputs unless a real causal estimate
  is implemented from available telemetry. Summing observed estimates omits
  outage intervals; simulator summary also reports full latent estimated total.
- Physical plausibility checks are not empirical validation. The cooling
  assertion compares exact one-step same-state counterfactuals and requires
  actual healthy one-hour observations showing at least 1°C reduction.
  Parameters need calibration against measured classroom telemetry before use.

## Leakage-safe forecasting and splits

Never use true_occupancy_count, fault_label, or fault_type as model inputs.
They are ground truth, reserved for simulation diagnostics and supervised
labels where appropriate. Never include target_indoor_temp_60min as a feature.
Keep only causal, point-in-time available observations. Raw timestamp and
device ID can be used for indexing; derive hour/weekday features. Use schedule,
past roll-counts and PIR rather than future attendance. In deployment, do not
use realized future weather or interpolated archive weather as a known forecast.
Consider excluding interval energy for the reason above. Do not fill missing
targets. Fit scalers, encoders and imputation only on training data. Use strictly
past-only lags/rolling features; never backfill with future observations.

| Split | Date range (inclusive) | Rows before dropping unavailable labels |
|---|---|---:|
| Train | 2026-11-04 – 2026-11-25 | 10,560 |
| Validation | 2026-11-26 – 2026-12-01 | 2,880 |
| Test | 2026-12-02 – 2026-12-07 | 2,880 |

The master CSV preserves the true exact forward shift. The script writes
separate CSVs into splits/ with each split's last 20 targets masked so a
training or validation target never crosses its date boundary. Drop rows with
missing target only when fitting/evaluating a supervised model. For fault
classification, ensure fault episodes do not span split boundaries. The
34-day span and synthetic labels constrain generalizability.

```python
import pandas as pd
train = pd.read_csv("splits/train.csv").dropna(subset=["target_indoor_temp_60min"])
excluded = ["true_occupancy_count", "fault_label", "fault_type",
            "target_indoor_temp_60min", "estimated_energy_kwh"]
X_train = train.drop(columns=excluded)
y_train = train["target_indoor_temp_60min"]
# Build causal features and fit preprocessing only on X_train.
```

## Reproduction

Python 3.10+ with pandas, numpy, requests, matplotlib (and tzdata if timezone
data is missing, e.g. on some Windows installations).

```bash
python -m pip install pandas numpy requests matplotlib tzdata
python climatesense_generate_nov_dec_2026.py --output-dir .
# Force a new weather download (no silent fallback):
python climatesense_generate_nov_dec_2026.py --output-dir . --refresh-weather
```

The script writes the dataset, validated hourly archive cache, this dictionary,
three-day PNG, split CSVs and summary statistics (stdout). It aborts before
writing a fresh dataset if weather is unavailable/invalid or validation fails.
"""


if __name__=="__main__":
    try:
        main()
    except (RuntimeError,AssertionError,ValueError) as exc:
        sys.exit(f"ERROR: {exc}")
