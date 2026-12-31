import unittest
from stress import scenario
from analyze import summarize

class StressTest(unittest.TestCase):
    def test_bounds(self):
        for batch,rounds in [(0,2),(2,0),(13,10),(1,11),(1,True)]:
            with self.assertRaises(ValueError):
                scenario('se','cheese',batch,rounds)
        for edition in ('se','vr'):
            for kind in ('cheese','actors'):
                steps=scenario(edition,kind)['steps']
                self.assertEqual(sum(s['name'].startswith('Create ') for s in steps),3)
                census=next(step['args'] for step in steps if step['name'].startswith('Census'))
                if kind=='actors':
                    self.assertEqual((census['radius'],census['formType']),(0,'Actor'))
                self.assertEqual(len(steps),len({s['name'] for s in steps}))

    def test_measurement(self):
        steps={}
        clocks={}
        for n in (0,1):
            steps[f'Census cheese {n}']=dict(truncated=False,returned=n,count=n,
                refs=[dict(formId='0xFF000123',base=dict(formId='0x00064B33'))]*n)
            for label,t in [('Start',0),('End',5)]:
                key=f'{label} cheese {n}'
                steps[key]=dict(frame=t*60)
                clocks[key]=t*10**9
            steps[f'Draws cheese {n}']=dict(hooksReplaced=False,frames=300,seconds=5,fps=60,frameMs=16.67)
        self.assertEqual(summarize(steps,clocks)[1]['created'],1)
        steps['Census cheese 1']['refs'][0]['base']['formId']='0x00000007'
        with self.assertRaises(ValueError):
            summarize(steps,clocks)
