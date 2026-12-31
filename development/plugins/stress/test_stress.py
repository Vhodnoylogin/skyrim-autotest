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
                self.assertEqual(len(steps),len({s['name'] for s in steps}))

    def test_measurement(self):
        steps={}
        for n in (0,1):
            steps[f'Census cheese {n}']=dict(truncated=False,returned=n,count=n,
                refs=[dict(formId='0xFF000123',baseForm='0x00064B33')]*n)
            steps[f'Draws cheese {n}']=dict(hooksReplaced=False,frames=300,seconds=5,fps=60,frameMs=16.67)
        self.assertEqual(summarize(steps)[1]['created'],1)
        steps['Census cheese 1']['refs'][0]['baseForm']='0x00000007'
        with self.assertRaises(ValueError):
            summarize(steps)
