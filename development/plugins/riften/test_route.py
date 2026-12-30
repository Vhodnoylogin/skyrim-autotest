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

    def test_lost_frames(self):
        from report import coverage
        data=dict(rows=3,missedFrames=1,dropped=0,
                  csv='frame,gameMs,autotest.riften.elapsedMs\n1,0,0\n2,10,10\n4,30,30')
        stats,_=coverage(data)
        self.assertEqual(stats['missingFrameIds'],1)
        with self.assertRaises(ValueError):
            coverage(dict(data,rows=4))

    def test_native_frames(self):
        from report import frame_times
        good=[[10,0],[11,15500000],[12,30000000001]]
        self.assertEqual(frame_times(dict(complete=True,framesNs=good),3),[0,15.5,30000])
        for mid in ([10,1],[12,2],[11,0],[11,30000000000],[11,1.0]):
            with self.assertRaises(ValueError):
                frame_times(dict(complete=True,framesNs=[good[0],mid,good[2]]),3)
