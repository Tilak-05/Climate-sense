"""Backend protocol/ack, security, unknown state and remote override tests; offline."""
from __future__ import annotations
import json, os, sqlite3, tempfile, shutil, unittest, time
from pathlib import Path
from unittest.mock import Mock, patch
import pandas as pd
from pydantic import ValidationError
from fastapi import HTTPException, FastAPI
from fastapi.testclient import TestClient
from hardware_protocol import ACCommandRequest, payload, record_ack, ID_MAX
from ml.features import normalize_rows, eligible
from control.api import history_from_db
ROOT=Path(__file__).resolve().parents[1]

class HardwareTests(unittest.TestCase):
    def test_contract(self):
        for t in range(17,33):
            for c in ['ON','OFF','SET_TEMP']:
                self.assertEqual(ACCommandRequest(command=f'{c}:{t}').command,f'{c}:{t}')
            request=ACCommandRequest(command='SET_STATE', ac_power=True, ac_temperature=t)
            message=payload(request,1,1800000000)
            self.assertEqual(message['ac_temperature'],t)
            self.assertEqual(message['expires_at_epoch']-message['issued_at_epoch'],45)
            self.assertEqual(message['source'],'manual')
        for invalid in ['SET_TEMP:16','ON:33','SET_TEMP:24.5','OFF:0','STATUS']:
            with self.assertRaises(ValidationError): ACCommandRequest(command=invalid)
        with self.assertRaises(ValidationError): ACCommandRequest(command='SET_STATE',ac_power=True,ac_temperature=24.5)
        with self.assertRaises(ValidationError): ACCommandRequest(command='SET_STATE',ac_power='true',ac_temperature=24)
        with self.assertRaises(ValueError): payload(request,ID_MAX+1,1800000000)
    def test_unknown_state_is_not_imputed_as_off(self):
        d=normalize_rows(pd.DataFrame([{'timestamp':'2026-12-26T08:00:00+05:30',
             'indoor_temperature':29,'indoor_humidity':45,'motion':0,'ac_power':0,
             'ac_temperature':24,'ac_state_known':False,'outdoor_temperature':30}]))
        self.assertTrue(pd.isna(d.ac_power.iloc[0]))
        self.assertFalse(eligible(d).iloc[0])
    def test_backend_end_to_end_mock(self):
        import main
        with tempfile.TemporaryDirectory() as tmp:
            db=str(Path(tmp)/'test.db'); shutil.copy2(ROOT/'sensor_data.db',db)
            client=Mock(); client.publish.return_value.rc=0
            with patch.object(main,'DATABASE',db),patch.object(main,'mqtt_client',client),patch.object(main,'mqtt_connected',True),patch.dict(os.environ,{'CLIMATESENSE_CONTROL_TOKEN':'test-token'}):
                main.initialize_database()
                with self.assertRaises(HTTPException) as e: main.send_ac_command(ACCommandRequest(command='ON'),'incorrect')
                self.assertEqual(e.exception.status_code,401)
                self.assertEqual(client.publish.call_count,0)
                # Exercise the actual FastAPI header/body contract without startup or live broker.
                http=TestClient(main.app)
                body={'device_id':'room_01','command':'SET_STATE','ac_power':True,'ac_temperature':18}
                self.assertEqual(http.post('/api/ac-command',json=body).status_code,401)
                self.assertEqual(http.post('/api/ac-command',headers={'x-control-token':'test-token'},json={**body,'ac_temperature':33}).status_code,422)
                response=http.post('/api/ac-command',headers={'x-control-token':'test-token'},json=body)
                self.assertEqual(response.status_code,200,response.text)
                result=response.json()
                http.close()
                self.assertEqual(client.publish.call_count,1)
                args,kw=client.publish.call_args
                self.assertEqual(args[0],'smartroom/room_01/command')
                self.assertFalse(kw['retain'])
                sent=json.loads(args[1]); self.assertEqual(sent['ac_temperature'],18)
                self.assertEqual(sent['command_id'],result['command_id'])
                self.assertFalse(result['physical_confirmation'])
                ack={'device_id':'room_01','command_id':result['command_id'],'status':'ir_sent',
                     'reason':'reported IR library transmission','ac_state_known':True,'ac_power':True,
                     'ac_temperature':18,'manual_override_remaining_s':1200,'firmware_version':'climatesense-3.0'}
                msg=Mock(topic=main.MQTT_ACK_TOPIC,payload=json.dumps(ack).encode())
                main.on_message(None,None,msg)
                history=main.get_ac_command_history('room_01')['commands'][0]
                self.assertEqual(history['ack_status'],'ir_sent')
                self.assertEqual(history['ack_ac_temperature'],18)
                self.assertFalse(history['physical_confirmation'])
                ack['status']='duplicate_unknown'
                main.on_message(None,None,Mock(topic=main.MQTT_ACK_TOPIC,payload=json.dumps(ack).encode()))
                self.assertEqual(main.get_ac_command_history('room_01')['commands'][0]['ack_status'],'ir_sent')
                with patch.object(main,'get_outdoor_temperature',return_value=29):
                    main.save_sensor_data({'device_id':'room_01','indoor_temperature':29,'indoor_humidity':45,
                         'motion':False,'ac_power':False,'ac_temperature':24,'ac_state_known':False,
                         'ac_state_source':'unknown_boot','manual_override_remaining_s':0,
                         'last_command_id':1,'firmware_version':'climatesense-3.0'})
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute('select ac_state_known from sensor_data order by id desc limit 1').fetchone()[0],0)
                    # Test device-reported override without relying on the recent command log.
                    conn.execute('delete from ac_commands')
                    end=pd.Timestamp.now(tz='UTC').floor('3min')
                    conn.execute('''INSERT INTO sensor_data(device_id,indoor_temperature,indoor_humidity,outdoor_temperature,
                             motion,ac_power,ac_temperature,timestamp,ac_state_known,manual_override_remaining_s)
                             VALUES (?,?,?,?,?,?,?,?,?,?)''',('room_01',29,45,30,0,0,24,end.isoformat(),1,1200))
                _, held=history_from_db(db,'room_01')
                self.assertTrue(held)
                with patch.dict(os.environ,{'CLIMATESENSE_CONTROL_TOKEN':''}):
                    with self.assertRaises(HTTPException) as e: main.send_ac_command(ACCommandRequest(command='OFF'),'')
                    self.assertEqual(e.exception.status_code,503)

if __name__=='__main__': unittest.main()
