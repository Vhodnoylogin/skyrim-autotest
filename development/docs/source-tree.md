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


## Windows x64 Nexus packages

Build these from the checkout. The normal portable and wheel remain developer
artifacts. Keep the two public archives separate. Use a fresh output directory
and the original [CPython 3.14.11 Windows embeddable package (64-bit)](https://www.python.org/downloads/release/python-31411/).
The builder checks the Python release digest before opening it, verifies the
portable distribution against the supplied manifest digest, assembles each
edition without the legacy semi-test pack and reads back every compressed file.

```powershell
$dist = 'C:\TestBench\dist'
$pin = (Get-FileHash "$dist\manifest.json" -Algorithm SHA256).Hash.ToLowerInvariant()
python -I -B development/tools/build/build_nexus.py --distribution $dist --manifest-sha256 $pin --python-zip C:\TestBench\python-3.14.11-embed-amd64.zip --output C:\TestBench\nexus
```

For a distribution received from another builder use the digest from that
builder's verified record. Keep the build output JSON with the two ZIP hashes.
Add `--dashboard` in a separate invocation with a fresh output directory
to produce the standalone SE + VR installation. Extract it once, outside
all MO2 installations. Follow [the shared queue instructions](launch-dashboard.md).
The MO2 packages omit deferred speech and player assistance. The developer
distributions retain the manual scene and morph qualification scripts,
Polygon mapping and the launch board reset tool. `runtimeSourceSha256` identifies the delivered executor files.
`executorSourceSha256` identifies the complete portable source catalogue,
including the deferred implementation, for reproducible developer builds.

The archive root is `SKSE/SkyrimAutotest/`. Compare each ZIP against
`SHA256SUMS.txt`, extract into separate fresh folders, then run
`Autotest.cmd guide --json`, `Autotest.cmd dashboard list --json` and `Polygon.cmd --help`.
Compare the queue path with the external Launch Queue installation.
Check the edition, available examples and rejection of the opposite
edition. Verify that only script and agent are listed and that both Polygon
and the assist connection return deferred without creating settings. The Python runtime stays unchanged with `python/LICENSE.txt`.
The virtual driver and its third-party sources, private configurations, speech
models and game data remain external. See [the install guide](nexus.md).
