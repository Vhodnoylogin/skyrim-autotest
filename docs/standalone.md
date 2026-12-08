# Run Skyrim Autotest on your own PC

Choose Skyrim Special Edition (SE/AE) or Skyrim VR. Either edition provides the
same public workflow, with controls and providers appropriate to the edition.

| Capability | What the executor does |
| --- | --- |
| Player control | Uses game input such as keyboard/mouse for SE or controller input for VR. |
| Scene control | Uses DevBench to set up or change the scene through supported operations. |
| World observations | Returns structured game data from DevBench and the configured observers. |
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

## Run manually or give these commands to a model

Provide the model with local terminal access, the selected profile, the
external configuration and the behavior to check. Use the same commands when
operating the tool yourself. These examples assume that the operator has
authorized the local run and finished the configuration above.

```powershell
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json config-check --scenario C:/Autotest/se/se-world-smoke.json
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json preflight --profile TestProfile
python C:/Tools/SkyrimAutotest/run.py --config C:/Autotest/se/config.json run --profile TestProfile --scenario C:/Autotest/se/se-world-smoke.json
```

For VR use the VR configuration and an input-route-compatible scenario.
The generated `startup.json` checks the virtual controller route. The SE
and VR examples check startup and observations. To test a mod, add the
relevant actions and expected world changes to a [scenario](scenarios.md).
Direct scene preparation and player input have separate scenario operations.
Mod-specific behaviors can use the [extension ABI](test-extension-abi.md).

`config-check` returns JSON and does not start the game. `run` can print
progress before its terminal JSON record. Exit code zero means the scenario
passed and restoration succeeded. Read the named run directory's
`result.json` for the scenario result, game status and restoration, and
`steps.jsonl` for the returned data from individual actions. A refused
operation may produce a diagnostic without a run directory. Use `status`
with the same configuration to list completed results, or `recover` after an
interruption to restore the owned environment.

No AGPK project, Polygon, Codex account or model API key is required by
Autotest for this workflow. The model runs in whichever host supplies local
command access. The optional semi-test pack includes `docs/interactive-agent.md`
for its additional command channel. Independent review, release qualification
and delivery to a project chat are activities of the operator or their
orchestrator. Local run results remain available to those systems.
