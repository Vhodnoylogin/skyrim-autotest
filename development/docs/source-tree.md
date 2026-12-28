# Checkout and portable paths

Python 3.11+ with the standard library suffices for the executor and offline tests.
The checkout keeps the graph and historical verification inputs in architecture/.
Historical source references use the paths at their recorded revision.

The operating guides, dependencies.json, native staging lists and xmake projects
use the portable tree. Use a fresh portable extraction for those recipes.
For source work the equivalent checkout paths are below.

| Portable | Checkout |
| --- | --- |
| skyrim_autotest, shared native sources, agent-kit | development/common/src/main/ |
| SE native observers, photography and SE DevBench inputs | development/autotest/src/main/native/ |
| VR native sources (capture, inventory, observation and device provenance) | development/autotest-vr/src/main/native/ |
| tests | development/{common,autotest,autotest-vr}/src/test/tests/ |
| tools/polygon | development/polygon/src/main/ |
| tools/polygon/test_*.py | development/polygon/src/test/ |
| run.py, skyrim-autotest.cmd, dependencies.json, pyproject.toml | development/tools/build/ |
| other tools, docs | development/ |

For direct native builds include both the common and edition-specific native/observation directories. The portable archive merges them.

The checkout, portable ZIP and wheel support both editions. The release builder
selects Python modules and resources by role for standalone installations.
Keep the selected files together so the executor can verify its source. The distribution builder
merges the module trees and places the launchers and packaging metadata at
the archive root. Use pyproject.toml from that extraction for setuptools.

Run from the checkout root in PowerShell. Choose new external output directories.

    python -I -B development/tools/build/run.py --help
    python -I -B development/tools/run_tests.py
    python -B development/tools/build_distribution.py --output D:/TestBench/dist
    python -I -B development/tools/check_distribution.py --distribution D:/TestBench/dist --work D:/TestBench/check

In a portable extraction use run.py at the root and tools/ for the scripts.
The wheel supplies the executor. Build scripts and native inputs belong to
the portable source distribution. Keep dependencies and generated files outside Git.


## Windows x64 Nexus packages

