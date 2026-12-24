# Skyrim Autotest for Mod Organizer 2

Test your own mods in a disposable Skyrim SE or VR session. An external agent can start the game, check the loaded scene, exercise controls, collect evidence and verify cleanup. You choose the mode.

* **Script** runs a prepared JSON scenario in order. No model is needed during execution.
* **Agent** lets a local agent read the live game, decide what to try, send one bounded command and check its effect.

Player assistance is deferred. The Polygon launcher is a placeholder. Only the two modes above are available.

Dashboard is a separate console program. Both editions share one FIFO launch queue under the current Windows account. Closing the viewer leaves the queue intact. Use `run --requester NAME` for an automatic ticket. External operators can use `Dashboard.cmd hold --edition se --requester NAME --build BUILD` (or `vr`), wait for `held`, and type `restored` in that terminal after cleanup. Never nest an Autotest run inside a hold.

## Install from Nexus

1. Use **Mod Manager Download** for exactly one archive matching the game managed by this MO2 instance. In MO2, open Downloads, double-click the archive, install it as a new mod and enable it in a dedicated test profile. Install SE and VR in their respective instances. For updates, replace the previous mod in full after all runs finish.
2. Right-click the installed mod and choose **Open in Explorer**. Open `SKSE\SkyrimAutotest`. Autotest and Dashboard run outside the game. No ESP or MCM entry is expected.
3. Close the game and MO2 normally. Leave Steam signed in. Double-click `Autotest.cmd` to discover the selected test profile of a portable MO2 instance. For custom paths, run `.\Autotest.cmd connect --mo2 "D:\Your portable MO2" --profile "Test"`. Keep the printed configuration path. Existing settings are preserved. Use `--directory` with a new absolute folder to create another setup. Use `--runtime` to choose a separate location for runs and compiled dependencies.
4. Ask the installing agent to set up one external Dashboard as described below. Installing the archive never starts Skyrim or opens the microphone.

### Installing agent — one shared Dashboard

Use a single external tools folder for the entire stand, outside MO2, all profiles and the games. Reuse an existing combined DASHBOARD installation. If none exists, extract the combined package once. With only Nexus files, copy the complete `SKSE\SkyrimAutotest` directory from either edition once to that location, for example `%LOCALAPPDATA%\Skyrim Autotest\Dashboard`. Include the bundled Python runtime and the package. Keep each original mod intact and run its own edition-specific `Autotest.cmd`.

Start the external `Dashboard.cmd watch` once. A second viewer shows a snapshot and exits. Compare `database` from its `Dashboard.cmd list --json` with `Autotest.cmd dashboard list --json` in every installed edition. Require the same absolute path and `viewerOpen: true` while watching. Use the same Windows account, never a separate `--db` per edition, chat or profile. Resolve mismatches before any test. The queue works with the viewer closed.

### Requirements

Windows x64, a working Steam game, matching SKSE/SKSEVR registered as **SKSE** in portable MO2, a compatible Address Library, MO2 API Bridge enabled, and one active matching DevBench provider (1.39.0 or later). The game and these dependencies are separate installs. The executor stages its test-specific DevBench configuration outside the original mod. A copied test profile protects the original profile. Use a dedicated test installation and keep backups.

With DevBench 1.43 the executor groups menu reads and verifies plugins before loading a test save when those interfaces are available. If `pluginCheck` reports missing or unknown, check the test profile and save first. Keep the pinned provider for advanced scenarios requiring its own observers. The optional VR `devbench-files` save mapping route still needs in-game validation.

VR uses SteamVR. For virtual controllers, run `.\Autotest.cmd --config $cfg build-driver` once with network access and the Visual Studio C++ desktop tools and Windows SDK. It obtains pinned upstream inputs and builds into the external runtime. First virtual setup also needs the pinned driver resource archive. For an installed headset, use `connect --hardware-driver NAME` with the actual installed driver. This route does not emulate the controllers. Choose it during setup. Advanced scenarios may also need World Observer, HIGGS, VRIK, a save fixture or other specific native providers. Read `dependencies.json` and check each scenario before running it.

For virtual VR, use a test profile with completed in-game calibration. When setting up a fresh profile, you can give `connect` a separate, previously calibrated virtual player's `SkyrimPrefs.ini` with `--calibration "C:\TestBench\virtual-player.ini"`. The setup pins the file. Only the disposable profile receives the calibration. Keep the file unchanged. Windows can remain on another application during virtual controller tests. Autotest never requests foreground activation.

The Windows embeddable CPython 3.14.11 distribution is included unchanged in `python`. No system Python, pip, cloud account or bundled AI model is required to run a script. See `LICENSE` for Skyrim Autotest and `python\LICENSE.txt` for Python, Microsoft redistributables and other component notices. Use the Microsoft runtime files on Windows only and retain their notices.

## Give this to your agent

Replace the placeholders. Use an agent with access to the local files and command line.

