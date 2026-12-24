# Checkout and portable paths

Python 3.11+ with the standard library suffices for the executor and offline tests.
The checkout keeps the graph and historical verification inputs in architecture/.
Historical source references use the paths at their recorded revision.

The operating guides, dependencies.json, native staging lists and xmake projects
use the portable tree. Use a fresh portable extraction for those recipes.
For source work the equivalent checkout paths are below.

| Portable | Checkout |
| --- | --- |
| skyrim_autotest, native, integrations, agent-kit | development/src/main/ |
| tests | development/src/test/tests/ |
| tools/polygon/test_*.py | development/src/test/polygon/ |
| tools, docs | development/ |

Run from the checkout root in PowerShell. Choose new external output directories.

    python -I -B run.py --help
    python -I -B development/tools/run_tests.py
    python -B development/tools/build_distribution.py --output C:/TestBench/dist
    python -I -B development/tools/check_distribution.py --distribution C:/TestBench/dist --work C:/TestBench/check

In a portable extraction omit the development/ prefix before tools/.
The wheel supplies the executor. Build scripts and native inputs belong to
the portable source distribution. Keep dependencies and generated files outside Git.
