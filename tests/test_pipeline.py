"""Offline tests: python -m unittest discover -s tests -v."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from ml.features import normalize_rows,make_features,feature_groups,TARGET,SENSORS
from ml.train import load_data
from ml.predict import load_model, infer_grid

ROOT=Path(__file__).resolve().parents[1]

class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=load_data()
        cls.grid=cls.data.loc[cls.data['split'].eq('test')].iloc[:501].tail(61).copy()

    def test_leakage_and_boundaries(self):
        d=self.data
        x=make_features(d)
        prohibited={'fault_label','fault_type','true_occupancy_count','estimated_energy_kwh',TARGET,'attendance_count'}
        self.assertFalse(prohibited.intersection(x.columns))
        for _,part in d.groupby('split',sort=False):
            self.assertTrue(part[TARGET].tail(20).isna().all())
        prefix=d.iloc[:800]
        pd.testing.assert_frame_equal(make_features(prefix),x.iloc[:800])
        # Last feature value can't depend on future sensor observations.
        mutated=d.copy(); mutated.loc[mutated.index[800:],'indoor_temperature']=999
        pd.testing.assert_frame_equal(make_features(mutated).iloc[:800],x.iloc[:800])
        self.assertEqual(x.outdoor_temperature_lag_60.iloc[800],d.outdoor_temperature.iloc[780])

    def test_live_offline_feature_parity(self):
        raw=self.grid.reset_index()[['timestamp']+SENSORS]
        live=normalize_rows(raw,live=True)
        offline=normalize_rows(raw,live=False)
        pd.testing.assert_frame_equal(make_features(live),make_features(offline))

    def test_model_ready_is_finite(self):
        for path in (ROOT/'processed').glob('*_ready.csv'):
            d=pd.read_csv(path).drop(columns=['timestamp'])
            self.assertTrue(np.isfinite(d.to_numpy(dtype=float)).all(),path.name)

    def test_inference_and_attribution(self):
        result=infer_grid(self.grid.copy(),explain_predictions=True)
        self.assertFalse(result['command_sent'])
        self.assertEqual(result['forecast_model'],'forecast_live')
        self.assertTrue(np.isfinite(result['predicted_indoor_temperature_c']))
        for key in ['forecast_explanation','fault_explanation']:
            e=result[key]
            self.assertAlmostEqual(e['reference_score']+sum(v['contribution'] for v in e['contributions']),
                                   e['prediction'],places=4)
        with self.assertRaises(ValueError): infer_grid(self.grid.tail(3).copy())

    def test_database_and_api(self):
        # Use temporary copy, never connect to the real broker/hardware.
        import main
        from ml.api import make_router
        from fastapi import FastAPI
        with tempfile.TemporaryDirectory() as td:
            db=str(Path(td)/'sensor_data.db')
            shutil.copy2(ROOT/'sensor_data.db',db)
            with patch.dict(os.environ,{'CLIMATESENSE_CONTROL_TOKEN':'test-only-token'}), patch.object(main,'DATABASE',db),patch.object(main,'mqtt_connected',True),patch.object(main,'publish_ac_command',return_value=True):
                main.initialize_database()
                with sqlite3.connect(db) as conn:
                    columns={r[1] for r in conn.execute('pragma table_info(ac_commands)')}
                    self.assertTrue({'mqtt_sent','timestamp'}.issubset(columns))
                    before=conn.execute('select count(*) from sensor_data').fetchone()[0]
                # Exercise legacy schema with a mocked publish, no network.
                command=main.send_ac_command(main.ACCommandRequest(command='ON'),'test-only-token')
                self.assertEqual(command['status'],'success')
                self.assertEqual(main.get_ac_command_history(main.DEVICE_ID)['count'],1)
                with patch.object(main,'get_outdoor_temperature',return_value=30):
                    saved=main.save_sensor_data({'device_id':'room_01','indoor_temperature':29,
                        'indoor_humidity':45,'motion':True,'ac_power':False,'ac_temperature':24})
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute('select count(*) from sensor_data').fetchone()[0],before+1)
            app=FastAPI(); app.include_router(make_router(db,'room_01'))
            with TestClient(app) as client:
                self.assertEqual(client.get('/api/ml/status').status_code,200)
                raw=self.grid.reset_index()[['timestamp']+SENSORS]
                raw['timestamp']=raw.timestamp.astype(str)
                raw=raw.astype(object).where(raw.notna(),None)
                payload={'history':raw.to_dict('records'),
                         'schedule':{'lecture_scheduled':True,'minutes_to_next_lecture':15,'is_holiday':False}}
                response=client.post('/api/ml/predict',json=payload)
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['forecast_model'],'forecast_schedule')
                self.assertFalse(response.json()['command_sent'])
                self.assertEqual(client.post('/api/ml/predict',json={'history':payload['history'][-1:]}).status_code,422)
                # The DB contains a historical dataset and only one new row, not an hour of live history.
                self.assertIn(client.get('/api/ml/latest').status_code,[409,422])
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute('select count(*) from ac_commands').fetchone()[0],1)

if __name__=='__main__': unittest.main()
