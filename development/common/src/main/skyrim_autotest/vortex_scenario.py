"""Small, explicit world checks for a dedicated Vortex deployment."""
import json
import time
from .semantic_companion import assertion_results, validate_assertion


def read(path):
    plan=json.loads(path.read_bytes())
    if (plan.get('schemaVersion')!=1 or plan.get('cell')!='QASmoke' or
            set(plan)-{'schemaVersion','cell','steps','name','requireSaveCustody'} or
            plan.get('requireSaveCustody') is not True):
        raise ValueError('Expected a disposable QASmoke plan')
    steps=plan['steps']
    if not isinstance(steps,list) or not 1<=len(steps)<=64:
        raise ValueError('Expected 1 to 64 checks')
    names=set()
    for step in steps:
        name=step['name']
        if (not isinstance(name,str) or not name.strip() or name in names or
                set(step)-{'name','tool','args','assert'} or step['tool']!='inspect' or
                set(step['args'])!={'kind'} or step['args']['kind'] not in ('scene','mods','state') or
                not isinstance(step['assert'],list) or not step['assert']):
            raise ValueError('Only named, asserted scene, mods and state inspections are supported')
        names.add(name)
        for rule in step['assert']:
            validate_assertion(rule)
    return steps


def execute(steps,tool):
    menus=tool('menu',action='list')
    if menus['messageBoxOpen']:
        raise RuntimeError('Resolve the startup prompt first')
    if 'CalibrationOptionMenu' in menus['openMenus']:
        if tool('inspect',kind='scene')['cell']['editorId']!='VRPlayroom01':
            raise RuntimeError('Unexpected calibration scene')
        tool('menu',action='close',name='CalibrationOptionMenu')
        time.sleep(3)
    if tool('menu',action='list')['messageBoxOpen']:
        raise RuntimeError('Startup prompt after calibration')
    tool('console',action='exec',command='coc QASmoke')
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        time.sleep(1)
        scene=tool('inspect',kind='scene')
        if scene.get('playerLoaded') and (scene.get('cell') or {}).get('formId')=='0x00032AE7':
            break
    else:
        raise TimeoutError('QASmoke not ready')
    rows=[]
    for step in steps:
        result=tool('inspect',**step['args'])
        checks=assertion_results(result,step['assert'])
        rows.append(dict(name=step['name'],result=result,checks=checks))
        if not all(x['passed'] for x in checks):
            return dict(passed=False,steps=rows)
    return dict(passed=True,steps=rows)
