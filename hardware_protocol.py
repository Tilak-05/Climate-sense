"""Shared backend contract for ClimateSense ESP32 firmware v3."""
from __future__ import annotations
import re
from typing import Optional, Literal
from pydantic import BaseModel, Field, StrictBool, StrictInt, model_validator
ID_MAX=2147483647
COMMAND_TTL_S=45
TEMP_MIN=17
TEMP_MAX=32

class ACCommandRequest(BaseModel):
    device_id:str='room_01'
    command:str=Field(description='ON, OFF, TEMP_UP, TEMP_DOWN, SET_TEMP:24, ON:24, OFF:24, or SET_STATE')
    ac_power:Optional[StrictBool]=None
    ac_temperature:Optional[StrictInt]=None
    @model_validator(mode='after')
    def valid(self):
        self.command=self.command.strip().upper()
        if self.command=='SET_STATE':
            if self.ac_power is None or self.ac_temperature is None or not TEMP_MIN<=self.ac_temperature<=TEMP_MAX:
                raise ValueError('SET_STATE requires bool ac_power and integer ac_temperature 17–32')
        elif self.command in {'ON','OFF','TEMP_UP','TEMP_DOWN'} or re.fullmatch(r'(?:SET_TEMP|ON|OFF):(?:17|18|19|2[0-9]|30|31|32)',self.command):
            if self.ac_power is not None or self.ac_temperature is not None:
                raise ValueError('Use SET_STATE for structured power and temperature')
        else: raise ValueError('Invalid AC command or absolute setpoint')
        return self

def payload(req,command_id,issued_at_epoch):
    if isinstance(command_id,bool) or not isinstance(command_id,int) or not 0<command_id<=ID_MAX:
        raise ValueError('Command ID outside firmware range')
    data={'device_id':req.device_id,'command_id':command_id,'command':req.command,
          'source':'manual','issued_at_epoch':int(issued_at_epoch),
          'expires_at_epoch':int(issued_at_epoch)+COMMAND_TTL_S}
    if req.command=='SET_STATE':
        data.update(ac_power=req.ac_power,ac_temperature=req.ac_temperature)
    return data

class CommandAck(BaseModel):
    device_id:str
    command_id:StrictInt=Field(gt=0,le=ID_MAX)
    status:Literal['ir_sent','rejected','ir_failed','duplicate_unknown']
    reason:str=Field(max_length=256)
    ac_state_known:StrictBool
    ac_power:Optional[StrictBool]=None
    ac_temperature:Optional[StrictInt]=Field(default=None,ge=TEMP_MIN,le=TEMP_MAX)
    manual_override_remaining_s:StrictInt=Field(default=0,ge=0,le=1200)
    firmware_version:Optional[str]=Field(default=None,max_length=64)
    @model_validator(mode='after')
    def consistent(self):
        if self.ac_state_known and (self.ac_power is None or self.ac_temperature is None):
            raise ValueError('Known AC state requires reported power and setpoint')
        if not self.ac_state_known and (self.ac_power is not None or self.ac_temperature is not None):
            raise ValueError('Unknown AC state cannot be acknowledged as known')
        return self

def metadata(data):
    """Optional fields enable old firmware to collect data, but unknown stays unknown."""
    known=data.get('ac_state_known')
    if known is not None and type(known) is not bool: raise ValueError('ac_state_known must be boolean')
    source=data.get('ac_state_source')
    if source is not None and (not isinstance(source,str) or len(source)>64): raise ValueError('Invalid ac_state_source')
    remaining=data.get('manual_override_remaining_s')
    if remaining is not None and (type(remaining) is not int or not 0<=remaining<=1200):
        raise ValueError('Invalid manual_override_remaining_s')
    last_id=data.get('last_command_id')
    if last_id is not None and (type(last_id) is not int or not 0<=last_id<=ID_MAX): raise ValueError('Invalid last_command_id')
    version=data.get('firmware_version')
    if version is not None and (not isinstance(version,str) or len(version)>64): raise ValueError('Invalid firmware_version')
    return (None if known is None else int(known),source,remaining,last_id,version)

SENSOR_ADDITIONS={'ac_state_known':'INTEGER','ac_state_source':'TEXT','manual_override_remaining_s':'INTEGER',
                  'last_command_id':'INTEGER','firmware_version':'TEXT'}
COMMAND_ADDITIONS={'desired_ac_power':'INTEGER','desired_ac_temperature':'INTEGER','issued_at_epoch':'INTEGER',
                   'expires_at_epoch':'INTEGER','ack_status':'TEXT','ack_reason':'TEXT','ack_timestamp':'TEXT',
                   'ack_ac_state_known':'INTEGER','ack_ac_power':'INTEGER','ack_ac_temperature':'INTEGER',
                   'ack_manual_override_remaining_s':'INTEGER','ack_firmware_version':'TEXT'}
def migrate(conn):
    for table,columns in [('sensor_data',SENSOR_ADDITIONS),('ac_commands',COMMAND_ADDITIONS)]:
        present={r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        for name,kind in columns.items():
            if name not in present: conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {kind}')

def record_ack(conn,raw,device_id,timestamp):
    ack=CommandAck.model_validate(raw)
    if ack.device_id!=device_id: return False
    # Actual terminal result wins; a late duplicate never erases it. A duplicate
    # without original acknowledgement remains unknown and can be upgraded.
    cur=conn.execute('''UPDATE ac_commands SET ack_status=?,ack_reason=?,ack_timestamp=?,ack_ac_state_known=?,
          ack_ac_power=?,ack_ac_temperature=?,ack_manual_override_remaining_s=?,ack_firmware_version=?
          WHERE id=? AND device_id=? AND issued_at_epoch IS NOT NULL
            AND (ack_status IS NULL OR (ack_status='duplicate_unknown' AND ?!='duplicate_unknown'))''',
          (ack.status,ack.reason,timestamp,int(ack.ac_state_known),None if ack.ac_power is None else int(ack.ac_power),
           ack.ac_temperature,ack.manual_override_remaining_s,ack.firmware_version,
           ack.command_id,device_id,ack.status))
    return cur.rowcount==1
