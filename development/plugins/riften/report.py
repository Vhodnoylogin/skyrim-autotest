"""Read-only audit of an Autotest Riften run."""
import csv
import hashlib
import json
import math
import statistics
from pathlib import Path

def require(condition, message):
    if not condition:
        raise ValueError(message)

def read_run(folder):
    folder = Path(folder)
    result = json.loads((folder/'result.json').read_bytes())
    require(result['result']=='passed' and result['restored'] and not result['restoreErrors']
            and result['gameTermination']['exitCode']==0 and result['outcomes']['originalSaves']=='unchanged',
            'Run or cleanup failed')
    steps = {}
    for item in sorted(folder.glob('scenario-step-steps-*.receipt.json')):
        record = json.loads(item.read_bytes())
        name = record['step']['name']
        require(record['runId']==folder.name and record['status'] in ('observed','passed') and name not in steps,
                'Unexpected or repeated step')
        response = record['response']
        path = folder/response['file']
        require(path.resolve().parent==folder.resolve(), 'Response outside run')
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest()==response['sha256'], 'Changed response')
        steps[name] = json.loads(raw)
    return steps

def intervals(times):
    require(len(times)>=3 and times[0]==0 and times[-1]==30000, 'Incomplete route')
    gaps = [b-a for a,b in zip(times,times[1:])]
    require(all(math.isfinite(x) and x>0 for x in gaps),'Nonmonotonic route clock')
    # The final pose is clamped to 30 seconds. Exclude its partial interval.
    gaps = sorted(gaps[:-1])
    return dict(intervals=len(gaps),medianMs=statistics.median(gaps),
                p95Ms=gaps[math.ceil(len(gaps)*.95)-1],p99Ms=gaps[math.ceil(len(gaps)*.99)-1],
                maxMs=gaps[-1])


def report(folder):
    steps=read_run(folder)
    scene=steps['Environment']
    require(scene['worldspace']['formId']=='0x00016BB4' and scene['weather']['formId']=='0x0010E1F2'
            and 12<=scene['gameHour']<12.2, 'Uncontrolled environment')
    for name,data in steps.items():
        if name in ('Sample','Reset draws','Begin route','Draws','Stop','Destination','Environment','Check camera') or name.startswith('Travel '):
            require(not data.get('blockedBy'), 'Interrupted at '+name)
    for name,xyz in [('Check camera',(174305,-92649,11264)),('Destination',(174290,-100046,11620))]:
        camera=steps[name]
        require(camera['freeCamOwned'] and all(abs(camera['cam'+axis]-v)<1 for axis,v in zip('XYZ',xyz)),
                'Unexpected camera pose')
    require(steps['Restore camera']['freeCam'] is False,'Camera still active')
    status=steps['Route status']['result']
    require(status['routeState']=='done' and steps['Begin route']['armed'] is True,'Incomplete pass')
    timeline=steps['Timeline']
    for sample in [steps['Sample'],steps['Stop'],timeline]:
        require(sample['recordingId']==1 and sample['names']==['autotest.riften.elapsedMs']
                and sample['missedFrames']==sample['dropped']==0,'Incomplete or foreign recording')
    rows=list(csv.reader(timeline['csv'].splitlines()))
    require(rows.pop(0)==['frame','gameMs','autotest.riften.elapsedMs'] and
            len(rows)==timeline['rows']==steps['Stop']['rows'],'Missing samples')
    taken=[(int(frame),float(t)) for frame,_,t in rows if t]
    require(len(taken)==status['samples'] and all(y[0]==x[0]+1 for x,y in zip(taken,taken[1:])),
            'Interrupted clock')
    draws=steps['Draws']
    require(draws['frames']>0 and draws['fps']>0,'Rendering window unavailable')
    return dict(run=Path(folder).name,engine=intervals([t for _,t in taken]),
                hooksReplaced=draws['hooksReplaced'],
                present=None if draws['hooksReplaced'] else {key:draws[key] for key in ('frames','seconds','fps','frameMs')},
                loadOrder=steps['Load order'],environment=scene,camera=steps['Check camera'])

if __name__=='__main__':
    import sys
    print(json.dumps(report(sys.argv[1]),indent=2))

