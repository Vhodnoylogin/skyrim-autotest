# Skyrim Autotest for Mod Organizer 2

Give a local AI agent a way to test a Skyrim mod. It can read the game, send controls, watch the result and collect a report. The tool uses a disposable profile for each managed run and checks that the original saves survived unchanged.

## Pick one main file

* **Skyrim Autotest SE** runs on the Steam Special Edition / Anniversary Edition executable. The target here is SkyrimSE.exe 1.7.104.0 with SKSE64 2.3.1. There is no separate AE download. Older 1.5.97, other 1.6 builds and GOG are outside this tested combination.
* **Skyrim Autotest VR** targets SkyrimVR.exe 1.4.15.0 with SKSEVR 2.0.12 and SteamVR. Use a calibrated test profile. Virtual controllers need the pinned driver build or the C++ build tools described below.

Both need Windows x64, Steam, an existing portable MO2 test instance, matching SKSE scripts and Address Library, MO2 API Bridge and DevBench 1.43.0. Each main file contains its own Python and can install the shared Launch Queue. No second edition, optional observer or AI model is required. Use an agent with local file and terminal access.

For game-time waits on SE 1.7.104.0 the SE core temporarily stages its own
`AutotestSEWait.dll`. Keep it inside the executor directory. The runner
verifies it through MO2 and restores Overwrite on exit. See `se-wait.md`
in the SE archive for details.

## Install and connect

1. Choose **Mod Manager Download** and double-click the archive in MO2's **Downloads** tab, or use **Install a new mod from an archive** for a ZIP downloaded from GitHub. Accept the `SKSE` data tree. Enable the mod in a test profile. For an upgrade replace the whole old mod.
2. Right-click the enabled mod and choose **Open in Explorer**. Copy this folder path. Close MO2 before a managed test and leave Steam signed in.
3. Paste the prompt below into your agent. Replace only `<MOD_FOLDER>` with that path. You do not need to find a script or supply the edition, a port or a profile name. Installation adds no ESP, MCM menu or background listener.

```text
My installed Skyrim Autotest mod folder is "<MOD_FOLDER>". Read SKSE\SkyrimAutotest\START-HERE.md there (or START-HERE.md if already in that folder). Follow its agent setup. Detect the edition, MO2 profile, dependencies, plugins and shared Launch Queue yourself. If I gave you a task, use the matching mode and verify the result and cleanup. Otherwise check readiness offline and tell me what is available. Do not start Skyrim, MO2 or the microphone just to check readiness.
```

**Script** runs prepared steps in order. **Agent** lets the model observe and decide between actions. **Assist** pairs the player with an agent through Polygon. Voice is optional and requires a separate local Speech Broker setup and explicit device selection.

## Optional files

Each observer is a dependent MO2 mod. Download its SE or VR file, install it separately exactly like the main file and enable both in the same profile. Reconnect the agent after changing the enabled set. Do not merge the files. Changes take effect at the next game start.

* **Geometry 1.1.1** reads meshes, vertices, skin weights and pose data. It can sample Havok in the same game frame. Current-pose estimates are separate from GPU output.
* **Havok 1.2.0** reads collision shapes, rigid body transforms and pose timing. Use it alone for physics without mesh sampling.
* **CBPC 1.1.0** records supported collision events. It needs a matching CBPC build with event reporting enabled.
* **FSMP 1.1.0** reads active bodies, constraints and simulation steps. It needs a matching Faster HDT-SMP build. The stock interface does not expose solver contact points.

Enable only trusted extensions you actually need. The installer does not include third-party physics engines. A missing observation is not proof that a collision did not occur. The matching core checks enabled providers before use.

Agents must clean up their own temporary files after every test, including failures. Finish recovery first and keep only the requested results.

<!-- END NEXUS DESCRIPTION -->

## Agent setup

### Clean up after every attempt

The agent that starts a test owns its cleanup, including a blocked start, timeout or crash.

