"""Offline policy replay of real recorded (here synthetic) history, no feedback."""
from __future__ import annotations
from collections import Counter
import argparse, json
from pathlib import Path
import pandas as pd
from ml.features import normalize_rows, SENSORS
from control.engine import decide
from control.thermal import load

ROOT=Path(__file__).resolve().parents[1]

def replay():
    train=pd.read_csv(ROOT/'splits/validation.csv').tail(61)
    test=pd.read_csv(ROOT/'splits/test.csv')
    d=normalize_rows(pd.concat([train,test],ignore_index=True))
    profile=load(); rows=[]; skipped=Counter()
    offset=len(train)
    # Every 30 min across the chronological test data. Historical observed
    # trajectory is kept; later readings are NOT altered by recommendations.
    for pos in range(offset,len(d),10):
        window=d.iloc[max(0,pos-60):pos+1].copy()
        current=window.iloc[-1]
        sc={'lecture_scheduled':bool(current.lecture_scheduled),
            'minutes_to_next_lecture':None if pd.isna(current.minutes_to_next_lecture) else int(current.minutes_to_next_lecture),
            'is_holiday':bool(current.is_holiday),'next_60min_known':True,'source':'supplied_synthetic_timetable'}
        try:
            result=decide(window,schedule=sc,profile=profile,history_source='synthetic_test_replay')
        except ValueError as exc:
            skipped[str(exc)]+=1; continue
        scen=result['thermal_scenarios'] or {}; pc=result['preconditioning_plan'] or {}
        rows.append({'timestamp':result['as_of'],'action':result['action'],
                     'current_temperature_c':result['current']['indoor_temperature_c'],
                     'observed_ac_on':int(result['current']['ac_power']),
                     'minutes_to_next_lecture':sc['minutes_to_next_lecture'],
                     'forecast_60min_c':result['forecast_60min']['predicted_indoor_temperature_c'],
                     'scenario_off_c':scen.get('off_throughout_c'),'scenario_on_now_c':scen.get('on_now_c'),
                     'recommended_start_in_min':pc.get('start_in_minutes'),
                     'arrival_comfort_reachable_in_scenario':pc.get('arrival_comfort_reachable_in_scenario'),
                     'reason':result['reasons'][0],'command_sent':result['command_sent']})
    report=pd.DataFrame(rows)
    report.to_csv(ROOT/'reports/control_replay_test.csv',index=False)
    summary={'attempts':len(rows)+sum(skipped.values()),'valid_decisions':len(rows),
             'skipped':dict(skipped),'recommendations':dict(Counter(r['action'] for r in rows)),
             'commands_sent':sum(r['command_sent'] for r in rows),
             'disclaimer':'Historical replay only: actual historical AC behavior remains unchanged. No closed-loop validation or energy/comfort improvement claim. Vacancy was never explicitly confirmed.'}
    (ROOT/'reports/control_replay_summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary,indent=2))
def demo():
    request=json.loads((ROOT/'reports/example_control_request.json').read_text())
    grid=normalize_rows(pd.DataFrame(request['history']),live=True)
    schedule={**request['schedule'],'source':'hypothetical_example','next_60min_known':True}
    result=decide(grid,schedule=schedule,comfort_target=request['comfort_target_c'],explain=True)
    (ROOT/'reports/example_control_result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:result[k] for k in ['action','proposed_intent','preconditioning_plan','reasons','command_sent']},indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--demo',action='store_true'); a=p.parse_args()
    demo() if a.demo else replay()
