"""Explainable, read-only predictive pre-conditioning policy."""
from __future__ import annotations
import numpy as np
import pandas as pd
from ml.features import eligible, make_features, TZ
from ml.predict import infer_grid
from control.thermal import load, rollout

POLICY={'comfort_target_c':24,'comfort_lower_delta_c':1,'comfort_upper_delta_c':2,
        'max_preconditioning_minutes':60,'start_buffer_minutes':6,
        'min_on_minutes':15,'min_off_minutes':10,'manual_hold_minutes':20,
        'setpoint_hold_minutes':15,'vacancy_motion_window_minutes':15}

def local(ts): return ts.tz_convert(TZ).isoformat()

def suffix_minutes(s):
    """Known lower bound of continuously unchanged observations, not compressor time."""
    if s.empty or pd.isna(s.iloc[-1]): return 0
    v=s.iloc[-1]; n=0
    for val in reversed(s.to_numpy()):
        if pd.isna(val) or val!=v: break
        n+=1
    return max(0,(n-1)*3)

def change_age(s):
    """Most recent observed adjacent change; never infer change over missing buckets."""
    ch=s.ne(s.shift(1)) & s.notna() & s.shift(1).notna()
    if not ch.any(): return None
    return float((s.index[-1]-s.index[ch][-1]).total_seconds()/60)