1. Check free space before staging. Use the owner's work drive for runtime, settings, scratch and results. Set `--runtime` and `--directory` explicitly when needed. Keep work outside Git, MO2 and the game. Never move the workload to a system drive to avoid cleanup. Reuse the existing test instance.
2. Leave the original profile, saves, mods, game files and settings intact. Do not make copies of the installation or archive entire runs. The runner may temporarily copy files that can change, including MO2 settings, Overwrite and managed VR files. After restoring and checking the originals, it must remove those copies. Verify `backupCleanup.phase=complete` when reported and check that the run has no leftover `backups` directory. Never remove a backup before restoration completes.
3. Confirm `restored=true`, `restoreErrors=[]`, unchanged original saves and `launchNoticeClosed=true` in the managed result. For an interrupted run keep the original runtime and recovery inputs intact, use `recover`, and resolve the same queue entry before deleting anything. A preflight refusal before a run exists still requires cleanup of your own scratch.
4. Check `skseLogCleanup` in each attempt's `result.json`. The runner automatically removes verified new SKSE logs, including CrashLogger reports, after collecting the evidence. Report preserved candidates and their reasons. Never clear the SKSE folder or delete by filename pattern or modification time. An older log can change during play.
5. Finish the requested checks. Record the verdict, versions and any reproducible failure in the test or report. Remove your disposable logs, dumps, captures, extracted files, duplicate outputs and run directory once all consumers are done. Keep only requested deliverables and fixtures still needed. Do not remove the shared queue, dependencies or another agent's data.
6. Remove a profile or staging mod you created in MO2 only under a valid maintenance turn after checking ownership. Never reserve a second turn around a managed run. Report the space released and explain anything left behind.

### Discover the installation

Run all commands from the installed physical `SKSE\SkyrimAutotest` folder, outside the game and MO2. Resolve it from the supplied path. Read this file and `dependencies.json` first. Keep credentials and tokens local. Use the same Windows account as MO2. Run `.\Autotest.cmd guide --json` and inspect `installation` before changing anything. This reads files, including the actual MO2 mod lists. It does not start a game, open MO2, connect to a service or write a profile.

* Check `modFolder`, `mo2`, `edition`, `gameExecutable`, `gameVersion` and `versionMatches`. The folder name may be arbitrary. A disabled core, mismatched edition or two active copies must be corrected before use. For a separate mods location locate the portable MO2 whose `ModOrganizer.ini` points at that exact directory and use `connect --mo2` with its absolute folder. Do not launch a different global instance to guess.
* `enabledProfiles` lists profiles containing this exact active mod. The default is the currently selected eligible profile, then the standard Skyrim Autotest profile for the edition or a sole match. Choose a dedicated profile matching the task with `--profile` when necessary. Never guess among unrelated profiles, edit personal saves or clone MO2. In a shared setup keep one test instance per edition and put each project in a separate profile. Keep the usual gaming instances responsible for Nexus links.
* Resolve missing dependencies from the pinned manifest and the instructions below. `status=blocked` contains a reason. Report any missing access or unverified runtime explicitly. `status=discovered` identifies a configuration, and `launchChecked=false` means live VFS and startup are still untested. Without a task, report this inventory, the queue and driver state and the available modes, then stop. Only install or launch what the requested task needs.
* Choose script for a fixed procedure or agent for a feedback loop. Use assist only for play with the user. [Player dialogue and local voice](player-dialogue.md) are optional. See `skyrim_autotest/AI_AGENTS.md` for tool requests. Use only commands and examples listed by this edition's `guide --json`.

For offline archive analysis, run the matching portable developer kit outside
MO2. It supplies `verify-load`, `verify-snapshot-series`, `verify-motion`,
`verify-photo` and the older `review-draft` command. Keep the run intact until these checks finish, then clean it up. Live save protection, observations and recovery run inside
both installed editions.

### Optional saved-profile checks

Run `python -I -B -X utf8 .\run.py --config <config.json> compatibility` against an open MO2 instance. Add `--profile <exact name>` to limit the review to one saved profile. Use `--research-token-file <path>` to select a read-only credential. The client calls the Bridge Research API and returns its original report. Check `readComplete` before reviewing the findings. Exit code 1 indicates a complete report with errors. Code 2 means an incomplete read or a blocked request. Use either this client or the direct HTTP procedure below for a given review.

For a static compatibility review, use the target instance's running MO2 API Bridge and matching Research add-on. Keep Skyrim closed. Do not launch MO2 as a side effect of checking readiness. Use the authorized local Bridge port and the matching `X-Token` header. Keep the token private. Confirm `GET /session` identifies the intended `profilesPath`, `capabilities.research.available` is true and `capabilities.research.modes` includes `compatibility`. If unavailable, report what is missing. The version string alone cannot confirm support.

Send `POST /research/start` with `{"mode":"compatibility"}` for all saved profiles. Add `"profile":"<exact name>"` for one. Keep the returned `id` and poll `GET /research/status?id=<id>&select=summary` until `terminal` is true. On `state=done`, inspect `summary.readComplete` and each `summary.profiles` entry. Report issues and gaps even when a job finishes. Errors and risks can remain after a complete read.

