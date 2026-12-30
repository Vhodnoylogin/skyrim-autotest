"""Offline integrity checks for the recorder. Never open a capture device here."""
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'main'))
import AutotestVideo as worker


class RecorderTests(unittest.TestCase):
    def test_no_secondary_capture_source(self):
        settings = dict(ffmpeg=dict(path='ffmpeg.exe'),fps=60,width=1920,height=1080,maxMiB=512,maxSeconds=300)
        for codec in ['libx264','h264_nvenc']:
            args=worker.capture_command(dict(settings,codec=codec),123456,Path('clip.mp4'),(960,960))
            self.assertIn('-an',args)
            self.assertNotIn('-i',args)
            self.assertIn(codec,args)
            graph=args[args.index('-filter_complex')+1]
            self.assertIn('width=1080:height=1080:',graph)
            self.assertIn('pad=1920:1080:(ow-iw)/2:(oh-ih)/2',graph)
            for s in ('hwnd=123456:', 'capture_cursor=0','capture_border=0','display_border=0'):
                self.assertIn(s,graph)
            for s in ('monitor_idx','hmonitor','window_title','window_exe','window_class'):
                self.assertNotIn(s,graph)
        for hwnd in (0,-1,None,True,2**64):
            with self.assertRaises(ValueError):
                worker.capture_command(settings, hwnd, Path('clip.mp4'), (960,540))

    def test_fit_with_even_pixels_including_vr_mirror(self):
        for size, expected in [((1512,1512),(720,720)), ((1920,1080),(1280,720)),
                               ((3440,1440),(1280,534)), ((961,1301),(530,720))]:
            self.assertEqual(worker.fit(size,1280,720),expected)

    def test_frame_integrity_and_tail(self):
        clock = worker.Clock()
        clock.observed = [0, 33_330_000, 67_000_000, 91_100_000]
        self.assertEqual(clock.check_packets(clock.observed),0)
        self.assertEqual(clock.check_packets([0,33_333_000,67_000_000]),1)
        for actual in ([],[0,33_330_000], [0,67_000_000,91_100_000], [1,2,3,4,5]):
            with self.assertRaisesRegex(ValueError, 'disagree'):
                clock.check_packets(actual)

    def test_read_integer_pts_and_index_in_the_encoded_timeline(self):
        clock = worker.Clock()
        clock.earliest -= worker.NS
        clock.track(io.BytesIO(
            b'[Parsed_showinfo_1 @ 1234] config in time_base: 1/10000000, frame_rate: 60/1\n'
            b'[Parsed_showinfo_1 @ 1234] n: 0 pts: 0 pts_time:0\n'
            b'[Parsed_showinfo_1 @ 1234] n: 1 pts: 168120 pts_time:0.0168\n'
            b'[Parsed_showinfo_1 @ 1234] n: 2 pts: 333000 pts_time:0.0333\n'))
        self.assertEqual(clock.observed,[0,16_812_000,33_300_000])
        clock.arrivals=[10,20,40]
        marks=[dict(monotonicNs=t) for t in [1,15,21,40]]
        index=clock.index(marks,clock.observed[:2])
        self.assertEqual([m['frameIndex'] for m in index['marks']],[0,0,1,1])
        self.assertTrue(marks[0]['beforeFirstObservation'])
        self.assertEqual(marks[-1]['ptsNs'],16_812_000)

    def test_quality(self):
        block=bytes(64*36)
        light=b'\x60'*len(block)
        for data,state in [(b'','tooShort'),(block,'tooShort'),(block*5,'black'),
                           (light*4,'static'),(light+block+light,'ok')]:
            self.assertEqual(worker.quality_report(data)['quality'],state)
        with self.assertRaises(ValueError):
            worker.quality_report(light[:-1])


if __name__ == '__main__':
    unittest.main()
