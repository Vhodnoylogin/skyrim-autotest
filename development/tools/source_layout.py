"""Locate portable members in a checkout or an extracted distribution."""
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
CHECKOUT = (DEV / 'src/main/skyrim_autotest').is_dir()
ROOT = DEV.parent if CHECKOUT else DEV
MAIN = DEV / 'src/main' if CHECKOUT else DEV
TEST = DEV / 'src/test' if CHECKOUT else DEV


def source(name):
    folder = name.split('/', 1)[0]
    if folder in ('native', 'skyrim_autotest', 'integrations', 'agent-kit'):
        return MAIN / name
    if folder in ('docs', 'tools'):
        return DEV / name
    if folder == 'tests':
        return TEST / name
    return ROOT / name
