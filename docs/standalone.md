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

Extract the portable ZIP, or use the installed wheel and replace
`python C:/Tools/SkyrimAutotest/run.py` below with `python -m skyrim_autotest`.
For smaller downloads, see [component installation](release-components.md).
Generate a separate external configuration for each game you use.

```powershell
python C:/Tools/SkyrimAutotest/run.py init --edition se --directory C:/Autotest/se
python C:/Tools/SkyrimAutotest/run.py init --edition vr --directory C:/Autotest/vr
```

Fill in the local paths in `config.json`. Give each edition its own runtime
directory and MO2 Bridge port. Choose an existing source profile meant for
tests. Autotest makes its isolated copy for the run. See [configuration](configuration.md)
for the game, the Bridge and provider settings, and [scenarios](scenarios.md)
for startup policy, actions and assertions. A scenario can use a suitable
starting or saved location. It requests a transfer only when needed.

For VR, run `prepare-vr` to generate the `vr_process_custody` configuration
field from your installed runtime. Add it before preflight. [SteamVR setup](vr-startup.md#prepare-the-configuration)
For the virtual controller route, run `build-driver` with the VR configuration
before preflight. Match `required_mods` to the mods needed by your scenario.
Set `fixture_dir` when the scenario loads an external save pair.

## Run manually or give these commands to a model

Provide the model with local terminal access, the selected profile, the
external configuration and the behavior to check. The JSON guide lists the
selected edition's installed commands, platform operation names and bundled
scenarios with source-valid syntax. Fetch a scenario by its listed file name.

```powershell
python C:/Tools/SkyrimAutotest/run.py guide --json --edition se
python C:/Tools/SkyrimAutotest/run.py guide --json --edition se --example se-world-smoke.json |
    Set-Content -Encoding UTF8 -Path C:/Autotest/se/se-world-smoke.json
```

Each example is emitted as a scenario document. Its assertions identify the
result paths used by that scenario. The JSON guide describes the installed
interface. Check the selected configuration, providers and profile before
running. Use the same commands when operating the tool yourself. These
examples assume that the operator has authorized the local run and finished
the configuration above.

```powershell
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json config-check --scenario C:/Autotest/se/se-world-smoke.json
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json preflight --profile TestProfile
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json run --json --profile TestProfile --scenario C:/Autotest/se/se-world-smoke.json
```

For VR use the VR configuration and an input-route-compatible scenario.
The generated `startup.json` checks the virtual controller route. The SE
and VR examples check startup and observations. To test a mod, add the
relevant actions and expected world changes to a [scenario](scenarios.md).
Direct scene preparation and player input have separate scenario operations.
Mod-specific behaviors can use the [extension ABI](test-extension-abi.md).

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
environment with the same configuration.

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

The model runs in whichever host supplies local command access. The optional
semi-test pack includes `docs/interactive-agent.md` for its additional
in-session command channel. This workflow runs entirely on the local PC with
the game dependencies above. Independent review and report delivery belong to
the operator or their orchestrator, which can read the local run results.
