"""Build a separate private lighting-pass diagnostic. Does not install or run Skyrim."""
import argparse
from pathlib import Path
import sys

GEOMETRY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GEOMETRY.parents[1] / 'plugin-sdk'))
import plugin


def build(output, toolchain):
    spec = plugin.load(GEOMETRY/'plugin.json')
    spec.update(id='autotest.geometry-pass', version='1.0.3', name='AutotestGeometryPass', provider='autotest_geometry_pass')
    project = output/'project'
    (project/'src/main').mkdir(parents=True)
    (project/'src/test').mkdir()
    plugin.save(project/'plugin.json', spec)
    for entry, source in [('main/Plugin.cpp', 'main/Plugin.cpp'), ('test/test.cpp', 'diagnostic/GpuTest.cpp')]:
        path = (GEOMETRY/'src'/source).as_posix()
        (project/'src'/entry).write_text(f'#define AUTOTEST_GEOMETRY_PASS\n#include "{path}"\n', encoding='utf-8')
    dll = plugin.build(project, output/'build', toolchain, tests=True)
    for edition in ('se', 'vr'):
        plugin.prepare(project, dll, output/edition, edition)
    print(dll, plugin.digest(dll))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--toolchain', type=Path, required=True)
    args = parser.parse_args()
    build(args.output.resolve(), args.toolchain)
