"""Start the portable executor from its own package."""
from pathlib import Path
import sys
from uuid import uuid4


root = Path(__file__).resolve().parent
if 'skyrim_autotest' in sys.modules:
    raise SystemExit('Start run.py in a fresh Python process')
source = root.parent.parent / 'autotest/src/main'
sys.path.insert(0, str(root if (root / 'skyrim_autotest').is_dir() else source))
# The package initializer installs its own loader for later imports. Bypass
# its cache too, using a namespace that does not exist and receives no writes.
old_prefix, old_dont_write = sys.pycache_prefix, sys.dont_write_bytecode
try:
    sys.pycache_prefix = str(root / ('.autotest-unused-cache-' + uuid4().hex))
    sys.dont_write_bytecode = True
    from skyrim_autotest.cli import main
finally:
    sys.pycache_prefix, sys.dont_write_bytecode = old_prefix, old_dont_write

raise SystemExit(main())