Build these from the checkout. The normal portable and wheel remain developer
artifacts. Keep the two public archives separate. Use a fresh output directory
and the original [CPython 3.14.11 Windows embeddable package (64-bit)](https://www.python.org/downloads/release/python-31411/).
The builder checks the Python release digest before opening it, verifies the
portable distribution against the supplied manifest digest, assembles each
edition without the legacy audio capture pack and reads back every compressed file.
Build the [SE wait component](se-wait.md) first. Supply its output directory
with the exact DLL and CommonLib notices. The builder verifies all three
files and includes them only in SE. The separate dashboard build needs none
of these files.

```powershell
$dist = 'D:\TestBench\dist'
$pin = (Get-FileHash "$dist\manifest.json" -Algorithm SHA256).Hash.ToLowerInvariant()
python -I -B development/tools/build/build_nexus.py --distribution $dist --manifest-sha256 $pin --python-zip D:\TestBench\python-3.14.11-embed-amd64.zip --se-wait-dir D:\TestBench\se-wait --output D:\TestBench\nexus
```

For a distribution received from another builder use the digest from that
builder's verified record. Keep the build output JSON with the two ZIP hashes.
Add `--dashboard` in a separate invocation with a fresh output directory
to produce the standalone SE + VR installation. Extract it once, outside
all MO2 installations. Follow [the shared queue instructions](launch-dashboard.md).
The MO2 packages include Polygon text dialogue and the optional Speech Broker
client. Install the [voice worker](player-dialogue.md) separately if needed.
Developer distributions retain the older capture tools, Polygon mapping and
the launch board reset tool. They also supply the separate offline reviews of
archived saves, snapshots, SE movement and photos, and legacy plan drafts.
In the Nexus build receipt, `runtimeSourceSha256.se` and `runtimeSourceSha256.vr`
identify the delivered executor files for each edition. `executorSourceSha256`
identifies the full portable source catalogue for reproducible developer builds.

The archive root is `SKSE/SkyrimAutotest/`. Compare each ZIP against
`SHA256SUMS.txt`, extract into separate fresh folders, then run
`Autotest.cmd guide --json`, `Autotest.cmd dashboard list --json` and `Polygon.cmd --help`.
Compare the queue path with the external Launch Queue installation.
Check the edition, available examples and rejection of the opposite
edition. Verify `script`, `agent`, `assist` and `Polygon.cmd --help`. Confirm that
the voice client remains idle until explicitly selected. The embedded Python
runtime retains `python/LICENSE.txt`.
The virtual driver and its third-party sources, private configurations, speech
models and game data remain external. See [the install guide](nexus.md).

## Private test adapters

The normal SE and VR installs need none of these sources. For a mod-specific
test, use a trusted checkout of that mod plus a matching Autotest checkout or
full portable kit. Keep private runners outside MO2 and the game. Only compiled
SKSE plugins and their manifests use MO2 activation. The executor never imports
test code from the virtual game directory.

| Option or tool | Directory relative to the repositories folder | Purpose |
| --- | --- | --- |
| `--claw` | `claw/development/claw/test/python/autotest` | Presets, matrix capture, morph evaluation and manual scene tests |
| `--vrik` | `vrik/tests/autotest` | Native14, pose, slot observation and reconciliation |
| `--body --vrik` | `body-pouches/development/src/test/autotest` plus the VRIK directory | Classic Body Pouches settings, assignments and potion fixtures (separate from BP2 and VRIF) |
| `--speech` | `speechbroker/development/bridge/src/test/autotest` | Speech Broker commands and its recognized startup notice |
| standalone | `morphbench/development/src/test/game/plugins/semantic-companion` | Offline NIF and TRI checks |
| plugin | `morphbench/development/src/test/game/plugins/fsmp-frame` | FSMP constraint frames and cached values |
| plugin | `vr-interaction-framework/development/src/test/vrif-observer` | VRIF slot state, body pouches and fixture-specific checks |
| plugin | `morphbench/development/src/test/game/plugins/vfs-inputs` | Compare MorphBench inputs with actual game resources |

Read the README at the selected path for the fixtures and pins. Example for
CLAW from the Autotest checkout, using a new directory under an existing parent.

```powershell
$repos = 'C:\Repos'
$runner = 'C:\TestBench\claw-runner'
python -I -B development/tools/prepare_adapter.py --claw "$repos/claw/development/claw/test/python/autotest" --output $runner --check
if ($LASTEXITCODE -ne 0) { throw 'Adapter checks failed' }
python -I -B "$runner/run.py" --help
```

In the full portable kit run `tools/prepare_adapter.py` instead. Pass each
option its own path. The builder records the selected source hashes in
`test-sources.json`. Use a fresh output after changing sources. Inspect
`native14.md` and `native14-live.md` inside the VRIK adapter before using its
diagnostics. Run MorphBench tools from their own directories. For a managed
game test use `run --requester NAME` with the shared Launch Queue, without
an extra external ticket. Offline adapter checks start neither MO2 nor Skyrim.

### Register a private Python adapter

Use this developer route only for runner-side orchestration. For game data
use a [native observer](plugin-api.md) with a manifest and VFS activation.
Keep a trusted directory in the consuming project with `plugin.py`,
`adapter/` and `checks/test_*.py`. The adapter files are siblings of the
executor modules in the assembled copy. Relative imports refer to that copy.

```python
# plugin.py in a trusted test repository
PLUGIN = {'id': 'demo', 'modules': ['demo_reader'], 'requires': []}

from . import demo_reader
SELECTORS = {'observation': (demo_reader,)}
```

The literal declaration lists only the Python modules to copy from `adapter/`.
Choose unique lowercase identifiers with letters, digits and underscores,
starting with a letter. Supply each entry in `requires` as a separate plugin.
A reader declares `READS`, `ACTIONS`, `EDITIONS`, `validate` and the appropriate
`observe` or `perform` implementation. Match the existing platform signatures.
A dedicated local tool uses `test.<id>` and must implement configuration,
request checks, module pins and execution. `native14` is the VRIK legacy name.

```powershell
python -I -B development/tools/prepare_adapter.py --plugin C:/Repos/demo/tests/autotest --output C:/TestBench/demo-01 --check
```

Repeat `--plugin` for other roots. The named options in the table are aliases.
Assembly parses the literal header without executing the plugin. The checks and
runner **do** execute these trusted sources. Review them first. Use the output
only if the command succeeds. The installer never reads these Python sources
through MO2. Shared modules, selector names and policies cannot be replaced.