Read findings with `GET /research/status?id=<id>&select=/profiles/0/findings&offset=0&limit=50`. Use the profile index from the summary. Advance by the length of `result` until `total` is reached. Read `select=/projectionIssues` and `select=/recommendations` on the same job for context. For cancellation send `POST /research/cancel` with the job's `id`. If a read fails, times out or is cancelled, report that outcome. A saved-profile check cannot prove game behavior. Keep results in memory and leave profiles and mods unchanged.

### Optional observer mods (agent setup)

The core works without observer mods. Keep the edition prerequisites below, including SKSE, DevBench, MO2 API Bridge and the shared queue. For each extra observation install one matching SE or VR ZIP as a **separate** MO2 mod. Enable it in the test profile before connecting. Do not merge into the core, copy to Overwrite or stage a second DLL. Only enable trusted binaries after checking their archive hashes. SKSE loads enabled DLLs at startup even if the agent never requests a sample.

Run the normal profile connection again after changing the enabled set. The connector reads active mods, records their manifests and pins the physical DLL winners. For a hand-written config, include the exact enabled folder names in `required_mods`. Remove obsolete pins when changing versions. A missing required mod, wrong edition, duplicate provider or mismatched winner blocks the run. Select a provider with its supplied `test-extension` step. Disabling a mod and reconnecting removes it from new sessions. Close the game before switching.

[Geometry](geometry-plugin.md) reads actor meshes, selected vertices, weights and bones. It can include Havok in the same sample without installing a second observer. Havok alone observes rigid bodies and pose boundaries. CBPC requires matching CBPC and reports events. FSMP requires matching hdtsmp64 and reports bodies and constraints. Stock FSMP does not supply solver contact points. Use the matching plugin scenario and module hashes. Mod-specific Python tests are maintained by their own projects. See the repository guide `development/docs/source-tree.md` for the separate developer setup.

### One shared Skyrim Launch Queue

The installing agent runs `.\queue\Install.cmd --quiet` from either installed edition. Require exit code zero. It installs one external copy at `%LOCALAPPDATA%\Skyrim Launch Queue`, reuses a verified 0.5.1, 0.5.2 or 0.5.3 installation and refuses unknown contents. No viewer, extra download or second service is required. Read `START-HERE.md` there for upgrades and external tickets.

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

For basic VR checks leave HIGGS and PLANCK disabled. HIGGS 1.10.10 and PLANCK 0.8.3 produced shutdown access violations in test sessions. Keep a failing exit as a failure even if gameplay succeeded. This distribution does not replace third-party DLLs.

For virtual VR, use a test profile with completed in-game calibration. When setting up a fresh profile, you can give `connect` a separate, previously calibrated virtual player's `SkyrimPrefs.ini` with `--calibration "C:\TestBench\virtual-player.ini"`. The setup pins the file. Only the disposable profile receives the calibration. Keep the file unchanged. Windows can remain on another application during virtual controller tests. Autotest never requests foreground activation. This applies to the virtual file driver. Desktop keyboard input and real headsets have separate requirements.

Steam can keep the virtual driver loaded after VR closes. The agent must keep the queue reserved during recovery. With explicit owner permission a test configuration may set `allow_steam_client_restart` to `true` and `steam_exe` to the verified absolute path to `steam.exe`. Autotest will only request a graceful restart if the exact idle client retains the staged driver. Leave this disabled otherwise.

The Windows embeddable CPython 3.14.11 distribution is included unchanged in `python`. No system Python, pip, cloud account or bundled AI model is required to run a script. See `LICENSE` for Skyrim Autotest and `python\LICENSE.txt` for Python, Microsoft redistributables and other component notices. Use the Microsoft runtime files on Windows only and retain their notices.

## First run in PowerShell

After the offline check and queue verification, connect from that same directory. Use an external settings folder for each new configuration. Keep the reported configuration for later runs. To change the default runtime, pass `--runtime` with an absolute path outside game, MO2 and Git.

```powershell
$table = .\Autotest.cmd guide --json | ConvertFrom-Json
if ($LASTEXITCODE -or $table.installation.status -ne 'discovered') { throw $table.installation.reason }
$profile = $table.installation.profile
$dir = Join-Path $table.installation.runtime ('settings\' + [guid]::NewGuid().ToString('N'))
$setup = .\Autotest.cmd connect --profile $profile --directory $dir | ConvertFrom-Json
if ($LASTEXITCODE -or !$setup.configuration -or $table.edition -ne $setup.edition -or $profile -ne $setup.profile) { throw 'Connection failed' }
$cfg = $setup.configuration
$cfg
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

Use [the player dialogue guide](player-dialogue.md) to install the optional local Speech Broker worker, test it with a WAV and pair the player with a running agent. The archives contain neither weights nor audio recordings. Text works without any speech software.
