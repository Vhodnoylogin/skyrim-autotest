"""Map portable archive members to the module that owns each input."""
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
CHECKOUT = not (DEV / 'skyrim_autotest').is_dir()
ROOT = DEV.parent if CHECKOUT else DEV
BUILD = DEV / 'tools/build' if CHECKOUT else DEV
MAIN = DEV / 'common/src/main' if CHECKOUT else DEV
TEST = DEV / 'common/src/test' if CHECKOUT else DEV
SE_MAIN = DEV / 'autotest/src/main' if CHECKOUT else DEV
SE_TEST = DEV / 'autotest/src/test' if CHECKOUT else DEV
VR_MAIN = DEV / 'autotest-vr/src/main' if CHECKOUT else DEV
VR_TEST = DEV / 'autotest-vr/src/test' if CHECKOUT else DEV
POLYGON = DEV / 'polygon/src/main' if CHECKOUT else DEV / 'tools/polygon'
POLYGON_TEST = DEV / 'polygon/src/test' if CHECKOUT else POLYGON


def source(name):
    if name.startswith('tools/polygon/'):
        return POLYGON / name.removeprefix('tools/polygon/')
    if name in ('dependencies.json', 'pyproject.toml', 'run.py', 'skyrim-autotest.cmd'):
        return BUILD / name
    folder = name.split('/', 1)[0]
    if folder in ('native', 'tests'):
        common, se, vr = (MAIN, SE_MAIN, VR_MAIN) if folder == 'native' else (TEST, SE_TEST, VR_TEST)
        for module in (se, vr):
            if (module / name).is_file():
                return module / name
        return common / name
    if folder in ('skyrim_autotest', 'integrations', 'agent-kit'):
        return MAIN / name
    if folder in ('docs', 'tools'):
        return DEV / name
    return ROOT / name


def portable_doc(raw):
    return (raw.replace(b'(../common/src/main/', b'(../')
            .replace(b'(../autotest-vr/src/main/', b'(../')
            .replace(b'(../polygon/src/main/', b'(../tools/polygon/')
            .replace(b'(../tools/build/dependencies.json)', b'(../dependencies.json)'))
