"""Validate observed populations and compare draw intervals to the baseline."""
import json
import math
import sys
from pathlib import Path
from stress import FORMS

if not (Path(__file__).parent/'report.py').exists():
    sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'riften'))
from report import read_run, require

def summarize(steps):
    output=[]
    prior=set()
    for name,row in steps.items():
        if not name.startswith('Census '):
            continue
        _,kind,target=name.split()
        requested=int(target)
        require(row['truncated'] is False and row['count']==row['returned']==len(row['refs']), 'Partial census')
        ids={r['formId'] for r in row['refs'] if r.get('baseForm')=='0x'+FORMS[kind]}
        if not output:
            require(requested==0,'No baseline')
            baseline=ids
        created=ids-baseline
        require(len(created)==requested and prior<=created and all(i.startswith('0xFF') for i in created),
                'Unverified population at '+name)
        prior=created
        draws=steps['Draws '+name[7:]]
        require(not draws['hooksReplaced'] and draws['frames']>0 and draws['seconds']>=4.5 and
                all(math.isfinite(draws[k]) and draws[k]>0 for k in ('fps','frameMs')), 'Draw timing unavailable')
        output.append(dict(kind=kind,created=requested,fps=draws['fps'],frameMs=draws['frameMs']))
    require(len(output)>1,'No measured batches')
    return output

if __name__=='__main__':
    print(json.dumps(summarize(read_run(sys.argv[1])),indent=2))
