> Historical reference. For current commands see the [native guide](../native-actions.md).

# Cold startup with the SteamVR synthetic device adapter

For a cold Skyrim VR run, the executor admits SKSE after SteamVR has connected
its automatic Room Setup scene. The executor observes SteamVR's calibration
201 decision, `vrmonitor`'s dispatch request and the room process's scene
connection. It checks those events against current process identities under
the exact SteamVR runtime. The source derives from the general launch and
custody portions of the retained VR qualification work. CLAW's fixture and
mod-specific preparation remain with that case.

In retained VR13b, SteamVR's later room launch displaced a Skyrim process that
the executor had already started. The subsequent retained `20261122-134215-068e08`
case used a room-first startup, reached the Realm of Lorkhan and restored its
prepared environment. That case included a preconfigured in-game height
fixture. Its records support the startup ordering and process custody route.
The common executor build still needs qualification in a fresh authorized
Polygon attempt, including real controller and world assertions.

## Prepare the configuration

Use `prepare-vr` to generate the SteamVR policy from the same OpenVR paths
file used by the game configuration. The default is the Windows user
registration. Supply the explicit path for a different installation.

```powershell
python C:/Tools/SkyrimAutotest/run.py prepare-vr --openvr-paths "$env:LOCALAPPDATA/openvr/openvrpaths.vrpath"
```

Copy the `vr_process_custody` field from the JSON output into your VR
`config.json`. The default field is `{"mode":"current-steamvr-children-v1"}`.
Use it in place of the older hash catalogue for ordinary runs. The command checks
the registered runtime and log directory and leaves your files untouched.
Before each VR run, Autotest records the current SteamVR image hashes and uses
that snapshot for launch, child process admission and recovery. A completed
SteamVR update between runs needs no configuration change. If the startup
executable changes after preflight, Autotest refuses to launch it. Child
processes must still match the admitted images and owned process lineage.

For exact replay, use `prepare-vr --exact` to generate a policy that requires
the same registered runtime path and image hashes in later runs. To review an
update against an existing exact policy, select the installed SteamVR build ID:

```powershell
python C:/Tools/SkyrimAutotest/run.py prepare-vr --review-from C:/Tests/previous.json --expected-build 27305959 --openvr-paths "$env:LOCALAPPDATA/openvr/openvrpaths.vrpath"
```

Run the review with Skyrim, SKSE and SteamVR closed. Autotest matches
Steam app 250820 and the requested build to the registered Steam library,
checks the Windows Authenticode trust result and Valve signer of each
changed image, and rechecks the files and process inventory before returning.
The report lists the previous and replacement hashes and pins the manifest
observed during review. Save it beside the old configuration, then copy its
proposed custody field to the exact replay configuration. Exact replay
preflight checks those hashes again and refuses subsequent executable changes.

The VR core for MO2 uses its own x64 adapter and two pinned settings files for
virtual input. Confirm `vrFileDriver.ready` and `source=bundled` in `config-check`.
Use a clean runtime if desired. Qualification records `bundledDriverSha256` and
`fileAdapterSha256` and checks the files again before SKSE dispatch.

For standalone full-cycle qualification, put the pinned upstream null-driver ZIP in
`<autotest-runtime>/dependencies/driver-0ce091e.zip` alongside the
`driver-build` directory. The ZIP supplies SteamVR's stock driver
resources. Use the `driver.archive` URL and `driver.archiveSha256` from
[`dependencies.json`](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/tools/build/dependencies.json), or an existing matching copy.
Include the archive as a pinned input in the qualification order.
`config-check --qualification` verifies the ZIP and the external adapter
separately. A qualification with a missing or changed ZIP stops before setup.

The file adapter seeds a standing pose through the owned frame protocol.
Setup snapshots the frame, acknowledgement and both publication temporary
files for restoration. The stock `devkit` backend seeds poses through the
legacy Devkit `Actions` folder. The `configured` event records the selected
backend, installed driver hash and initial pose source.

## Optional startup call sites

For a virtual VR stall before the DevBench handshake, the wait chain may
show only one thread. To record call sites with trusted local x64 CDB, add
`vr_startup_stacks` to a private VR configuration. It is off by default.
Use it separately from `crash_capture`. Supply verified local paths and
lowercase SHA-256 values for the debugger and adjacent support files.

