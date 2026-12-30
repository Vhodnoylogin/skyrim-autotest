"""Discover the executor and operator suites in separate Python processes."""
from pathlib import Path
import subprocess
import sys
import unittest


def main():
    tools = Path(__file__).resolve().parent
    sys.path.insert(0, str(tools))
    from source_layout import CHECKOUT, DEV, MAIN, TEST, POLYGON, POLYGON_TEST, SE_TEST, VR_TEST
    suites = {'executor': TEST / 'tests',
              'polygon': POLYGON_TEST}
    if CHECKOUT:
        suites['se'] = SE_TEST / 'tests'
        suites['vr'] = VR_TEST / 'tests'
        suites['world-state'] = DEV / 'plugins/world-observer/tests'
        suites['video'] = DEV / 'plugins/video/src/test'
    for name in ('plugin-sdk', 'plugins/physics-evidence'):
        directory = DEV / name / 'src/test'
        if CHECKOUT or directory.is_dir():
            suites[directory.parents[1].name] = directory
    if len(sys.argv) == 1:
        codes = [subprocess.call([sys.executable, '-I', '-B', __file__, name]) for name in suites]
        return int(any(codes))
    directory = suites[sys.argv[1]]
    sys.path[:0] = [str(MAIN), str(DEV), str(TEST), str(POLYGON), str(TEST / 'tests'),
                    str(SE_TEST / 'tests'), str(VR_TEST / 'tests')]
    suite = unittest.defaultTestLoader.discover(str(directory))
    return int(not unittest.TextTestRunner(verbosity=0).run(suite).wasSuccessful())


if __name__ == '__main__':
    raise SystemExit(main())
