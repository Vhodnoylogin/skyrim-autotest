# Run Skyrim Autotest on your own PC

Choose Skyrim Special Edition (SE/AE) or Skyrim VR. Either edition provides the
same public workflow, with controls and providers appropriate to the edition.

| Capability | What the executor does |
| --- | --- |
| Player control | Sends game input such as keyboard/mouse in SE or controller input in VR. Use `platform` input operations appropriate to the edition. |
| Scene control | Uses DevBench to set up or change the scene, for example through a supported `object.perform` operation or typed Papyrus call. |
| World observations | Returns structured game data through `inspect`, `world.read` and configured observers. |
| Session lifecycle | Prepares an isolated MO2 profile, launches Skyrim, runs the scenario, closes the owned game and restores the environment. |
| Model integration | A model with a local command tool can write a JSON scenario, run it and read the structured results. |

The optional semi-test pack adds human handoff, text and voice to the same
executor. The features available in a particular scenario depend on its Skyrim
runtime, input route and native providers.

## Install and configure

Install Windows Python 3.11+, your edition of Skyrim and SKSE, Mod Organizer 2,
MO2 API Bridge and a matching DevBench 1.39.0+ build. MO2 API Bridge must support
guarded launch and operation readback. VR also needs SteamVR and the configured
input backend. Install additional observers or mods only when the scenario needs
them. See the distribution's `dependencies.json`, [the DevBench guide](devbench-139.md),
and, for the VR edition, [VR setup](vr-startup.md).

For a first installation, extract the full portable archive into a fresh
directory such as `C:/Tools/SkyrimAutotest`. For a smaller portable install,
assemble `common` with `se`, `vr`, or both. Add `semi-test` for human handoff,
text and voice. The wheel is another option. Install the downloaded `.whl` with
`python -m pip install --no-deps PATH_TO_WHEEL.whl` and use
`python -m skyrim_autotest` in place of `python $tool` in the examples.
[Component installation](release-components.md)

Generate an external configuration for each installed edition.

```powershell
$tool = 'C:/Tools/SkyrimAutotest/run.py'
python $tool init --edition se --directory C:/Autotest/se
python $tool init --edition vr --directory C:/Autotest/vr --bridge-port 8931
```

The example assumes SE listens on 8930 and VR on 8931. Use the actual port
of the matching MO2 API Bridge. For a single installation using the Bridge
default, omit `--bridge-port` (8930). This flag only writes the Autotest
configuration. It never changes MO2. New templates keep session files in
`%LOCALAPPDATA%/Skyrim Autotest/se` or `.../vr`. Existing configurations
keep their paths. Finish any pending recovery with the original configuration
before moving a runtime.

Fill in the local paths in `config.json`. Register the matching SKSE loader in
MO2. Give each edition its own runtime directory and MO2 Bridge port. Select
an existing MO2 test profile as the source. Autotest makes an isolated copy
for the run. A scenario can start in the initial world or an approved save.
A destination is optional. [Configuration](configuration.md) · [Scenarios](scenarios.md)