```text
Use Skyrim Autotest in <absolute mod folder>\SKSE\SkyrimAutotest for <SE or VR>, profile <test profile>, mode <script or agent>. Read START-HERE.md, run Autotest.cmd guide --json and read dependencies.json. Check the installed edition and prerequisites, prepare a fresh external configuration, validate the scenario and preflight the profile. Install or reuse one external Dashboard outside MO2 for all agents and editions. Compare the database paths in list --json and use run --requester NAME. Run only the requested test, verify game evidence and restoration, report failures and never replay uncertain actions. Skip deferred voice dependencies unless I request their setup. If requested, use the pinned recipe to install and configure them yourself. Goal: <describe the test>.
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

## Live agent

Use `connect --mode agent` with the same MO2 and profile, or use `.\Autotest.cmd --config $cfg connect --mode agent --profile $profile` with a prepared script configuration. Set `$cfg` to the new configuration path. Run the selected scenario with this configuration. Once its steps finish, the game waits in `interactive-session`. Use another terminal for the agent. Set `$run` to the live directory for that exact run under the reported runtime's `runs` folder. The hold lasts 900 seconds by default. Use `--seconds` when connecting to set another bound.

```powershell
.\Autotest.cmd act --run-directory $run --id view-1 --inspect scene
.\Autotest.cmd act --run-directory $run --id player-1 --inspect player
.\Autotest.cmd finish-interactive --run-directory $run
```

Read each result before choosing the next request. To issue a tool command, replace `--inspect scene` with `--request FILE` and supply a UTF-8 JSON object such as `{"schemaVersion":1,"operation":"tool","tool":"inspect","args":{"kind":"scene"},"timeoutSeconds":5}`. Use a fresh ID per action. Retrying the same ID and payload queries the existing command. Never resubmit an uncertain action with a new ID. Check the observed effect, end the session, then wait for the original process to finish restoration.

## Optional speech setup for an agent

**Deferred feature.** Neither available mode needs speech recognition. `Polygon.cmd` and `connect --mode assist` return `deferred`. Preparing files does not enable assistance. Skip this section unless asked to prepare speech dependencies separately. The agent performs the following steps without sending the user to download models.

Read `dependencies.json` beside `Autotest.cmd`. In a checkout use `development/tools/build/dependencies.json`. Under `optional` find `assisted-voice-asr`. This record pins the Windows x64 CPU build of whisper.cpp and two alternative multilingual models. Use `small` by default (488 MB), or `large-v3-turbo` (1.62 GB) for the larger model. Select one. Keep the complete runtime together. Prefer an existing matching installation from SpeechBroker. Never commit or pack weights, recordings, credentials or local settings.

Run the following in PowerShell from the installed folder or the repository root. Substitute known local paths for `$existingRuntimeZip` and `$existingModel` when available. The script uses a fresh external folder and verifies the files before extraction. When the complete verified runtime is already installed, use its absolute CLI path in the settings and skip extraction. Keep the DLLs supplied with that runtime.

```powershell
$ErrorActionPreference = 'Stop'
$manifest = if (Test-Path -LiteralPath '.\dependencies.json') { '.\dependencies.json' } else { '.\development\tools\build\dependencies.json' }
$recipe = (Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json).optional |
    Where-Object id -eq 'assisted-voice-asr'
$choice = $recipe.defaultModel
$model = $recipe.models.$choice
$existingRuntimeZip = $null
$existingModel = $null
$dest = Join-Path $env:LOCALAPPDATA ('SkyrimAutotest\speech\' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $dest | Out-Null
function Get-VerifiedSpeechFile($spec, $existing, $name) {
    if ($existing) {
        $file = (Resolve-Path -LiteralPath $existing).Path
    } else {
        $file = Join-Path $dest $name
        Invoke-WebRequest -UseBasicParsing -Uri $spec.url -OutFile $file
    }
    if ((Get-Item -LiteralPath $file).Length -ne $spec.bytes -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $spec.sha256) {
        throw "File verification failed for $name"
    }
    return $file
}
$zip = Get-VerifiedSpeechFile $recipe.runtime $existingRuntimeZip 'whisper-bin-x64.zip'
$weights = Get-VerifiedSpeechFile $model $existingModel $model.file
Expand-Archive -LiteralPath $zip -DestinationPath $dest
$cli = Join-Path $dest $recipe.runtime.cli
if ((Get-FileHash -LiteralPath $cli -Algorithm SHA256).Hash -ne $recipe.runtime.cliSha256) {
    throw 'Unexpected whisper-cli.exe'
}
$settings = Join-Path $dest 'asr.json'
$json = @{cli=$cli; model=$weights; language=$recipe.configuration.language} | ConvertTo-Json
[IO.File]::WriteAllText($settings, $json, [Text.UTF8Encoding]::new($false))
Write-Output $settings
```

Read the new UTF-8 file back, check both absolute paths and report the settings location and model hash. Stop on any mismatch. This preparation never runs a listener, activates a microphone or starts a game.
