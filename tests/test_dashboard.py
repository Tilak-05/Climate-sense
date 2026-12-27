"""Dashboard static routes, isolation, live freshness and demo inference."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from dashboard.api import make_router
from control.api import make_router as control_router

ROOT = Path(__file__).resolve().parents[1]

class DashboardTests(unittest.TestCase):
    def test_demo_isolation_and_real_plan(self):
        app = FastAPI()
        app.include_router(make_router(':memory:', 'room_01', lambda: {'mqtt_connected':True, 'control_configured':True}))
        app.include_router(control_router(':memory:', 'room_01'))
        with TestClient(app) as client:
            demo = client.get('/api/dashboard/snapshot?mode=demo')
            self.assertEqual(demo.status_code, 200)
            d = demo.json()
            self.assertEqual(d['mode'], 'demo')
            self.assertFalse(d['fresh'])
            self.assertEqual(len(d['history']), 61)
            self.assertNotIn('target_indoor_temp_60min', d['latest'])
            self.assertNotIn('fault_label', d['latest'])
            sc = d['schedule']
            result = client.post('/api/control/plan', json={
                'history':d['history'],
                'schedule':{k:sc[k] for k in ('lecture_scheduled','minutes_to_next_lecture','is_holiday')},
                'next_60min_known':True})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['action'], 'TURN_ON')
            self.assertFalse(result.json()['command_sent'])
            self.assertIsNotNone(result.json()['forecast_60min']['predicted_indoor_temperature_c'])
            self.assertEqual(client.get('/api/dashboard/snapshot?mode=other').status_code, 422)

    def test_live_fresh_and_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            db = str(Path(directory)/'test.db')
            shutil.copyfile(ROOT/'sensor_data.db', db)
            app = FastAPI()
            app.include_router(make_router(db, 'room_01', lambda: {'mqtt_connected':False,'control_configured':False}))
            with TestClient(app) as client, patch.dict(os.environ, {'CLIMATESENSE_TIMETABLE':''}):
                response = client.get('/api/dashboard/snapshot')
                self.assertEqual(response.status_code,200,response.text)
                s = response.json()
                self.assertFalse(s['fresh'])
                self.assertIsNotNone(s['latest'])
                self.assertIsNone(s['latest']['ac_state_known'])
                with sqlite3.connect(db) as conn:
                    conn.execute('INSERT INTO sensor_data(device_id,timestamp,indoor_temperature,indoor_humidity,outdoor_temperature,motion,ac_power,ac_temperature) VALUES(?,?,?,?,?,?,?,?)',
                                 ('room_01',datetime.now(timezone.utc).isoformat(),28,43,30,1,0,24))
                fresh = client.get('/api/dashboard/snapshot').json()
                self.assertTrue(fresh['fresh'])
                self.assertEqual(fresh['latest']['indoor_temperature'],28)
                self.assertFalse(fresh['mqtt_connected'])
                self.assertFalse(fresh['control_configured'])

    def test_static_http_and_api_root(self):
        import main
        # No startup: no writes to user's database, no MQTT connection.
        client = TestClient(main.app)
        try:
            self.assertEqual(client.get('/').json()['dashboard'],'/dashboard/')
            for route in ('/dashboard/','/dashboard/styles.css','/dashboard/app.js','/dashboard/assets/room.jpg','/dashboard/assets/manrope-latin.woff2'):
                res = client.get(route)
                self.assertEqual(res.status_code,200,route)
                self.assertGreater(len(res.content),100,route)
            self.assertIn('ClimateSense',client.get('/dashboard/').text)
        finally:
            client.close()

if __name__ == '__main__':
    unittest.main()
