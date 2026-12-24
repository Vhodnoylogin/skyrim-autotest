# Skyrim Autotest for Mod Organizer 2

Test your own mods in a disposable Skyrim SE or VR session. An external agent can start the game, check the loaded scene, exercise controls, collect evidence and verify cleanup. You choose the mode.

* **Script** runs a prepared JSON scenario in order. No model is needed during execution.
* **Agent** lets a local agent read the live game, decide what to try, send one bounded command and check its effect.
* **Assist** keeps the player in the loop. Polygon sends your text or final microphone transcript to the paired agent. The agent can request permitted actions and return a linked answer. Raw speech never goes directly to the game.

Dashboard is a separate console program. Both editions share one FIFO launch queue under the current Windows account. Closing the viewer leaves the queue intact.

## Install from Nexus

1. Use **Mod Manager Download** for exactly one archive matching the game managed by this MO2 instance. In MO2, open Downloads, double-click the archive, install it as a new mod and enable it in a dedicated test profile. Install SE and VR in their respective instances. For updates, replace the previous mod in full after all runs finish.
2. Right-click the installed mod and choose **Open in Explorer**. Open `SKSE\SkyrimAutotest`. The three launchers run outside the game. No ESP or MCM entry is expected.
3. Close the game and MO2 normally. Leave Steam signed in. Double-click `Autotest.cmd` to discover the selected test profile of a portable MO2 instance. For custom paths, run `.\Autotest.cmd connect --mo2 "D:\Your portable MO2" --profile "Test"`. Keep the printed configuration path. Existing settings are preserved. Use `--directory` with a new absolute folder to create another setup. Use `--runtime` to choose a separate location for runs and compiled dependencies.
4. Open `Dashboard.cmd` to follow the queue. Give your agent the instruction below or use the commands yourself. Installing the archive never starts Skyrim or opens the microphone.

### Requirements

Windows x64, a working Steam game, matching SKSE/SKSEVR registered as **SKSE** in portable MO2, a compatible Address Library, MO2 API Bridge enabled, and one active matching DevBench provider (1.39.0 or later). The game and these dependencies are separate installs. The executor stages its test-specific DevBench configuration outside the original mod. A copied test profile protects the original profile. Use a dedicated test installation and keep backups.

VR uses SteamVR. For virtual controllers, run `.\Autotest.cmd --config $cfg build-driver` once with network access and the Visual Studio C++ desktop tools and Windows SDK. It obtains pinned upstream inputs and builds into the external runtime. First virtual setup also needs the pinned driver resource archive. For an installed headset, use `connect --hardware-driver NAME` with the actual installed driver. This route does not emulate the controllers. Choose it during setup. Advanced scenarios may also need World Observer, HIGGS, VRIK, a save fixture or other specific native providers. Read `dependencies.json` and check each scenario before running it.

For virtual VR, use a test profile with completed in-game calibration. When setting up a fresh profile, you can give `connect` a separate, previously calibrated virtual player's `SkyrimPrefs.ini` with `--calibration "C:\TestBench\virtual-player.ini"`. The setup pins the file. Only the disposable profile receives the calibration. Keep the file unchanged. Windows can remain on another application during virtual controller tests. Autotest never requests foreground activation.

The Windows embeddable CPython 3.14.11 distribution is included unchanged in `python`. No system Python, pip, cloud account or bundled AI model is required to run a script. See `LICENSE` for Skyrim Autotest and `python\LICENSE.txt` for Python, Microsoft redistributables and other component notices. Use the Microsoft runtime files on Windows only and retain their notices.

## Give this to your agent

Replace the placeholders. Use an agent with access to the local files and command line.