On VR, run `python $tool prepare-vr` and copy the returned `vr_process_custody`
field into your VR configuration. With the virtual controller route, install
Visual Studio C++ build tools and run
`python $tool --config C:/Autotest/vr/config.json build-driver`. For real
headset and controllers, use the installed hardware route. Match
`required_mods` to the scenario. Set `fixture_dir` when it uses an external
save pair. [SteamVR setup](vr-startup.md#prepare-the-configuration)

## Run manually or give these commands to a model

Give the model local terminal access, the external configuration, the test
profile name and the behavior to check. The same commands work in PowerShell.
The JSON guide advertises the installed interface as `skyrim-autotest-guide/1`
and lists commands, platform operations and bundled scenario names.

```powershell
$config = 'C:/Autotest/se/config.json'
$scenario = 'C:/Autotest/se/se-world-smoke.json'
$profile = 'TestProfile'
python $tool guide --json --edition se
python $tool guide --json --edition se --example se-world-smoke.json |
    Set-Content -Encoding UTF8 -Path $scenario
python $tool --config $config config-check --scenario $scenario
```

For VR, use the VR configuration and choose an example for the configured input
route. `startup.json` is a starter for virtual controllers. To exercise a mod,
add actions and assertions to the JSON scenario. Use `platform` with
`input.perform` to control the player, `object.perform` to prepare the scene,
and `world.read` to observe the result. VR also provides `controller.perform`.
Mod-owned cases can use the declarative ABI 1 with an explicitly configured
manifest and approved providers. [Scenario reference](scenarios.md) · [Extension ABI](test-extension-abi.md)

### Reserve a turn on a shared test stand

Give everyone sharing the test PC the same local SQLite database path. Each
Dashboard command updates or reads the board and exits. SE and VR share the
queue. Post an ID unique to this attempt. `ready` means your notice is first.
`queued` includes your position. Wait and read the board again before starting.

```powershell
$board = 'C:/Autotest/launch-board.sqlite3'
$id = [guid]::NewGuid().ToString('n')
$requester = 'LocalOperator'
python $tool dashboard --db $board post --id $id --requester $requester --build 'My mod 1.0' --edition se
python $tool dashboard --db $board list --json
```

When the operator has authorized the run and your notice is `ready`, pass the
same board path, notice ID and requester to `run`. The executor rechecks the
notice when admitting the run.

```powershell
python $tool --config $config preflight --profile $profile
python $tool --config $config run --json --profile $profile --scenario $scenario --board-db $board --board-id $id --board-requester $requester
```

On a dedicated PC, the standalone `run` command also accepts the configuration,
profile and scenario alone.

`config-check` returns JSON and does not start the game. With `run --json`,
progress goes to stderr. Parse stdout as a single JSON document when the run
completes or the command handles a refusal. Exit code 0 means the scenario
passed and restoration succeeded. Code 1 means a registered run returned
unsuccessfully, and code 2 indicates a refused command or invalid arguments.
Argument errors use ordinary CLI usage diagnostics on stderr.
When the response has a `run` directory, read its `result.json` for the
scenario result, game status and restoration, and `steps.jsonl` for returned
game data. An early refusal may have only a diagnostic. After interruption,
use `status` to find completed results or `recover` to restore the owned
environment with the same configuration. Close your notice once restoration is
confirmed or you cancel before launch. [Dashboard reference](launch-dashboard.md)

```powershell
python $tool dashboard --db $board close --id $id --requester $requester
```

The separate emergency reset is reserved for a direct instruction from the
owner. From the portable directory or the installed wheel's Python environment,
the command is `python -m skyrim_autotest.dashboard_reset --db C:/Autotest/launch-board.sqlite3 --confirm`.
It closes all open notices and reports their IDs. Use `recover` for game or
profile restoration.

### Optional live agent input

The semi-test component can route text or final speech to a model during an
owned run. Set up its external command channel, then use
`attach-interactive --run-directory PATH` to discover the session and bindings.
A local model host can use the stdio MCP transport. The session exposes the
configured actions and linked observations and replies. [Interactive agent setup](interactive-agent.md)

```powershell
python $tool --config C:/Autotest/commands/channel.json channel mcp
```

### Check a shutdown crash

Review an existing run and Windows minidump without opening the game. Use
one `--subject-module DLL=SHA256` argument for each native DLL owned by the
tested mod. The run must have admitted that exact image through
`inspect_dependencies` for the review to link an exception to the DLL. Omit
the argument for a mod without native DLLs.

```powershell
python C:/Tools/SkyrimAutotest/run.py review-shutdown --run-directory C:/Autotest/se/runtime/runs/<id> --subject-mod MyMod --subject-module MyMod.dll=<admitted-sha256> --dump C:/Evidence/SkyrimSE.exe.1234.dmp
```

Without `--dump`, the command reads the existing file for the exact game
process in the current user's Windows CrashDumps directory. The JSON reports
the scenario verdict, native exit and restoration alongside the attribution.
`fault-in-declared-subject-image` identifies a fault instruction inside an
admitted image whose ownership the operator declared. Only list DLLs owned
by the tested mod. `undetermined` covers missing evidence, game or
provider addresses, and effects that precede the crash. `no-shutdown-crash`
records a verified zero exit. The command leaves the original run and any
explicit clean-exit assertion intact.