```json
{
  "vr_startup_stacks": {
    "provider": "cdb",
    "executable": "D:/Debuggers/x64/cdb.exe",
    "sha256": "<cdb.exe sha256>",
    "supportFiles": [
      {"path": "D:/Debuggers/x64/dbgeng.dll", "sha256": "<dbgeng.dll sha256>"},
      {"path": "D:/Debuggers/x64/dbghelp.dll", "sha256": "<dbghelp.dll sha256>"}
    ],
    "maximumAttachSeconds": 10
  }
}
```

Include `dbgcore.dll` and `symsrv.dll` if present. Configuration and each
observation recheck the pins. CDB runs in
[`-pvr` mode](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/cdb-command-line-options)
without suspending the game. Network symbols and shell commands are disabled.
The executor checks process and thread identities before and after the sample
and checks the selected PID and thread in the response. It keeps up to 32
call sites without raw addresses or a transcript. No dump is requested.
If Windows cannot describe the wait chain, the call-site observation can
still proceed after rechecking the same running process and thread.

Compare `devbenchStartupFailure.threadWaits[].threadId` with
`devbenchStartupFailure.logs.loaderThreadId` before attributing a stack to SKSE.
The oldest thread can differ from the loader. Unsuspended reads may miss frames
and the nearest symbol can be far from the actual function. The call sites
cannot establish readiness or authorize another attempt. Follow the
[Launch Queue procedure](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/launch-dashboard.md#waiting-for-devbench).

### Interpreting a stall before PostLoad

In a one-attempt Skyrim VR 1.4.15 run on 2026-12-28, SKSE reported that
[DevBench 1.43.0](https://github.com/alandtse/devbench/blob/v1.43.0/src/platform/skyrim/main.cpp#L101-L160)
loaded. The last plugin check named Skyrim VR Tools.
There was no matching completion line, PostLoad dispatch or server marker.
The final poll (140) rejected both discovery paths. That executor reported
the same error for old and future timestamps and retained no thread stacks.
The exact native wait remains unknown. A repeat with identical active inputs
completed 241 steps. Keep the plugin check as a location in the startup
sequence, never as grounds to remove a mod or accept an older endpoint.

Two separate Launch Queue controls exercised the same loading interval
using temporary test plugins in a disposable profile.

* A bounded 36.5-second delay in SKSEPlugin_Load finished inside the existing
  window. The original process passed with frames 0 and 23.
* A test-only plugin consumed a single signaled auto-reset event on load.
  Only that process requested a 175-second sleep. Two non-suspending samples of
  the SKSE loader showed SleepEx inside the test plugin. Windows reported
  no wait cycle. At 150 seconds all 268 path reads were prelaunch, with zero
  health requests and zero subject checks. The executor preserved the failure
  and forced stop (125), restored 102 paths and removed the rollback files.
  Under the same ticket and attempt limit of two, the next process passed
  using frames 0 and 32, completed five scenario steps and exited normally.
  Both attempts left the original saves unchanged. Neither delay plugin
  ships in the mod.

These controls validate detection and recovery. To diagnose a new native
incident, retain the actual failing thread evidence before clearing that run.

## Interpret the evidence

The startup checks use the original phase deadline and fresh complete log
records. A same-process Room Setup reconnect may settle under that deadline.
The executor records one durable SKSE dispatch intent, verifies the boot,
instance and copied profile against fresh Bridge replies, and samples the
room again before sending the guarded request. New VR launches and restarts
require a Bridge that advertises the same guarded targets and retained
[operation evidence as SE](se-session-lifecycle.md#confirmed-process-and-owned-save-mapping).
`prelaunchTarget` identifies the verified MO2 process and Bridge context for
the reserved operation. When a check prevents dispatch, the outcome is
`not-sent`. For a lost reply, the executor reads
back the original operation using its reserved caller and operation IDs.
An unavailable or ambiguous receipt remains unknown. The ledger retains the exact process and log evidence for this
decision. `run-review.json` summarizes whether room proof was recorded, the
SKSE request disposition, and whether gameplay readiness was later recorded.

After the initial VR dispatch, the executor requires the Bridge's retained
launch key and handle-backed SKSE loader receipt. The same Bridge boot, MO2
process and profile must still own the record. The reported Skyrim VR child
must have been born during the retained loader's lifetime and agree with a
fresh native process inventory. A reconciled operation still needs that exact
live child or an exact already-closed child during recovery. An unresolved dispatch without an exact
loader receipt defers shutdown and restoration, even if Skyrim is absent from
the process list. Use the original attempt and its retained evidence when
reviewing this state. The executor does not repeat the launch request.

`processStartup` in the run review records the loader binding separately from
DevBench attachment. The latter requires two advancing game-frame samples
from one endpoint and one fresh runtime-file generation tied to the exact
owned game. The common bootstrap verifies gameplay readiness afterwards.
The retained `20261122-134215-068e08` evidence contains this Bridge contract
from version 2.3.7.

An in-scenario restart uses the same retained loader and DevBench checks. It
consumes a declared restart slot and checks the immediately preceding game and
loader against the same MO2 boot, instance and profile. The executor reads
their closed Bridge record and confirms an idle game process inventory before
dispatching SKSE once. `processRestarts` records each restart separately from
the initial launch. A verified save load and world readiness are still required
before scenario actions resume. Historical VR restart archives verify that the
process was replaced and the test environment restored. They predate the full
retained-handle proof, so the updated restart needs live qualification.

This admission currently covers the automatic calibration201 scene route.
Other calibration routes need their own positive evidence. The source makes no
chaperone or physical room calibration changes. It still checks the loaded
world in the common bootstrap. During teardown it uses the original exact
runtime custody, the controlled room and monitor close sequence, and verified
quiescence before restoring tracked files. Ambiguous close outcomes preserve
the recovery boundary. Recover private historical attempts through their
frozen executor and configuration.

If a verified helper vanishes before its planned ownership is recorded, the
executor checks a fresh process inventory and repeats the identity lookup
under the original deadline. Confirmed absence discards the pending plan and
starts custody discovery again. The journal records the absence separately
from exit evidence. A reused PID or a process already under custody still
requires its original identity and exit proof.

## A disappearing SteamVR helper

The Windows process list and the subsequent attempt to open a process are
separate observations. A short-lived child can disappear between them.
An earlier VR run reported this symptom for vrwebhelper.exe. Its record
alone cannot distinguish a vanished child from an inaccessible one.

The narrow retry in `vr_process_custody.py` applies only to a previously
unowned leaf named vrwebhelper.exe. Its parent must be the certified
vrwebhelper.exe instance with the pinned image. Opening the child must
return Windows error 87. Two fresh inventories must omit the PID and its
children, both probes must still return 87, and the exact parent must stay
alive. A reused PID, access denied, incomplete inventory, changed parent
or expired deadline still blocks admission. A `vr-stale-helper-snapshot`
event discards the obsolete observation. It grants no control over a
process and cannot certify an exit. Previously owned processes still need
their own exit evidence.

### An already owned helper takes time to disappear

After Windows accepts a quit message for the certified monitor, an owned
`vrwebhelper.exe` may still appear in the Windows process list while its
path is no longer queryable. The short discovery window can end before that
row disappears. During stop-and-restore only, the executor may yield its
lock and recheck the whole list within the **original** shutdown deadline.
It requires the same parent PID, the original certificate and the retained,
identity-verified handle. Each pass repeats the foreign game guard. The
heartbeat skips adoption on a pending sample. No helper receives a close or
terminate request. A missing path by itself never establishes an exit.

The independent guardian retains read/synchronize handles to live members
already certified by the active runner, except the launch parent. If recovery
is necessary, it checks the run, runner, launch intent, image policy and each
certificate again under the session mutex. A handle can support the usual
two exit observations and process inventories. It confers no new ownership.
An exit that predates all verified captures remains unknown. For an older
session, changing executors cannot recreate a lost handle. Keep the recovery
ticket and original files until restoration is proven.

### Previous Windows boot on a 0.5.1 virtual VR stand

After a Windows restart the original process handles are gone. The
`recover_vr_reboot.py` companion can document that the
recorded processes belonged to a previous Windows boot. It cannot establish
how they exited. This developer tool is separate from the installed mod.
It targets the local `D:\Skyrim Modding` workspace and the original 0.5.1 VR
executor. Ordinary startup, shutdown and guardian checks are unchanged.

Use it only on your own interrupted, single-run runtime. Keep the original
Launch Queue ticket in recovery. Verify ownership and status separately.
The tool checks the ticket ID in the run, without accessing the queue.
The last manual `recover` must have stopped with
`Exact owned exit is UNKNOWN; no retirement` on an admitted SteamVR member.
Other recovery failures, hardware, a borrowed MO2, unresolved launches,
partial file restoration and pending shutdown requests require separate
investigation. Preserve the run and all backups until restoration succeeds.

In PowerShell, use the absolute path to this repository for `$repo` and
the original mod's `SKSE\SkyrimAutotest` directory for `$executor`.
Supply the original absolute configuration path, run ID and ticket ID.
Use the ID, never a queue secret. Run on the same Windows host, outside
a restricted process sandbox, with access to the complete host process
list and System log.

```powershell
$python = Join-Path $executor 'python\python.exe'
$tool = Join-Path $repo 'development\tools\recover_vr_reboot.py'
$inputs = @('--config', $cfg, '--run-id', $runId, '--ticket', $ticketId)
& $python -B -I -X utf8 $tool @inputs
```

In the portable VR developer kit, the same script is at
`tools\recover_vr_reboot.py` relative to the kit root.

The default read-only check requires two consistent readings of the latest
Kernel-General event 12, the CIM boot time and Windows uptime. All previous
process births and original launch timestamps must precede that boot.
Each pass brackets read-only probes of every old PID with full process
inventories. Reuse, access denial, an incomplete inventory or another
game, MO2 or SteamVR instance stops the check. It also verifies the
original executor, SteamVR image catalogue, guardian, ownership records,
configuration, run files and backup hashes.

After a `verified` response, review the run ID and counts. For the same
unchanged run, set `$check` to the full digest printed in that response.
The next step repeats the checks under the session mutex. It appends
`previousBootRecovery` and separate prior-boot retirement records in one
atomic checkpoint. It keeps the original ledger, known exits and failure.

```powershell
& $python -B -I -X utf8 $tool @inputs --record $check
```

Only after `recorded`, run the unchanged installed
`python -I -B -X utf8 .\run.py --config <original-config> recover`. A checkpoint alone
leaves `restored=false`. A changed input, an ambiguous write or any refusal
requires inspecting the current state before another action. Do not edit
the ledger or apply another checkpoint to an already recorded run.
If Steam holds the staged driver, keep the ticket and follow the existing
Steam restore permissions. The companion cannot restart Steam. Confirm
all original hashes and absences, save custody, profile removal and
`done`, `restored` and empty `restoreErrors` before closing the ticket.
Discard only the run's own temporary files and rollback copies afterwards.

## Gameplay succeeded but the process crashed at exit

Check `scenarioResult`, `gameTermination`, `heartbeatHealth`, `saveCustody`,
`restored` and the managed `launchNoticeClosed` separately. A completed
scenario and a closed ticket can coexist with an access violation.
Keep the failure even if the quit request reached the main menu.

On Skyrim VR 1.4.15, HIGGS 1.10.10 reproduced an exit access violation
without VRIK, PLANCK, test observers or a grab. VRIK alone exited normally.
Matching symbols on nine HIGGS dumps identified two shutdown paths.
Six reached the static Havok pair array destructor in
`GetContainedRigidBodies`. Three released a world reference from
`g_physicsListener`. After isolating those paths, a run with PLANCK 0.8.3
exposed another static Havok array destructor, `g_scratchHkArray`.

For a diagnostic comparison, the modified builds scoped scratch storage
to the call and detached the HIGGS world reference only at process
termination. Two 38-step left-handed tests with the modified pair exited
with code zero, unchanged saves, restored state and closed tickets.
The public archives do not patch or redistribute those engines.
For unrelated tests use a dedicated profile without those dependencies.
For physics tests identify the exact engine builds and keep a clean
control. The helper retry cannot fix a native destructor crash.

## Installed hardware route

An owned hardware test uses the installed SteamVR driver and the existing
SteamVR configuration. Set `vr_hardware` alongside `vr_process_custody` in
the frozen VR runner config. Set `driver` to the provider directory name
for that stand. Pin the lowercase SHA-256 of the three installed files.

| Field | File |
| --- | --- |
| `driverSha256` | `SteamVR/drivers/<driver>/bin/win64/driver_<driver>.dll` |
| `runtimeApiSha256` | `SteamVR/bin/win64/openvr_api.dll` |
| `openvrApiSha256` | `SkyrimVR/openvr_api.dll` |

`config-check --scenario`, standalone preflight, and Polygon's ordinary
worker use the same configuration. Use a normal `steps` scenario, an
explicit `startMode: "new-game"` or a pinned save, and a typed world read.
Use the existing virtual full-cycle fixture for the legacy qualification.
The `file`, `devkit`, and `none` routes retain their existing meanings.

Start with SteamVR closed. Room calibration must already be set up. The
executor waits for owned SteamVR producers, the mapped driver, an idle
scene, a connected HMD and calibrated Chaperone before one registered SKSE
launch. Skyrim must load the pinned OpenVR API, and SteamVR must report
the exact owned Skyrim process as the scene. This route leaves installed
driver and routing files in place during preparation, saves the SteamVR
settings preimage for recovery, and blocks synthetic tracked-set commands.
An in-game calibration prompt may still require a separate assisted session.

The report distinguishes driver and game OpenVR admission from physical
control evidence. The driver mapping and connected HMD are separate reads.
Physical controller qualification additionally requires device correlation
and an actual input effect in the same owned world. At shutdown, a foreign
scene prevents quitting SteamVR. The executor retains any definite
pre-close refusal and can recheck it under normal recovery.

Background observations use the [pinned OpenVR 1.26.7 definitions](https://github.com/ValveSoftware/openvr/tree/v1.26.7/headers).

## Owner-operated pickup evidence

The [hardware pickup example](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-hardware-owner-pickup.scenario.json)
places one disposable Firewood reference and lets the operator pick it up.
The hardware route must use one SteamVR driver that supplies the headset and
both controllers. Add `vr_hardware_pickup` to the runner configuration with
`devbenchSha256` and `observerSha256` for the mapped DevBench and Skyrim World
Observer DLLs. Use the optional driver-parent capability in the
[DevBench 1.39.0 overlay](devbench-139.md).

Use an existing supported logical Vive Activate or Teleport Or Activate
mapping and disable immediate grab in the test profile. Prepare the fixture
with normal scenario actions. Once the executor confirms the exact selected
reference and signals that it is armed, perform one ordinary press, hold it
until the release cue, then let go. The action window is bounded. Follow the
worker's output during the run.

The result requires stable headset and controller parent membership from
DevBench, the matching loaded driver in the owned server, its exact Skyrim
scene, neutral/press/release samples, and complete engine input records for
the loaded mapping. The executor independently checks the same reference
was retired and the player's inventory gained one item. Leaving the 3D
streaming range alone cannot satisfy the effect. The report keeps this
result separate from exit and recovery. A controller model name and rendered
headset pixels require separate evidence.

### Reuse an in-game calibration for the virtual player

For a disposable virtual VR session whose source profile lacks both calibration
keys, you can explicitly supply a copy of a previously calibrated virtual
profile's SkyrimPrefs.ini. Keep this input outside the installation and runtime.
Compute its SHA-256 with PowerShell `Get-FileHash` and use lowercase hex.

```json
{
  "vr_virtual_calibration": {
    "source": "C:/Autotest/fixtures/virtual/SkyrimPrefs.ini",
    "sha256": "<64 lowercase hexadecimal characters>"
  }
}
```

The executor reads only the completed flag and character height offset from
the donor's VR section. It checks the digest again before writing the disposable
copy. Existing calibration keys, ambiguous settings, hardware and reusable
profiles are refused. Leave this option out when testing the first-run dialog.
The recorded preparation is distinct from observing successful gameplay and
does not calibrate SteamVR, the room or a physical headset.
