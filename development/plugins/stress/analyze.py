"""Validate observed populations and compare draw intervals to the baseline."""
import json
import math
import sys
from pathlib import Path
from stress import FORMS

if not (Path(__file__).parent/'report.py').exists():
    sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'riften'))
from report import read_run, require

def summarize(steps, clocks):
    output=[]
    prior=set()
    for name,row in steps.items():
        if not name.startswith('Census '):
            continue
        _,kind,target=name.split()
        requested=int(target)
        require(row['truncated'] is False and row['count']==row['returned']==len(row['refs']), 'Partial census')
        ids={r['formId'] for r in row['refs'] if (r.get('base') or {}).get('formId')=='0x'+FORMS[kind]}
        if not output:
            require(requested==0,'No baseline')
            baseline=ids
        created=ids-baseline
        require(len(created)==requested and prior<=created and all(i.startswith('0xFF') for i in created),
                'Unverified population at '+name)
        prior=created
        draws=steps['Draws '+name[7:]]
        start,end=('Start '+name[7:],'End '+name[7:])
        count=steps[end]['frame']-steps[start]['frame']
        dt=(clocks[end]-clocks[start])/1e9
        require(4.5<=dt<=7 and count>0,'Frame sample interrupted')
        output.append(dict(kind=kind,created=requested,engineFrames=count,seconds=dt,
                           engineHz=count/dt,meanIntervalMs=1000*dt/count,
                           presentFps=None if draws['hooksReplaced'] else draws['fps']))
    require(len(output)>1,'No measured batches')
    return output

if __name__=='__main__':
    folder=Path(sys.argv[1])
    clocks={}
    for f in folder.glob('scenario-step-steps-*.receipt.json'):
        row=json.loads(f.read_bytes())
        clocks[row['step']['name']]=(row['startedMonotonicNs']+row['finishedMonotonicNs'])//2
    print(json.dumps(summarize(read_run(folder),clocks),indent=2))