```text
Use Skyrim Autotest in <absolute mod folder>\SKSE\SkyrimAutotest for <SE or VR>, profile <test profile>, mode <script, agent or assist>. Read START-HERE.md and run Autotest.cmd guide --json. Check the installed edition and prerequisites, prepare a fresh external configuration, validate the scenario and preflight the profile. Use the shared Dashboard. Run only the requested test, verify game evidence and restoration, report failures and never replay uncertain actions. In assist mode bind this conversation, process Polygon text or final speech only, and confirm observed results. Goal: <describe the test>.
```

## First run in PowerShell

From the installed folder, set `$cfg` to the path returned by `connect`. Replace the profile name. The example reads a loaded world. Test-specific scenarios need their own assertions.

```powershell
$cfg = 'C:\TestBench\settings\config.json'
$profile = 'Test'
$scenario = Join-Path (Split-Path $cfg) 'smoke.json'
$table = .\Autotest.cmd guide --json | ConvertFrom-Json
$name = if ($table.edition -eq 'se') { 'se-world-smoke.json' } else { 'startup.json' }
.\Autotest.cmd guide --json --example $name | Set-Content -Encoding utf8 $scenario
.\Autotest.cmd --config $cfg config-check --scenario $scenario
.\Autotest.cmd --config $cfg preflight --profile $profile
```

Read both results. For a suitable fresh world on a matching profile, proceed only after successful checks. The VR startup example expects virtual controllers and QASmoke. With Realm of Lorkhan enabled, select `vr-realm-smoke.json` instead of `startup.json` before exporting. This starts a new game in RealmLorkhan and checks both tracked hands and the headset. Direct QASmoke startup crashed during rendering on one modded VR test profile. Use a scenario matching your initial cell and devices. Never use a personal save as a fixture.

```powershell
.\Autotest.cmd --config $cfg run --json --requester "My test" --profile $profile --scenario $scenario
```

Wait for your turn. The final JSON reports `run`, `result` and `restored`. Inspect the run report and per-step evidence. If restoration fails, leave the notice open, review `status` and recover the owned run before starting another. Do not retry uncertain actions.

## Live agent and player assistance

Use `connect --mode agent` for an agent loop. For player assistance use `connect --mode assist --provider local --agent AGENT_ID --conversation CHAT_ID` with actual IDs. An existing prepared base can be supplied with `--config $cfg` before `connect`. Use the new configuration for the run. The hold starts after the scenario finishes. Listen for `interactive-session` and select the exact live run directory in the printed runtime under `runs`. Set `$run` to that directory.

* Agent mode uses `.\Autotest.cmd act --run-directory $run --id view-1 --inspect scene`. For the next action use a fresh ID and `--request FILE` with a schemaVersion 1 tool request. Repeating the same ID and payload retrieves its existing result. Inspect the new state before claiming an effect.
* Assist mode uses `.\Autotest.cmd attach-interactive --run-directory $run --check-http`. The external agent must consume the local channel, request an allowed action and respond. See `docs\interactive-agent.md`. Double-click `Polygon.cmd` and paste the active run directory, or start `.\Polygon.cmd chat --run-directory $run`. Enter `/quit` to leave just the chat. Polygon is only for this mode. Movement requires `--allow-move` and compatible pinned providers. Virtual VR movement needs direct wand movement with quick teleport off. Background virtual input never requests window activation. Physical handoff and return are separate player actions.
* For voice, configure an external Whisper CLI and model. Use `.\Polygon.cmd listen --run-directory $run --asr-config C:\TestBench\asr.json --device "Unique microphone name" --session C:\TestBench\voice-001 --listen-lock C:\TestBench\listener.lock`. Choose your own device, fresh recording folder and shared lock path. Local audio and transcripts are private. Say “полигон” to open the conversation. Stop the listener with Ctrl+C. See `docs\voice-v2.md`. Voice recognition may be wrong. Verify intent before an action.
* End the game session with `.\Autotest.cmd finish-interactive --run-directory $run` and wait for cleanup. Settings, private transcripts and evidence live outside the mod. Removing the mod in MO2 leaves them intact.
