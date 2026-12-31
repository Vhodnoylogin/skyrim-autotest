"""Generate a bounded stress staircase for a fresh QASmoke world."""
import argparse
import json

FORMS = {'cheese':'00064B33', 'actors':'000A91A0'}

def scenario(edition, kind, batch=4, rounds=3):
    if edition not in ('se','vr') or kind not in FORMS:
        raise ValueError('Invalid test target')
    if any(type(n)!=int or n<1 for n in (batch,rounds)) or rounds>10 or batch*rounds>128:
        raise ValueError('Choose up to 10 rounds and 128 total references')
    steps=[]
    def add(name,tool,checks=None,**args):
        step=dict(name=name,tool=tool,args=args,timeout=20)
        if checks:
            step['assert']=[dict(path=k,equals=v) for k,v in checks.items()]
        else:
            step['observe']=True
        steps.append(step)
    plan=dict(schemaVersion=1,requireSaveCustody=True,cell='QASmoke',steps=steps)
    if edition=='vr':
        plan.update(startMode='new-game',cell='RealmLorkhan')
        add('Travel','console',command='coc QASmoke')
        add('Arrival','wait',ms=9000)
    add('Verify room','inspect',{'playerLoaded':True,'cell.formId':'0x00032AE7'},kind='scene')
    add('Load order','inspect',kind='mods')
    for i in range(rounds+1):
        label=f'{kind} {batch*i}'
        if i:
            add('Create '+label,'console',action='exec',capture=True,command=f'player.placeatme {FORMS[kind]} {batch}')
        add('Settle '+label,'wait',ms=2000)
        add('Census '+label,'inspect',{'truncated':False},kind='refs',limit=1024,**(dict(radius=0,formType='Actor') if kind=='actors' else dict(radius=1200)))
        add('Reset '+label,'inspect',kind='draws',reset=True)
        add('Start '+label,'inspect',{'playerLoaded':True},kind='state')
        add('Measure '+label,'wait',ms=5000)
        add('End '+label,'inspect',{'playerLoaded':True},kind='state')
        add('Draws '+label,'inspect',kind='draws')
    return plan

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--edition',required=True,choices=['se','vr'])
    p.add_argument('--kind',required=True,choices=FORMS)
    p.add_argument('--batch',type=int,default=4)
    p.add_argument('--rounds',type=int,default=3)
    print(json.dumps(scenario(**vars(p.parse_args())),indent=2))
