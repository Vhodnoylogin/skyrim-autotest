> Historical reference. For current commands see the [native guide](../native-actions.md).

# Skyrim Autotest | Agent setup

> This page covers the legacy 0.9.0 client. For Autotest 0.10.0 use
> [the native guide](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/native-actions.md) and [the Queue guide](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/queue/README.md).

Skyrim Autotest gives a coding agent a local API for launching Skyrim through a test profile, operating controls, reading the world and collecting evidence. Start by connecting the agent to the installed tools. Later, describe the behavior you want to check in your own words or provide a scenario.

## Install once

1. Use portable Mod Organizer 2 on Windows x64 with a dedicated test profile and the [requirements below](#requirements). Install a standard **64-bit CPython 3.11 or newer** outside the game. Use the same interpreter for SE, VR and the optional Dashboard. The core uses the Python standard library.
2. In MO2 choose **Install a new mod from an archive** and open **Skyrim Autotest - SE AE** or **Skyrim Autotest - VR** to match this instance. Enable one core. For an upgrade replace the old mod completely to avoid retaining files from the previous version.
3. Optionally install **Skyrim Autotest Physics** as a separate mod. Pick the same edition and only the observers the test needs. For shared stands install the separate **Skyrim Launch Queue (Dashboard)** once outside MO2.
4. In MO2 right-click the core and use **Open in Explorer**. Locate `SKSE\SkyrimAutotest\run.py`. Close MO2. Use a private working folder outside the game and MO2 for settings, scenarios and results.

## Connect an agent by API

Register a local MCP stdio server in your coding agent. Replace the interpreter, installed file path, exact profile name and work folder with your own. Use one server per profile. The example uses scripted tests.

```json
{
  "mcpServers": {
    "skyrim-autotest": {
      "command": "D:/Tools/Python/python.exe",
      "args": [
        "-I", "-B", "-X", "utf8",
        "D:/MO2/mods/Skyrim Autotest/SKSE/SkyrimAutotest/run.py",
        "api", "--profile", "My mod tests", "--work", "D:/Tests/MyMod"
      ]
    }
  }
}
```

The host starts one local process and exchanges JSON over standard input and output. No network listener or batch file is used for this API. The agent does not choose shell commands, the interpreter, MO2 paths or the profile through tool arguments. Give access only to a trusted agent. A scenario can control the game and the runner can change the test environment temporarily.

### First connection

Ask the agent to learn the installed interface and prepare a workspace. It can do this before you have a mod or test in mind.

1. Read this guide and `dependencies.json`. Use MCP `tools/list` to discover the tools and their input schemas. Call `autotest_guide` with `{}` and inspect `installation`, `platform` and `agent`. Confirm the edition, test profile, available actions and world queries. `installation.launchQueue` reports local detection only.
2. Reuse the private `--work` folder for this project and edition. Create missing directories for `tmp`, `logs`, `dumps` and `screenshots`. For results, use `runs` under the configured runtime, which defaults to the `runtime` subdirectory of the work folder. Keep existing files. Creating folders alone does not redirect game logs or enable capture.
3. Report what is connected, where results go and what remains unverified. Wait for the developer’s next message. Setup needs no scenario, code changes, reservation or game launch.

### When you request a test

* Use `autotest_guide` with no arguments for the complete guide. Use `{"section":"setup"}` for installation and runtime requirements, `{"section":"platform"}` for world queries and actions or `{"section":"examples"}` for the example index. Static sections skip MO2 profile discovery.
* Read a sample with `autotest_example`, for example `{"name":"se-world-smoke.json"}` for SE. Choose a scenario compatible with the actual profile and define assertions for your mod.
* Call `autotest_check` with `{"scenario": <scenario object>}`. The call prepares settings and validates the scenario, returning a `checkId` and input hashes. It does not start the game or ask for a turn. To restrict the agent to a file you prepared, add `--scenario` and its absolute path to the server arguments and call `autotest_check` with `{}`.
* For an authorized run call `autotest_start` with `{"checkId":"<returned ID>"}`. Keep this connection and poll `autotest_status` with the same ID until `terminal` is true. An optional `waitMs` from 0 through 5000 waits for interactive readiness or completion. A response with `terminal=false` after the wait leaves the job running. This option never grants another attempt or extends a deadline. Repeating start for that ID returns the current status. A new successful check supersedes an unstarted one. A check is tied to this process.
* Read `result` and `evidence` in the last status response. The API checks the run ID, admission ID and input hashes before reporting check counts, the first ten unsuccessful step names, game exit, original saves and restoration error count. For complete observations see `result.json` and `report.md` in the run folder. Separate the scenario verdict, game exit and restoration. A clean recovery alone does not prove the test passed. See [cleanup](#clean-up-after-every-attempt).

For feedback during play add `--mode`, `agent` to the server arguments. After the scenario reaches `interactive=true` use `autotest_action` with the current `checkId`, a unique `event` and an `action` object. See [live agent](#live-agent) for the action format. Use `autotest_finish` with `checkId` and wait for terminal status. Never repeat an uncertain action under a new event ID.

Use `--mo2` for a separate mods location. For a host-prepared configuration put `--config` and the file path **before** `api`, omitting `--mo2`. A discovered installation uses `runtime` under the work folder by default. Use `--runtime` to choose a different location for runs and recovery. A fresh directory works for virtual VR input.

### Dashboard is optional

Dashboard and Skyrim Launch Queue are one product. Both editions look for it in the configured `SKYRIM_LAUNCH_QUEUE` directory, the standard Windows user installation or the shared tools directory beside MO2. Discovery verifies the Dashboard module without importing it, opening its database, polling a service or joining the queue.

* **Absent** (`direct`) — Autotest runs the normal host, game and restoration checks and launches directly. No ticket is created.
* **Installed** (`queue`) — only starting a run requests a shared turn. The runner holds that turn through cleanup. Do not reserve a second one. Adjust `--queue-timeout` in seconds if necessary. The default is 1800.
* An incomplete or changed installation, an occupied queue and an unsuccessful request are different from an absent installation. Resolve a damaged installation. Let a pending request wait for its turn. On `queue_wait_expired` check `queueWait.withdrawn` before requesting another.

Use the Dashboard guide for manual reservations and recovery on a shared stand. Dashboard needs no open viewer.

For an upgrade, update MO2 API Bridge first, then each Autotest core, then Launch Queue. Finish outstanding runs and recovery before switching versions. Follow the maintenance steps in the Queue archive's `INSTALL.md`. The installer preserves a compatible older installation. Update every core to 0.7.0 or later before installing Queue 0.6.0. Autotest 0.6.4 rejects that queue. The new core also works with Queue 0.5.1 through 0.5.5 or without a queue.

For compatible sessions the queue can keep a portable MO2 instance open and switch to the requested profile. Two manual VR sessions can also share a running headset service if the executable, runtime and driver mode match. Finish the game and verify restoration first. Read `reuse` on the next grant before starting another process. See `INSTALL.md` in the separate Queue archive for the handoff commands and exclusions.

Autotest waits up to ten minutes for downloads in an MO2 instance it owns, including pending requests and final file writes. A new transfer can defer a close. If a transfer pauses, fails or cannot be verified, leave MO2 open, resolve the issue and recover the same session. Keep the work folder and ticket until restoration completes. An idle notification alone gives no permission to close someone else's MO2.

If MO2 shows only old, empty partial downloads, check `downloadActivity.preexistingPaused` in the Bridge session. The tested build counts verified entries that were already paused at startup separately. A resumed transfer that pauses again blocks closing. Leave existing download files in place when diagnosing the queue.

### Clean up after every attempt

The agent that starts a test owns its cleanup, including a blocked start, timeout or crash.

1. Check free space before staging. Use the owner's work drive for runtime, settings, scratch and results. Set `--runtime` and `--directory` explicitly when needed. Keep work outside Git, MO2 and the game. Never move the workload to a system drive to avoid cleanup. Reuse the existing test instance.
2. Leave the original profile, saves, mods, game files and settings intact. Do not make copies of the installation or archive entire runs. The runner may temporarily copy files that can change, including MO2 settings, Overwrite and managed VR files. After restoring and checking the originals, it must remove those copies. Verify `backupCleanup.phase=complete` when reported and check that the run has no leftover `backups` directory. Never remove a backup before restoration completes.
3. Confirm `restored=true`, `restoreErrors=[]`, unchanged original saves and, for queued runs, `launchNoticeClosed=true` in the managed result. For an interrupted run keep the original runtime and recovery inputs intact, use `recover`, and resolve any corresponding queue entry before deleting anything. A preflight refusal before a run exists still requires cleanup of your own scratch.
4. Check `skseLogCleanup` in each attempt's `result.json`. The runner automatically removes verified new SKSE logs, including CrashLogger reports, after collecting the evidence. Report preserved candidates and their reasons. Never clear the SKSE folder or delete by filename pattern or modification time. An older log can change during play.
5. Finish the requested checks. Record the verdict, versions and any reproducible failure in the test or report. Remove your disposable logs, dumps, captures, extracted files, duplicate outputs and run directory once all consumers are done. Keep only requested deliverables and fixtures still needed. Do not remove the shared queue, dependencies or another agent's data.
6. Remove a profile or staging mod you created in MO2 after checking ownership and obtaining a maintenance turn if Dashboard is installed. Never reserve a second turn around a managed run. Report the space released and explain anything left behind.

### Discover the installation

Run all commands from the installed physical `SKSE\SkyrimAutotest` folder, outside the game and MO2. Resolve it from the supplied path. Read this file and `dependencies.json` first. Keep credentials and tokens local. Use the same Windows account as MO2. Run `python -I -B -X utf8 .\run.py guide --json` and inspect `installation` before changing anything. This reads files, including the actual MO2 mod lists. It does not start a game, open MO2, connect to a service or write a profile.

* Check `modFolder`, `mo2`, `edition`, `gameExecutable`, `gameVersion` and `versionMatches`. For SE/AE, versionMatches compares the executable with the tested build. A mismatch is advisory. Check runtimeWarning and unavailableFeatures, then check live tool registration before requesting any optional operation. VR still requires the matching VR executable. The folder name may be arbitrary. A disabled core, mismatched edition or two active copies must be corrected before use. For a separate mods location locate the portable MO2 whose `ModOrganizer.ini` points at that exact directory and use `connect --mo2` with its absolute folder. Do not launch a different global instance to guess.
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

### Read world state through Autotest

Use the `platform.worldSnapshot` example or send a `platform` step with `operation` set to `world.read` and `request` set to `{"observation":"world.snapshot","refs":["0x14"]}`. Check `refs.0.loaded3D` for the player model. Autotest selects the in-game reader, checks its binding to this session and restores temporary files. You do not need to install another mod for this operation.

### Optional observer mods (agent setup)

The core works without observer mods. Keep the edition prerequisites below, including SKSE, DevBench, MO2 API Bridge and Address Library. Select the required observers in the **Physics** installer as one **separate** MO2 mod. Enable it in the test profile before connecting. Do not merge into the core, copy to Overwrite or stage a second DLL. Only enable trusted binaries after checking their archive hashes. SKSE loads enabled DLLs at startup even if the agent never requests a sample.

Run the normal profile connection again after changing the enabled set. The connector reads active mods, records their manifests and pins the physical DLL winners. For a hand-written config, include the exact enabled folder names in `required_mods`. Remove obsolete pins when changing versions. A missing required mod, wrong edition, duplicate provider or mismatched winner blocks the run. Select a provider with its supplied `test-extension` step. Disabling a mod and reconnecting removes it from new sessions. Close the game before switching.

[Geometry](geometry-plugin.md) reads actor meshes, selected vertices, weights and bones. It can include Havok in the same sample without installing a second observer. Havok alone observes rigid bodies and pose boundaries. CBPC requires matching CBPC and reports events. FSMP requires matching hdtsmp64 and reports bodies and constraints. Stock FSMP does not supply solver contact points. Use the matching plugin scenario and module hashes. Mod-specific Python tests are maintained by their own projects. See the repository guide `development/docs/source-tree.md` for the separate developer setup.

### Requirements

Use Windows x64, Steam, a matching SKSE or SKSEVR registered as **SKSE** in portable MO2, the matching Address Library, [MO2 API Bridge](https://www.nexusmods.com/skyrimspecialedition/mods/194799) and one active [DevBench 1.44.0 or later](https://www.nexusmods.com/skyrimspecialedition/mods/181326) provider. Install prerequisites separately. See `dependencies.json` for the reference versions and capabilities.

Use [DevBench 1.44.0 or later for Skyrim](https://www.nexusmods.com/skyrimspecialedition/mods/181326?tab=files&file_id=867999). The reference archive and DLL hashes are in `dependencies.json`. For a saved world, Autotest requires an ordered native load with `postLoadGame.data.loaded=true`, then checks that the expected world is playable. Autotest discovers support for batched menu reads, reference poses, save plugin checks and the optional `devbench-files` mapping at runtime. If `pluginCheck` reports missing or unknown plugins, review the profile and save before launching again. Keep pinned providers for advanced scenarios that require them.

Install the matching SKSE **Scripts** folder as well as the loader. Keep the compiled `.pex` files enabled in the test profile. An earlier DevBench version crashed while listing functions with object arrays. For affected stock classes Autotest reads `Scripts/<Class>.pex` using DevBench `files.read` through the running game's Data view. If that read fails, check the winning script in MO2 and the provider's `data` and `base64` support. Do not retry with a direct `papyrus describe ObjectReference` request.

Start with a dedicated test profile and backups. Use separate Bridge ports for SE and VR. On MO2 2.5.2 check that `GET /session` reports `capabilities.guardedMO2Close=true` and `capabilities.downloadActivity="mo2-download-state/1"` for automatic shutdown. Existing Python Bridge installations use the legacy profile setup. Reconnect into a new directory when changing implementations.

### Native MO2 API Bridge 3.0

1. Check the live capabilities listed under `nativeEnvironment` in `dependencies.json`. Native `connect` selects `bridge_environment` automatically. It can discover the installation while MO2 is closed. Actual profile, plugin order, VFS and deployment checks happen on the disposable copy during the managed run. Bridge works with a ready game root or a supported root manager. Use only one of Root Builder and RootDNA.
2. For shared Overwrite settings, create a separate UTF-8 copy of DevBench's JSON with `alwaysActive` set to `true` and all other settings preserved. Follow the Bridge guide to register it in `<MO2>/runtime/MO2ApIBridge/environment-resources.json` as a `stagedPlugin` for `SKSE/Plugins/devbench/config.json`. Pin its SHA-256 and use `beforeSha256` for an existing Overwrite file, even if identical. Registration stays local. Keep credentials private.
3. For agent mode or world snapshots, also register the current edition's `SKSE/SkyrimAutotest/skyrim_autotest/SkyrimWorldObserver.dll` as a `stagedPlugin` for `SKSE/Plugins/SkyrimWorldObserver.dll`. Update its digest after changing the core. When File Watchdog is active, use separately installed providers with explicit `vfs_pins` for the ready settings and reader. Bridge refuses temporary staging in that case.
4. For test saves, check `nativeOwnedSaves` in the same manifest. The game must see a unique probe in its own save view. After a checkpoint, Autotest verifies both files and keeps them in `<runtime>/runs/<runId>/saves/`. Bridge restores the original profile after verifying the client's receipt. If recovery is required, keep the instance, its temporary profile and the current ticket until recovery completes.

In virtual VR an exact late prompt from a mod can block an owned load. To authorize one answer per load, enable `allow_owned_save_load` and specify `owned_fixture_confirmation` with the exact localized `bodyText`, both `buttons` in order and the zero-based `index`. A changed choice remains blocked. This never applies to new games, physical VR or imported VR saves.

### Virtual headset and controllers

**The VR core includes the compiled x64 driver and its settings.** Use the default virtual input route. You need no compiler, separate driver download or manual copying into the VR runtime. Keep the installed Vive controller profile available. Autotest stages the driver for the managed session and restores the original files on exit.

1. Read `installation.vrFileDriver` in `autotest_guide` or `vrFileDriver` in `autotest_check` or `config-check`. Expect `ready=true`, `source=bundled` and `protocolVersion=2`. These are offline file checks.
2. If any file is missing or changed, replace the complete VR core in MO2 and reconnect. Autotest ignores old `driver-build` caches. Leave any files used by earlier versions alone.
3. For a live test, verify the headset and both hands with `input` → `vrTrackedSet`. After sending a pose or button command, compare the game’s observation with the requested input. A driver acknowledgement alone cannot establish what the game received.

For a physical headset, pass `--hardware-driver NAME` with its actual installed driver when connecting. This route uses the physical controllers. Advanced scenarios may require HIGGS, VRIK or a matching save fixture.

For basic VR checks leave HIGGS and PLANCK disabled. HIGGS 1.10.10 and PLANCK 0.8.3 produced shutdown access violations in test sessions. Keep a failing exit as a failure even if gameplay succeeded. This distribution does not replace third-party DLLs.

For virtual VR, use a test profile with completed in-game calibration. When setting up an uncalibrated profile, you can give `connect` a separate, previously calibrated virtual player's `SkyrimPrefs.ini` with `--calibration "C:\TestBench\virtual-player.ini"`. The setup pins the file. With native Bridge, register the same file as a `vrCalibration` resource first. Only the disposable profile receives the calibration. Keep the file unchanged. Windows can remain on another application during virtual controller tests. Autotest never requests foreground activation. This applies to the virtual file driver. Desktop keyboard input and real headsets have separate requirements.

Steam can keep the virtual driver loaded after VR closes. The agent must keep an existing ticket open during recovery. With explicit owner permission a test configuration may set `allow_steam_client_restart` to `true` and `steam_exe` to the verified absolute path to `steam.exe`. Autotest will only request a graceful restart if the exact idle client retains the staged driver. Leave this disabled otherwise.

On restart both Steam commands receive the Windows user’s TEMP and TMP directories, independent of the runner. To use a permanent folder on a test drive, set `steam_client_temp` to its existing absolute path outside the test runtime, game and MO2. Keep this directory after the run. Steam and its helpers may still use it.

## Optional manual setup and diagnostics

Use PowerShell in the installed `SKSE\SkyrimAutotest` folder when diagnosing a setup outside MCP. Use the same runtime as the API.

```powershell
$profile = 'My mod tests'  # Same profile as the MCP server
$runtime = 'D:\Tests\MyMod\runtime'  # Same runtime as the MCP server
$table = python -I -B -X utf8 .\run.py guide --json --profile $profile | ConvertFrom-Json
if ($LASTEXITCODE -or $table.installation.status -ne 'discovered') { throw $table.installation.reason }
if ($profile -ne $table.installation.profile) { throw 'Unexpected test profile' }
$dir = Join-Path $runtime ('settings\' + [guid]::NewGuid().ToString('N'))
$setup = python -I -B -X utf8 .\run.py connect --profile $profile --directory $dir --runtime $runtime | ConvertFrom-Json
if ($LASTEXITCODE -or !$setup.configuration -or $table.edition -ne $setup.edition -or $profile -ne $setup.profile) { throw 'Connection failed' }
$cfg = $setup.configuration
$cfg
```

Pick a scenario matching the enabled mods. For a VR profile with Realm of Lorkhan, change `startup.json` to `vr-realm-smoke.json` before exporting.

```powershell
$scenario = Join-Path (Split-Path $cfg) 'smoke.json'
$name = if ($table.edition -eq 'se') { 'se-world-smoke.json' } else { 'startup.json' }
if (Test-Path -LiteralPath $scenario) { throw 'Choose a fresh scenario filename' }
$example = python -I -B -X utf8 .\run.py guide --json --example $name
if ($LASTEXITCODE) { throw 'Scenario unavailable' }
$example | Set-Content -LiteralPath $scenario -Encoding utf8
python -I -B -X utf8 .\run.py --config $cfg config-check --scenario $scenario
if ($LASTEXITCODE) { throw 'Invalid configuration or scenario' }
```

The managed `run` command obtains a turn if Dashboard is installed and runs preflight before opening MO2. For a separate diagnostic on an idle stand use `python -I -B -X utf8 .\run.py --config $cfg preflight --profile $profile`. A `session_busy` response means another test or recovery holds the stand. If Dashboard is installed, the managed command joins the queue once. Resolve any other preflight errors before proceeding.

The VR startup example expects virtual controllers and QASmoke. The Realm example starts a new game in RealmLorkhan and checks both tracked hands and the headset. Direct QASmoke startup crashed during rendering on one modded VR test profile. Use a scenario matching your initial cell and devices. Never use a personal save as a fixture.

```powershell
python -I -B -X utf8 .\run.py --config $cfg run --json --requester "My test" --profile $profile --scenario $scenario
```

Wait for exit. Require code zero, `result: passed`, `restored: true` and, for queued runs, `launchNoticeClosed: true`. In the returned `run` directory check `report.md` and `result.json`, including the game exit and an empty `restoreErrors` list. Keep failed evidence. Never replay an uncertain action.

If recovery is required, keep any ticket open. Use `python -I -B -X utf8 .\run.py --config $cfg status` and `python -I -B -X utf8 .\run.py --config $cfg recover` with the original runtime. Verify restoration before closing an interrupted managed notice. Only if the original notice remains in `recovery`, use `python -I -B -X utf8 $q close --id $notice.id --requester $notice.requester --restored` with `$q` pointing to Dashboard’s `run.py` and `$notice` taken from that run's `result.json` field `launchNotice`. Verify the queue again. The recovery of a failed run does not turn it into a pass.

## Live agent

Use `connect --mode agent` with the same MO2 and profile, or use `python -I -B -X utf8 .\run.py --config $cfg connect --mode agent --profile $profile` with a prepared script configuration. Set `$cfg` to the new configuration path. Run the selected scenario with this configuration. Once its steps finish, the game waits in `interactive-session`. Use another terminal for the agent. Set `$run` to the live directory for that exact run under the reported runtime's `runs` folder. The hold lasts 900 seconds by default. Use `--seconds` when connecting to set another bound.

```powershell
python -I -B -X utf8 .\run.py act --run-directory $run --id view-1 --inspect scene
python -I -B -X utf8 .\run.py act --run-directory $run --id player-1 --inspect player
python -I -B -X utf8 .\run.py finish-interactive --run-directory $run
```

Read each result before choosing the next request. To issue a tool command, replace `--inspect scene` with `--request FILE` and supply a UTF-8 JSON object such as `{"schemaVersion":1,"operation":"tool","tool":"inspect","args":{"kind":"scene"},"timeoutSeconds":5}`. Use a fresh ID per action. Retrying the same ID and payload queries the existing command. Never resubmit an uncertain action with a new ID. Check the observed effect, end the session, then wait for the original process to finish restoration.

For mod-specific read-only tools, see `docs/plugin-api.md` in the matching full developer kit. Ask the mod author for their pinned observer and scenario. Plugin reads require explicit opt-in and a prepared scenario step.

## Playing outside a test

The core keeps its driver and native readers under `SKSE/SkyrimAutotest`.
Leaving the core enabled in a regular profile does not register a VR driver
or replace the game's OpenVR DLL. DevBench and the optional physics plugins
are separate SKSE plugins. Keep those in test profiles.

Manual play can use OpenComposite. An automated virtual headset needs the
stock OpenVR API. With native Bridge, the manager checks the virtual profile
and deployment before starting SKSE. A pending deployment from a different
instance must be returned by its owner before a virtual test.

## Optional speech setup for an agent

Use [the player dialogue guide](player-dialogue.md) to install the optional local Speech Broker worker, test it with a WAV and pair the player with a running agent. The archives contain neither weights nor audio recordings. Text works without any speech software.
