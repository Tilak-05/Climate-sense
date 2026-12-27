from __future__ import annotations
import json, os, shutil, sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient
from ml.features import normalize_rows
from control.engine import decide
from control.thermal import load, rollout
from control.timetable import Timetable
from control.api import make_router

ROOT=Path(__file__).resolve().parents[1]
PROFILE=load()
PRED={'predicted_indoor_temperature_c':29.1,'fault':{'experimental_flag':False}}
def grid(temp=29,power=0,setpoint=24,motion=0,minutes=60):
    times=pd.date_range(end='2026-12-26 08:30',periods=minutes//3+1,freq='3min',tz='Asia/Kolkata')
    return normalize_rows(pd.DataFrame({'timestamp':times,'indoor_temperature':temp,
        'indoor_humidity':[45+.1*(i%4) for i in range(len(times))],'outdoor_temperature':30,
        'motion':motion,'ac_power':power,'ac_temperature':setpoint}))
def schedule(minutes=30,active=False,known=True,holiday=False):
    return {'lecture_scheduled':active,'minutes_to_next_lecture':minutes,'is_holiday':holiday,
            'source':'test','next_60min_known':known}
def plan(d,**kwargs): return decide(d,prediction=PRED,profile=PROFILE,**kwargs)

class ControllerTests(unittest.TestCase):
    def test_hot_imminent_class(self):
        result=plan(grid(),schedule=schedule())
        self.assertEqual(result['action'],'TURN_ON')
        self.assertEqual(result['proposed_intent'],{'desired_ac_power':True,'desired_setpoint_c':24})
        self.assertFalse(result['command_sent'])
        self.assertLess(result['thermal_scenarios']['on_now_c'],result['thermal_scenarios']['off_throughout_c'])
        self.assertFalse(result['preconditioning_plan']['arrival_comfort_reachable_in_scenario'])

    def test_no_demand_or_later_start(self):
        self.assertEqual(plan(grid(temp=24),schedule=schedule())['action'],'KEEP')
        # Farther ahead, cool enough for a delayed start.
        r=plan(grid(temp=25),schedule=schedule(60))
        self.assertEqual(r['action'],'WAIT_FOR_PRECOOL')
        self.assertGreater(r['preconditioning_plan']['start_in_minutes'],0)

    def test_manual_guard_and_recent_transition(self):
        self.assertEqual(plan(grid(),schedule=schedule(),manual_override=True)['action'],'HOLD_MANUAL_OVERRIDE')
        self.assertEqual(plan(grid(),schedule=schedule(),recent_manual_command=True)['action'],'HOLD_MANUAL_OVERRIDE')
        d=grid(); d.loc[d.index[-3:],'ac_power']=1
        self.assertEqual(plan(d,schedule=schedule())['action'],'HOLD_MANUAL_OVERRIDE')

    def test_minimum_dwell_after_gap(self):
        d=grid(); d.loc[d.index[-3],'ac_power']=float('nan')
        self.assertEqual(plan(d,schedule=schedule())['action'],'HOLD_DWELL')

    def test_vacancy_and_schedule_required_for_off(self):
        d=grid(power=1)
        self.assertEqual(plan(d,schedule=schedule(90))['action'],'KEEP')
        self.assertEqual(plan(d,schedule=schedule(90,known=False),vacancy_confirmed=True)['action'],'KEEP')
        self.assertEqual(plan(d,schedule=schedule(90),vacancy_confirmed=True)['action'],'TURN_OFF')
        self.assertNotEqual(plan(d,schedule=schedule(30),vacancy_confirmed=True)['action'],'TURN_OFF')
        self.assertNotEqual(plan(grid(power=1,motion=1),schedule=schedule(90),vacancy_confirmed=True)['action'],'TURN_OFF')

    def test_comfort_setpoint(self):
        r=plan(grid(temp=28,power=1,setpoint=28,motion=1),schedule=schedule(active=True,minutes=0))
        self.assertEqual(r['action'],'SET_TEMPERATURE')
        self.assertEqual(r['proposed_intent']['desired_setpoint_c'],24)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError): plan(grid(minutes=30),schedule=schedule())
        with self.assertRaises(ValueError): plan(grid(),comfort_target=18)
        with self.assertRaises(ValueError): plan(grid(),schedule=schedule(active=True,holiday=True))
        with self.assertRaises(ValueError):
            plan(grid(),weather={'issued_at':'2026-12-26T08:31:00+05:30','next_hour_mean_c':30})
        d=grid(); d.loc[d.index[-1],'indoor_temperature']=float('nan')
        with self.assertRaises(ValueError): plan(d)
        d=grid(); d['indoor_humidity']=45
        self.assertEqual(plan(d,schedule=schedule())['action'],'REVIEW_SENSOR')

    def test_timetable_boundaries(self):
        t=Timetable.model_validate_json((ROOT/'config/timetable.example.json').read_text())
        c=t.context(pd.Timestamp('2026-11-04T08:30:00+05:30'))
        self.assertFalse(c['lecture_scheduled']); self.assertEqual(c['minutes_to_next_lecture'],30)
        c=t.context(pd.Timestamp('2026-11-04T09:00:00+05:30'))
        self.assertTrue(c['lecture_scheduled']); self.assertEqual(c['minutes_to_next_lecture'],0)
        c=t.context(pd.Timestamp('2026-11-09T09:00:00+05:30'))
        self.assertTrue(c['is_holiday']); self.assertFalse(c['lecture_scheduled'])
        self.assertIsNone(t.context(pd.Timestamp('2026-12-26T09:00:00+05:30')))

    def test_read_only_api_demo_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=str(Path(tmp)/'test.db'); shutil.copy2(ROOT/'sensor_data.db',db)
            app=FastAPI(); app.include_router(make_router(db,'room_01'))
            with patch.dict(os.environ,{'CLIMATESENSE_TIMETABLE':''}):
                with TestClient(app) as client:
                    self.assertEqual(client.get('/api/control/status').status_code,200)
                    p=json.loads((ROOT/'reports/example_control_request.json').read_text())
                    r=client.post('/api/control/plan',json=p)
                    self.assertEqual(r.status_code,200,r.text)
                    self.assertEqual(r.json()['action'],'TURN_ON')
                    self.assertFalse(r.json()['command_sent'])
                    self.assertEqual(client.get('/api/control/latest').status_code,409)
                    # Fresh recent DB history (single-device, completed buckets).
                    end=pd.Timestamp.now(tz='UTC').floor('3min')
                    with sqlite3.connect(db) as conn:
                        before=conn.execute('select count(*) from ac_commands').fetchone()[0]
                        for i,ts in enumerate(pd.date_range(end=end,periods=21,freq='3min')):
                            conn.execute('''INSERT INTO sensor_data
                                (device_id,indoor_temperature,indoor_humidity,outdoor_temperature,motion,ac_power,ac_temperature,timestamp)
                                VALUES (?,?,?,?,?,?,?,?)''',('room_01',29.,45+.1*(i%4),30.,0,0,24.,ts.isoformat()))
                    response=client.get('/api/control/latest?lecture_scheduled=false&minutes_to_next_lecture=30&is_holiday=false')
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertFalse(response.json()['command_sent'])
                    with sqlite3.connect(db) as conn:
                        self.assertEqual(conn.execute('select count(*) from ac_commands').fetchone()[0],before)
                        conn.execute('INSERT INTO ac_commands (device_id,command,created_at,consumed) VALUES (?,?,?,?)',
                                     ('room_01','ON',pd.Timestamp.now(tz='UTC').isoformat(),0))
                    held=client.get('/api/control/latest?lecture_scheduled=false&minutes_to_next_lecture=30&is_holiday=false')
                    self.assertEqual(held.status_code,200,held.text)
                    self.assertEqual(held.json()['action'],'HOLD_MANUAL_OVERRIDE')
                    with sqlite3.connect(db) as conn:
                        self.assertEqual(conn.execute('select count(*) from ac_commands').fetchone()[0],before+1)

if __name__=='__main__': unittest.main()
