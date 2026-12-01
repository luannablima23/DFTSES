import json
from app_fixed import DEFAULT_UNIDADES_DATA

for key, value in DEFAULT_UNIDADES_DATA.items():
    if value.get('inferiores'):
        if len(value['inferiores']) > 1 or (value['inferiores'] and value['inferiores'][0] != '-'):
            print(key, len(value['inferiores']))
