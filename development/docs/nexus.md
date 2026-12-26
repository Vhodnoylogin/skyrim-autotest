# Skyrim Autotest for Mod Organizer 2

Test your own mods in a disposable Skyrim SE or VR session. An external agent can start the game, check the loaded scene, exercise controls, collect evidence and verify cleanup. You choose the mode.

* **Script** runs a prepared JSON scenario in order. No model is needed during execution.
* **Agent** lets a local agent read the live game, decide what to try, send one bounded command and check its effect.

Player assistance is deferred. The Polygon launcher is a placeholder. Only the two modes above are available.

## Install with an agent

1. Choose **Skyrim-Autotest-SE-0.5.0.zip** for Skyrim Special Edition or **Skyrim-Autotest-VR-0.5.0.zip** for Skyrim VR. Download the matching archive with **Mod Manager Download**. If multiple agents share this PC, configure the queue below before opening MO2. Handle the MO2 installation in one external queue turn.
2. In MO2, open **Downloads**, double-click the archive, accept the `SKSE` data tree and enable the new mod in a dedicated test profile. Keep the two editions in their respective instances. When upgrading, wait for all tests to finish and replace the previous mod in full.
3. Right-click the mod and choose **Open in Explorer**. Open `SKSE\SkyrimAutotest`. Give this absolute path and the test profile name to the agent. There is no ESP, MCM entry or background service.
4. Close MO2, finish the installation ticket and leave Steam signed in. Run the edition's `Autotest.cmd` from that physical folder. The agent prepares the configuration and tests below. Installing the archive starts neither the game nor a microphone listener.

### Optional observer mods (agent setup)

The core works without observer mods. Keep the edition prerequisites below, including SKSE, DevBench, MO2 API Bridge and the shared queue. For each extra observation install one matching SE or VR ZIP as a **separate** MO2 mod. Enable it in the test profile before connecting. Do not merge into the core, copy to Overwrite or stage a second DLL. Only enable trusted binaries after checking their archive hashes. SKSE loads enabled DLLs at startup even if the agent never requests a sample.

Run the normal profile connection again after changing the enabled set. The connector reads active mods, records their manifests and pins the physical DLL winners. For a hand-written config, include the exact enabled folder names in `required_mods`. Remove obsolete pins when changing versions. A missing required mod, wrong edition, duplicate provider or mismatched winner blocks the run. Select a provider with its supplied `test-extension` step. Disabling a mod and reconnecting removes it from new sessions. Close the game before switching.

[Geometry](geometry-plugin.md) reads actor meshes, selected vertices, weights and bones. It can include Havok in the same sample without installing a second observer. Havok alone observes rigid bodies and pose boundaries. CBPC requires matching CBPC and reports events. FSMP requires matching hdtsmp64 and reports bodies and constraints. Stock FSMP does not supply solver contact points. Use the matching plugin scenario and module hashes. Mod-specific Python tests are maintained by their own projects. See the repository guide `development/docs/source-tree.md` for the separate developer setup.

### One shared Skyrim Launch Queue

The installing agent sets this up once per Windows account, outside the games and all MO2 installations. Reuse `%LOCALAPPDATA%\Skyrim Launch Queue\Dashboard.cmd`. If missing, obtain the separate **Skyrim-Launch-Queue-0.5.1.zip** and verify its SHA-256 against `launchQueue.sha256` in `dependencies.json`. Extract the complete ZIP to a temporary directory. From that directory, run `.\Install.cmd --quiet` and require exit code zero. Follow `INSTALL.md` for upgrades and external tickets.

For an external test or an MO2 installation, read `%LOCALAPPDATA%\Skyrim Launch Queue\START-HERE.md`. Keep one private token for the operation. Request once, poll status and acquire. Only a fresh `acquired` reply with `canLaunch: true` grants the turn. Close the owned processes and restore the stand before `release --restored`. Check for `closed`. Cancel unused requests. A ticket grants access to the stand only for the authorized task.

For an Autotest run, use `run --requester NAME`. It requests, acquires and releases the turn automatically. Never wrap it in a second ticket. No viewer is needed. Run this check from **each** installed `SKSE\SkyrimAutotest` folder under the same Windows account. Stop if the paths differ.

```powershell
$ErrorActionPreference = 'Stop'
$q = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\Dashboard.cmd'
$queue = & $q list --json | ConvertFrom-Json
if ($LASTEXITCODE -or !$queue.database) { throw 'Queue unavailable' }
$local = .\Autotest.cmd dashboard list --json | ConvertFrom-Json
$expected = Join-Path $env:USERPROFILE '.skyrim-autotest\launch-board.sqlite3'
if ($LASTEXITCODE -or $local.database -ne $expected -or $queue.database -ne $expected) {
    throw 'Check the user account and queue installation'
}
```

