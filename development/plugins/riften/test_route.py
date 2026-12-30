import unittest
from report import intervals
from route import scenario

class RouteTest(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(intervals([0,10000,20000,29999,30000])['intervals'],3)
        for times in ([0,1,2],[0,2,1,30000],[0,0,30000],[1,2,30000],[0,float('nan'),30000]):
            with self.assertRaises(ValueError):
                intervals(times)

    def test_plan(self):
        for edition in ['se','vr']:
            plan=scenario(edition=edition)
            steps=plan['steps']
            self.assertEqual(len({s['name'] for s in steps}),len(steps))
            self.assertFalse(any(s['tool']=='menu' for s in steps))
            self.assertFalse(any(s['tool'].startswith('capture') for s in steps))
            self.assertEqual(sum(s['args']['ms'] for s in steps if s['name'].startswith('Travel ') and s['tool']=='wait'),30000)
            self.assertEqual(plan.get('startMode')=='new-game',edition=='vr')