def decide(grid, *, schedule=None, vacancy_confirmed=False, manual_override=False,
           recent_manual_command=False, history_source='submitted_history',
           weather=None, comfort_target=24, explain=False, profile=None,
           prediction=None):
    if not 23<=comfort_target<=27 or int(comfort_target)!=comfort_target:
        raise ValueError('Comfort target must be an integer from 23 to 27°C')
    if grid.empty or not bool(eligible(grid).iloc[-1]):
        raise ValueError('Latest completed bucket requires valid DHT, motion, AC power and setpoint')
    x=make_features(grid)
    if x.dht_coverage_60.iloc[-1]<.8 or pd.isna(x.outdoor_temperature_lag_60.iloc[-1]):
        raise ValueError('Need >=60 minutes of telemetry, 80% recent DHT coverage and lagged weather')
    ts=grid.index[-1]; r=grid.iloc[-1]; t=float(r.indoor_temperature)
    power=bool(r.ac_power); setpoint=float(r.ac_temperature)
    target=int(comfort_target); lo=target-POLICY['comfort_lower_delta_c']; hi=target+POLICY['comfort_upper_delta_c']
    sched=None if schedule is None else {k:schedule[k] for k in ('lecture_scheduled','minutes_to_next_lecture','is_holiday')}
    if sched and sched['minutes_to_next_lecture'] is not None and sched['minutes_to_next_lecture']<0:
        raise ValueError('Minutes to next lecture must be nonnegative')
    if sched and sched['is_holiday'] and sched['lecture_scheduled']:
        raise ValueError('Active lecture and holiday conflict; correct the timetable')
    prediction=prediction if prediction is not None else infer_grid(grid.copy(),schedule=sched,explain_predictions=explain)
    profile=profile or load()
    # Use lagged archive weather, with optional point-in-time known issued forecast.
    outside=float(x.outdoor_temperature_lag_60.iloc[-1]); weather_source='recorded_outdoor_temperature_60_min_ago'
    if weather is not None:
        issued=pd.Timestamp(weather['issued_at'])
        if issued.tzinfo is None: raise ValueError('Weather issue time must include timezone')
        if issued>ts: raise ValueError('Weather forecast was issued after the decision time')
        if ts-issued>pd.Timedelta(hours=6): raise ValueError('Weather forecast is older than six hours')
        outside=float(weather['next_hour_mean_c'])
        if not np.isfinite(outside) or not -20<=outside<=60: raise ValueError('Weather forecast outside allowed range')
        weather_source='caller_supplied_issued_next_hour_mean'
    active=bool(sched and sched['lecture_scheduled'])
    next_min=sched['minutes_to_next_lecture'] if sched else None
    near=next_min is not None and next_min<=POLICY['max_preconditioning_minutes']
    motion=bool(r.motion)
    # PIR motion is evidence of possible presence, not confirmed occupancy. False
    # does not establish vacancy; for OFF require explicit confirmation too.
    recent=grid.motion.tail(POLICY['vacancy_motion_window_minutes']//3+1)
    quiet=bool(len(recent)>=6 and recent.notna().all() and recent.eq(0).all())
    schedule_known=bool(schedule and schedule.get('next_60min_known',False))
    power_age=suffix_minutes(grid.ac_power); temp_age=suffix_minutes(grid.ac_temperature)
    change_times=[a for a in (change_age(grid.ac_power),change_age(grid.ac_temperature)) if a is not None]
    recent_change=bool(change_times and min(change_times)<POLICY['manual_hold_minutes'])
    protected=manual_override or recent_manual_command or recent_change
    # Estimate possible outcomes with the fitted observational thermal model.
    horizon=0 if active or motion else int(next_min) if near else 60
    scenario={}
    planned=None
    # Before a lecture, use current PIR proxy until arrival. Do not pretend to
    # know actual future occupancy. Throughout horizon exterior is held constant.
    def sim(minutes,on_after):
        return rollout(profile,temp=t,outdoor=outside,motion=motion,ts=ts,minutes=minutes,
                       on_after=on_after,setpoint=target)
    if horizon>0:
        no=sim(horizon,None); yes=sim(horizon,0)
        scenario={'horizon_minutes':horizon,'outdoor_temperature_assumption_c':outside,
                  'weather_source':weather_source,'off_throughout_c':no[-1]['temperature_c'],
                  'on_now_c':yes[-1]['temperature_c'],'scenario_ac_setpoint_c':target,'comfort_upper_c':hi,
                  'off_trace':no,'on_now_trace':yes,'source':profile['status'],
                  'warning':'Illustrative observational thermal scenarios; not validated causal effects or guaranteed cooling.'}
        if near and not(active or motion) and no[-1]['temperature_c']>hi:
            # Latest feasible on time at 3-minute boundaries; include exact now.
            feasible=[delay for delay in range(0,horizon+1,3) if sim(horizon,delay)[-1]['temperature_c']<=hi]
            if feasible:
                delay=max(feasible); required=horizon-delay
                # Begin buffer minutes earlier than optimistic illustrative model.
                start_in=max(0,delay-POLICY['start_buffer_minutes'])
                planned={'start_in_minutes':start_in,'start_at':local(ts+pd.Timedelta(minutes=start_in)),
                         'estimated_cooling_minutes':required,'arrival_comfort_reachable_in_scenario':True}
            else:
                planned={'start_in_minutes':0,'start_at':local(ts),
                         'estimated_cooling_minutes':None,'arrival_comfort_reachable_in_scenario':False}
    reasons=[]; action='KEEP'; desired_power=None; desired_setpoint=None
    fault=bool(prediction.get('fault',{}).get('experimental_flag',False))
    stuck=bool(len(grid)>=11 and grid.indoor_temperature.tail(11).notna().all()
               and grid.indoor_humidity.tail(11).notna().all()
               and grid.indoor_temperature.tail(11).nunique()==1 and grid.indoor_humidity.tail(11).nunique()==1)
    def recommend(a,reason,p=None,s=None):
        nonlocal action,desired_power,desired_setpoint
        action=a; reasons.append(reason); desired_power=p; desired_setpoint=s
    if protected:
        recommend('HOLD_MANUAL_OVERRIDE','Explicit manual override, recent recorded manual command, or recent observed AC state/setpoint change; hold requested adjustments.')
    elif stuck:
        recommend('REVIEW_SENSOR','Both DHT channels are unchanged for 30 minutes; inspect possible stuck sensor before adjusting AC.')
    elif fault:
        recommend('REVIEW_FAULT_SIGNAL','Experimental fault classifier flagged the window. Inspect telemetry; the model is not validated for diagnosing faults.')
    elif active or motion:
        if t>hi and not power:
            recommend('TURN_ON','Lecture is active or motion indicates possible presence and current room temperature exceeds comfort upper limit.',True,target)
        elif power and (t<lo and setpoint<target or t>hi and setpoint>target):
            recommend('SET_TEMPERATURE','AC is enabled; adjust toward comfort target instead of selecting an extreme setpoint.',True,target)
        else:
            recommend('KEEP','Active lecture or motion: maintain existing power state while monitoring comfort.')
    elif near:
        # At next lecture starting in zero minutes, consider it due now even if
        # caller has not yet marked it active.
        if horizon==0 and t>hi and not power:
            recommend('TURN_ON','Lecture is due now and the room is above comfort limit.',True,target)
        elif horizon and planned:
            if power:
                if setpoint!=target and t>hi and setpoint>target:
                    recommend('SET_TEMPERATURE','AC already enabled; use comfort setpoint for forthcoming class.',True,target)
                else: recommend('KEEP','Upcoming lecture and cooling demand: retain current enabled AC state.')
            elif planned['start_in_minutes']==0:
                recommend('TURN_ON','Upcoming lecture: modeled latest useful pre-cooling start is now (or modeled arrival target is unreachable).',True,target)
            else:
                recommend('WAIT_FOR_PRECOOL','Illustrative scenario suggests a later start; re-evaluate before planned start.')
        else:
            recommend('KEEP','Projected OFF scenario is within the arrival comfort band, or there is no current cooling demand at lecture start.')
    elif power and vacancy_confirmed and quiet and schedule_known:
        recommend('TURN_OFF','Vacancy was explicitly confirmed; recent PIR is quiet and timetable has no lecture in the next hour.',False,None)
    else:
        recommend('KEEP','No active/upcoming lecture or confirmed cooling demand. PIR silence alone never authorizes switching OFF.')
    # Enforce state dwell and setpoint guards last. Only evidence of unchanged
    # reported command state, not guaranteed compressor protection.
    guard=None
    if action=='TURN_ON' and power_age<POLICY['min_off_minutes']:
        guard='Minimum observed OFF dwell not satisfied'
    elif action=='TURN_OFF' and power_age<POLICY['min_on_minutes']:
        guard='Minimum observed ON dwell not satisfied'
    elif action=='SET_TEMPERATURE' and temp_age<POLICY['setpoint_hold_minutes']:
        guard='Minimum observed setpoint hold not satisfied'
    if guard:
        action='HOLD_DWELL'; desired_power=desired_setpoint=None; reasons.append(guard)
    if prediction['predicted_indoor_temperature_c']>hi:
        reasons.append('Random Forest predicts a warm room in 60 minutes under historical AC behavior; review comfort at next evaluation.')
    # Intent is an abstract recommendation, NOT the firmware MQTT payload.
    intent=None if desired_power is None else {'desired_ac_power':desired_power,'desired_setpoint_c':desired_setpoint}
    return {'as_of':local(ts),'mode':'advisory_only','command_sent':False,'requires_human_review':True,
            'history_source':history_source,'action':action,'proposed_intent':intent,
            'current':{'indoor_temperature_c':t,'ac_power':power,'ac_setpoint_c':setpoint,'motion':motion,
                       'observed_power_state_minutes_lower_bound':power_age,'observed_setpoint_minutes_lower_bound':temp_age},
            'comfort':{'setpoint_c':target,'lower_c':lo,'upper_c':hi},
            'schedule':schedule,'vacancy_confirmed':vacancy_confirmed,'recent_motion_quiet':quiet,
            'manual_override_protection':protected,'weather_source':weather_source,
            'forecast_60min':prediction,'preconditioning_plan':planned,'thermal_scenarios':scenario or None,
            'reasons':reasons,'recheck_after_minutes':3,
            'limitations':['Prototype uses simulated training data; calibrate on actual classroom readings.',
                           'Thermal scenarios estimate conditional trajectories, not causal effects or energy savings.',
                           'PIR absence does not prove vacancy; reported AC state is not compressor feedback.',
                           'No MQTT automatic actuation is implemented. Absolute setpoint intent requires compatible firmware.']}
