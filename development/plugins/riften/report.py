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


def coverage(timeline):
    rows = list(csv.reader(timeline['csv'].splitlines()))
    require(rows and rows.pop(0)==['frame','gameMs','autotest.riften.elapsedMs']
            and len(rows)==timeline['rows'], 'Missing samples')
    frames = [int(row[0]) for row in rows]
    gaps = [b-a-1 for a,b in zip(frames,frames[1:])]
    require(frames and all(gap>=0 for gap in gaps), 'Invalid frame sequence')
    return dict(rows=len(rows), missedFrames=timeline['missedFrames'],
                missingFrameIds=sum(gaps), largestGap=max(gaps,default=0),
                dropped=timeline['dropped']), rows


def frame_times(measurement,count):
    rows=measurement['framesNs']
    require(measurement['complete'] is True and len(rows)==count and 3<=count<=36000,
            'Incomplete native recording')
    require(all(type(f) is int and f>0 and type(ns) is int and ns>=0 for f,ns in rows)
            and all(b==a+1 and y>x for (a,x),(b,y) in zip(rows,rows[1:])),
            'Missing or reordered input frame')
    require(rows[0][1]==0 and rows[-2][1]<30_000_000_000<=rows[-1][1],
            'Incomplete native duration')
    return [ns/1e6 for _,ns in rows[:-1]]+[30000]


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
    details,rows=coverage(timeline)
    state=json.loads((Path(folder)/'state.json').read_bytes())
    if state['gameEdition']=='vr':
        measurement=steps['Frame clock']
        times=frame_times(measurement,status['samples'])
        frames=measurement['framesNs']
        probe_ids={int(row[0]) for row in rows}
        require(frames[0][0]>=min(probe_ids) and frames[-1][0]<=max(probe_ids),
                'Diagnostic window does not cover route')
        details['missingDuringRoute']=sum(f not in probe_ids for f,_ in frames)
        details=dict(source='BSGraphics.State.frameCount/input',rows=len(times),
                     firstFrame=frames[0][0],lastFrame=frames[-1][0],
                     missingFrameIds=0,diagnosticProbe=details)
    else:
        require(not any(details[key] for key in ('missedFrames','missingFrameIds','dropped')),
                'Unusable probe recording '+json.dumps(details))
        for sample in [steps['Sample'],steps['Stop'],timeline]:
            require(sample['recordingId']==1 and sample['names']==['autotest.riften.elapsedMs']
                    and sample['missedFrames']==sample['dropped']==0,'Incomplete or foreign recording')
        require(len(rows)==steps['Stop']['rows'],'Changed probe length')
        taken=[(int(frame),float(t)) for frame,_,t in rows if t]
        require(len(taken)==status['samples'] and all(y[0]==x[0]+1 for x,y in zip(taken,taken[1:])),
                'Interrupted clock')
        times=[t for _,t in taken]
    draws=steps['Draws']
    require(draws['frames']>0 and draws['fps']>0,'Rendering window unavailable')
    settings = {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (Path(folder)/'test-profile').glob('*.ini') if p.is_file()}
    require(settings and state['id']==Path(folder).name, 'Missing run identity or settings')
    return dict(settingsSha256=settings,profileSha256=state['preflight']['profileHashes'],
                run=Path(folder).name,edition=state['gameEdition'],scenarioSha256=state['scenarioHash'],
                coverage=details,engine=intervals(times),
                hooksReplaced=draws['hooksReplaced'],
                present=None if draws['hooksReplaced'] else {key:draws[key] for key in ('frames','seconds','fps','frameMs')},
                loadOrder=steps['Load order'],environment=scene,camera=steps['Check camera'])

if __name__=='__main__':
    import sys
    try:
        print(json.dumps(report(sys.argv[1]),indent=2))
    except (ValueError, KeyError, OSError, IndexError, TypeError) as exc:
        sys.exit('Rejected benchmark: '+str(exc))

