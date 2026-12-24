# Checkout and portable paths

Python 3.11+ with the standard library suffices for the executor and offline tests.
The checkout keeps the graph and historical verification inputs in architecture/.
Historical source references use the paths at their recorded revision.

The operating guides, dependencies.json, native staging lists and xmake projects
use the portable tree. Use a fresh portable extraction for those recipes.
For source work the equivalent checkout paths are below.

| Portable | Checkout |
| --- | --- |
| skyrim_autotest, shared native sources, integrations, agent-kit | development/common/src/main/ |
| SE native observers, photography and SE DevBench inputs | development/autotest/src/main/native/ |
| VR native sources (capture, inventory, observation and device provenance) | development/autotest-vr/src/main/native/ |
| tests | development/{common,autotest,autotest-vr}/src/test/tests/ |
| tools/polygon | development/polygon/src/main/ |
| tools/polygon/test_*.py | development/polygon/src/test/ |
| run.py, skyrim-autotest.cmd, dependencies.json, pyproject.toml | development/tools/build/ |
| other tools, docs | development/ |

For direct native builds include both the common and edition-specific native/observation directories. The portable archive merges them.

The shared Python executor includes both editions and their packaged scenarios.
Keep it together so source evidence and resource discovery see the same package
in a checkout, a portable extraction and a wheel. The distribution builder
merges the module trees and places the launchers and packaging metadata at
the archive root. Use pyproject.toml from that extraction for setuptools.

Run from the checkout root in PowerShell. Choose new external output directories.

    python -I -B development/tools/build/run.py --help
    python -I -B development/tools/run_tests.py
    python -B development/tools/build_distribution.py --output C:/TestBench/dist
    python -I -B development/tools/check_distribution.py --distribution C:/TestBench/dist --work C:/TestBench/check

In a portable extraction use run.py at the root and tools/ for the scripts.
The wheel supplies the executor. Build scripts and native inputs belong to
the portable source distribution. Keep dependencies and generated files outside Git.