### Requirements

Use Windows x64, Steam, a matching SKSE or SKSEVR registered as **SKSE** in portable MO2, the matching Address Library, MO2 API Bridge and one active DevBench provider. The two archives include Autotest and its private Python runtime. Install the game and other prerequisites separately.

Use [DevBench 1.43.0 for Skyrim](https://github.com/alandtse/devbench/releases/tag/v1.43.0) (`devbench-v1.43.0.7z`). Verify the archive and DLL against `dependencies.json`. The minimum version is 1.39.0. Autotest discovers support for batched menu reads, reference poses, save plugin checks and the optional `devbench-files` mapping at runtime. If `pluginCheck` reports missing or unknown plugins, review the profile and save before launching again. Keep pinned providers for advanced scenarios that require them.

Install the matching SKSE **Scripts** folder as well as the loader. Keep the compiled `.pex` files enabled in the test profile. DevBench 1.43.0 can crash while listing functions with object arrays. For affected stock classes Autotest reads `Scripts/<Class>.pex` using DevBench `files.read` through the running game's Data view. If that read fails, check the winning script in MO2 and the provider's `data` and `base64` support. Do not retry with a direct `papyrus describe ObjectReference` request.

Start with a dedicated test profile and backups. The executor copies the profile and stages its DevBench configuration separately. Use different Bridge ports for SE and VR. This setup was tested with MO2 2.5.2 and Bridge 2.3.8. See `dependencies.json` for the build identities. An installed Bridge must expose the required guarded launch and VFS routes.

VR requires SteamVR. For virtual controllers, after connecting run `.\Autotest.cmd --config $cfg build-driver` once with network access, Visual Studio C++ desktop tools and the Windows SDK. The builder obtains pinned inputs and writes to the external runtime. The first ordinary virtual run also fetches a pinned driver resource archive if absent. For an installed headset, pass `--hardware-driver NAME` when connecting with the actual installed driver. This route does not emulate controllers. Advanced scenarios may require World Observer, HIGGS, VRIK or a matching save fixture.

For basic VR checks, leave experimental HIGGS builds disabled in the dedicated profile. The Synergy API test DLL with SHA-256 starting `ef0857f5ab58` produced repeated `0xC0000005` exits on a test stand after the quit request. A profile without it exited normally. This observation does not identify a faulting module.

For virtual VR, use a test profile with completed in-game calibration. When setting up a fresh profile, you can give `connect` a separate, previously calibrated virtual player's `SkyrimPrefs.ini` with `--calibration "C:\TestBench\virtual-player.ini"`. The setup pins the file. Only the disposable profile receives the calibration. Keep the file unchanged. Windows can remain on another application during virtual controller tests. Autotest never requests foreground activation. This applies to the virtual file driver. Desktop keyboard input and real headsets have separate requirements.

For a first VR test, start with a minimal profile. A development build of HIGGS (Synergy API Test, DLL SHA-256 beginning `ef0857f5ab58`) was associated with crashes during game exit on the test machine. The same test exited normally without it. If you see this combination, reproduce on a disposable profile and preserve the failed result. A crash during exit fails the run.

Steam can keep the virtual driver loaded after VR closes. The agent must keep the queue reserved during recovery. With explicit owner permission a test configuration may set `allow_steam_client_restart` to `true` and `steam_exe` to the verified absolute path to `steam.exe`. Autotest will only request a graceful restart if the exact idle client retains the staged driver. Leave this disabled otherwise.

The Windows embeddable CPython 3.14.11 distribution is included unchanged in `python`. No system Python, pip, cloud account or bundled AI model is required to run a script. See `LICENSE` for Skyrim Autotest and `python\LICENSE.txt` for Python, Microsoft redistributables and other component notices. Use the Microsoft runtime files on Windows only and retain their notices.

## Give this to your agent

Replace the placeholders. Use an agent with access to the local files and command line.

```text
Use Skyrim Autotest at <absolute mod folder>\SKSE\SkyrimAutotest for <SE or VR>, profile <test profile>, mode <script or agent>. Read START-HERE.md and dependencies.json. Run Autotest.cmd guide --json. Install or reuse the single external Skyrim Launch Queue. Verify the same database from both launchers. Reserve external MO2 work separately. For Autotest use run --requester NAME with no extra ticket. Verify dependencies, connect and check the scenario. Managed runs preflight the profile inside the queue. Test only the requested goal, verify game evidence, exit, restoration and queue release. Report failures. Never replay uncertain actions. Skip speech setup unless explicitly requested. My goal is <describe the test>.
```

## First run in PowerShell

From the installed `SKSE\SkyrimAutotest` folder, run this once with a fresh external settings folder. Replace `Test` with the exact profile. Portable MO2 is detected from the installed path. Supply `--mo2 "D:\Your portable MO2"` for a custom mods directory. Keep the printed configuration path. Reuse it for later runs. To create a different setup, pass `--directory` with a new absolute directory. Use `--runtime` to choose an external folder for runs and dependencies.

```powershell
$profile = 'Test'
$setup = .\Autotest.cmd connect --profile $profile | ConvertFrom-Json
if ($LASTEXITCODE -or !$setup.configuration) { throw 'Connection failed' }
$cfg = $setup.configuration
$cfg
$table = .\Autotest.cmd guide --json | ConvertFrom-Json
if ($LASTEXITCODE -or $table.edition -ne $setup.edition) { throw 'Check edition' }
```

Prepare the VR driver if needed. Pick a scenario matching the enabled mods. For a VR profile with Realm of Lorkhan, change `startup.json` to `vr-realm-smoke.json` before exporting.

```powershell
$scenario = Join-Path (Split-Path $cfg) 'smoke.json'
$name = if ($table.edition -eq 'se') { 'se-world-smoke.json' } else { 'startup.json' }
if (Test-Path -LiteralPath $scenario) { throw 'Choose a fresh scenario filename' }
$example = .\Autotest.cmd guide --json --example $name
if ($LASTEXITCODE) { throw 'Scenario unavailable' }
$example | Set-Content -LiteralPath $scenario -Encoding utf8
.\Autotest.cmd --config $cfg config-check --scenario $scenario
if ($LASTEXITCODE) { throw 'Invalid configuration or scenario' }
```

The managed `run` command obtains its turn and runs preflight before opening MO2. For a separate diagnostic on an idle stand use `.\Autotest.cmd --config $cfg preflight --profile $profile`. A `session_busy` response means another test or recovery holds the stand. Use the managed command below to join the queue once. Resolve any other preflight errors before proceeding.

The VR startup example expects virtual controllers and QASmoke. The Realm example starts a new game in RealmLorkhan and checks both tracked hands and the headset. Direct QASmoke startup crashed during rendering on one modded VR test profile. Use a scenario matching your initial cell and devices. Never use a personal save as a fixture.

```powershell
.\Autotest.cmd --config $cfg run --json --requester "My test" --profile $profile --scenario $scenario
```

Wait for exit. Require code zero, `result: passed`, `restored: true` and `launchNoticeClosed: true`. In the returned `run` directory check `report.md` and `result.json`, including the game exit and an empty `restoreErrors` list. Keep failed evidence. Never replay an uncertain action.

If recovery is required, keep the ticket open. Use `.\Autotest.cmd --config $cfg status` and `.\Autotest.cmd --config $cfg recover` with the original runtime. Verify restoration before closing an interrupted managed notice. Only if the original notice remains in `recovery`, use `& $q close --id $notice.id --requester $notice.requester --restored` with `$notice` taken from that run's `result.json` field `launchNotice`. Verify the queue again. The recovery of a failed run does not turn it into a pass.

## Live agent

Use `connect --mode agent` with the same MO2 and profile, or use `.\Autotest.cmd --config $cfg connect --mode agent --profile $profile` with a prepared script configuration. Set `$cfg` to the new configuration path. Run the selected scenario with this configuration. Once its steps finish, the game waits in `interactive-session`. Use another terminal for the agent. Set `$run` to the live directory for that exact run under the reported runtime's `runs` folder. The hold lasts 900 seconds by default. Use `--seconds` when connecting to set another bound.

```powershell
.\Autotest.cmd act --run-directory $run --id view-1 --inspect scene
.\Autotest.cmd act --run-directory $run --id player-1 --inspect player
.\Autotest.cmd finish-interactive --run-directory $run
```

Read each result before choosing the next request. To issue a tool command, replace `--inspect scene` with `--request FILE` and supply a UTF-8 JSON object such as `{"schemaVersion":1,"operation":"tool","tool":"inspect","args":{"kind":"scene"},"timeoutSeconds":5}`. Use a fresh ID per action. Retrying the same ID and payload queries the existing command. Never resubmit an uncertain action with a new ID. Check the observed effect, end the session, then wait for the original process to finish restoration.

For mod-specific read-only tools, see `docs/plugin-api.md` in the matching full developer kit. Ask the mod author for their pinned observer and scenario. Plugin reads require explicit opt-in and a prepared scenario step.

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
