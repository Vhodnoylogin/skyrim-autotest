> Historical reference. For current commands see the [native guide](../native-actions.md).

# Configuration contract (schemaVersion 1)

## Check the host before a managed run

Use one dedicated MO2 profile per project on an existing test instance. If the separate Dashboard is installed, a managed run joins its shared FIFO. Otherwise the runner launches directly after the usual host checks. At the head it waits for an open game, loader or MO2 to exit. Close your own sessions normally. No other agent's manager is closed. The explicit idle restart and reuse modes still require an exact configured manager.

For virtual VR, check `vrFileDriver.ready` in `config-check` or `autotest_check` before launch. The VR core for MO2 supplies a compiled x64 adapter plus both settings files. Expect `source=bundled` and `stockArchiveRequired=false`. An incomplete installation blocks automatic queue admission. Reinstall the complete VR core if a digest check fails.

The standalone source kit has a separate build workflow. Use `build-driver` with the same configuration and runtime, then prepare the pinned upstream archive for offline qualification. See [VR startup](vr-startup.md).

The SE/AE and VR downloads include their own world reader. Select a [world snapshot](platform.md#world-state-through-autotest) in the scenario or use an interactive session. Autotest prepares the required files, verifies DevBench and checks the native input schema. Reconnect after replacing a core. A base-record query alone does not need a live actor.

Source builds and older hand-authored fixtures can retain explicit native inputs. Do not combine an older pinned module with a different edition's reader. If the input hashes disagree, check the selected profile and core version before running.

The stock DevBench 1.44.0 binary does not export `se_look_input`. Its UI mouse pointer cannot release a gameplay crosshair. Request `se_look` only with a verified relative-input build and matching observers, including when the main-menu exit is the only consumer.

## Product-owned polling declarations

Only the operator's frozen configuration can authorize repeated global Papyrus
reads of an actor. No product read is available by default. Review the native
implementation and include this field alongside the usual configuration keys.

```json
{
  "subject_reads": {
    "document": {
      "schemaVersion": 1,
      "editions": [
        "se",
        "vr"
      ],
      "script": "ExampleNative",
      "reads": {
        "Score": "int"
      }
    },
    "sha256": "da048dd9b1cc3233cac25b05d1f4220b9e9d94dc9ae86e0f983775c2782a1dd8",
    "actors": [
      "0x00000014"
    ]
  }
}
```

The owning mod supplies the document. Pin its canonical UTF-8 JSON with
`skyrim_autotest.restart_budget.digest`. The digest detects changes. It cannot
establish that a script has no side effects. Authorize only reviewed getters
and specific actor form IDs for this run. One document declares 1–32 distinct
global functions of one Actor returning bool, int, float, string or their
one-dimensional arrays. The actor list contains 1–64 unique nonzero forms.

Use literal `args: [{"form":"0x14"}]` with action `call`, the exact script and
function, no self, and optional timeoutMs from 1 to 12000. Enable guardWorld
for evidence that must stay in one world. No polling permission comes from a
scenario or a response. Both the live reader and archive reader require a
successful call, declared return type and matching value. An empty typed array
is a reading and may still fail an assertion. Existing scenarios which polled
a hardcoded mod getter require the reviewed declaration at migration. Historical
archives retain their original executor and configuration.


The [private VRIK test adapter](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/source-tree.md#private-test-adapters) is required for `native14_live`. This option pins the actual modules/expected absence and freshness
policy for executor-local read-only native14 steps. It is VR-only and requires
separate live qualification. See `native14-live.md` in that adapter.

Optional `vr_save_mapping` enables a game-process read of the MO2 local-save
alias without an initial ESS. Enable `allow_owned_save_load: true` and select
either the existing two-DLL verification or the explicit DevBench files route.
See [save mapping and compatibility](vr-save-mapping.md) for the exact pins.

### DevBench inputs

Install [DevBench for Skyrim](https://www.nexusmods.com/skyrimspecialedition/mods/181326?tab=files&file_id=867999)
**1.44.0 or later** in the active test profile. The guide exposes the required
version in `agentSetup.devbench.minimumVersion`. The scenario check reports
`devbenchRequirement` before launch. Both describe requirements only.
After startup, Autotest binds the listener's `inspect kind=state` result to
the owned game PID, port, edition and executable before any scenario step.

For an initial fixture, a reload or a restart, follow the native event stream
from the recorded cursor. One `preLoadGame` must precede one `postLoadGame`
with boolean `data.loaded=true`. An absent result, a false result, another
transition or a gap invalidates the load even if a player is still visible.
Then confirm the expected scene and menus. Check old journals with the
matching older executor if they predate the explicit load result.

The [1.44.0 changes](https://github.com/alandtse/devbench/releases/tag/v1.44.0)
also let `coc`, `cow` and `coe` use a paused Console. Let DevBench manage that
menu and verify the destination separately. Mouse motion for Scaleform and
optional plugin overlays does not establish relative camera control.

The running listener advertises its contracts in `/api/tools`. With `gfx.batch`
Autotest reads a group of fields from one movie on one UI task. Menu state,
the selected item, labels and button state are still checked before a write.
Changing a selection and confirming it remain separate, single-attempt calls.
An incomplete frame stops the action. Older registries retain their original
individual reads. The listener is checked again after a game restart.

When `inspect` advertises `refs` with a single `formId`, one native read
provides position and rotation. The executor checks the exact form, count
and finite vectors, then converts the Z rotation from radians to degrees.
It selects the older Papyrus getters only before a read on a registry
without this capability. A partial response never triggers a second route.

The Skyrim SKSE scripts listed in `pex.ARRAY_CLASSES` declare object-array
arguments or results. With `files.read`, `data` and `base64` available,
`papyrus describe` for these classes reads the active `Scripts/<Class>.pex`
through the same game listener. The executor checks the response root, path,
size, Skyrim 3.2 format, class identity and declaration boundaries. It exposes
the default-state signatures and records `metadataSource: devbench-files` and
`pexSha256`. The script's spelling, parameter names and declaration order can
differ from runtime display names. Match by function, scope and parameter types.
The read proves the file declaration. Native dispatch and typed callback
checks still apply, followed by a separate observation of the effect.

Missing files support blocks these requests. A failed read or
decode never falls back to the affected VM walk. Keep the complete loose
SKSE scripts installed. See [the SE crash analysis](devbench-compatibility.md)
for the trigger, diagnostics and limits of the workaround.

For a host advertising both save plugin options, Autotest requests
`game.list(filter=<stem>,limit=2,checkPlugins=true)` before each pinned
or attempt-owned load. It expects the default folder, one exact match and
a clean list. It then sends `game.load(name=<stem>,requirePlugins=true)`
without a directory override. A missing plugin, unreadable header, ambiguous
name or contradictory acknowledgement stops the operation. Check the logged
`pluginCheck` and restore the needed plugins in the test profile before a
new run. Never retry a refused load with relaxed flags. The clean result
only concerns the plugin roster. The executor still checks the save pair,
native lifecycle events and destination world. Legacy providers that advertise
neither option retain the earlier load protocol. If just one option is present
or either field rejects `true`, the executor refuses the load.

### Inventory

SE `inventory_movie` pins the expected Inventory SWF with a single lowercase
`sha256`. For full SE qualification use an Inventory provider that accepts
`assetIdentity:true`. The executor checks the current resource resolved by the
game and the logical URL of the active Inventory movie during native input.
See the [native Inventory contract](devbench-136-inventory-menu.md).

### Native MO2 Bridge environment (development)

Reconnect after switching Bridge implementations. With the native DLL,
`connect` selects `bridge_environment: "mo2-environment/1"`. The launcher
requires the matching live capability and a confirmed prepared environment
before starting SteamVR or SKSE. A ready installation needs no root manager.
Leave deployment, link ownership and generated-output routing to Bridge.
Do not combine RootDNA with Root Builder. The executor never installs a
manager, adopts a file or builds a new RootDNA definition.

The lease belongs to one MO2 process, server boot and temporary profile.
After the game and loader exit, Autotest requests restoration before closing
MO2 or switching profiles. If confirmation is missing, keep the original
instance open for recovery. An unverified response cannot authorize another
deployment. Reconnecting does not replace recovery of an outstanding run.

Autotest chooses the donor, names the isolated copy and sends the requirements
for each run. Offline discovery locates the installed client and its optional
extensions. Only the live Bridge can confirm the active mods, plugin order,
DevBench provider, VFS winners and deployment. The client checks that the
receipt belongs to this instance, server boot, profile and lease. A missing
capability blocks the affected operation. A native installation never falls
back to local profile edits. A version string alone cannot qualify a build.

For each native launch and restart, the prepared game version must agree
with the Launch Queue target. The Bridge executable digest and size must
remain stable. After two DevBench health observations, Autotest checks
the file version at the owned process path and rechecks the PID and
creation time. See `prelaunchGameVersion` and `gameVersionProof` in the run.
These checks bind the requested build without imposing a fixed release list.
Each operation can still require its own runtime or provider capability.

Keep Autotest runtime data outside the installation, checkout, game and MO2
trees. Each run owns its results under `<runtime>/runs/<runId>/`. With
the new portable Bridge layout, Bridge reads its own service configuration
and registered resources in `<mo2>/runtime/MO2ApIBridge/`. The installed
`plugins/mo2aibridge/runtime-layout.json` marker selects this location.

Use one approved DevBench settings file. For a shared Overwrite configuration,
register a separate prepared JSON in `environment-resources.json` as a
`stagedPlugin` with the exact destination
`SKSE/Plugins/devbench/config.json`. Pin the prepared file and, if occupied,
the original Overwrite file using `beforeSha256`. Require
`environmentDevBenchConfig=registered-json/1` even when the two hashes
match. DevBench 1.44.0 can write missing defaults and change line endings
when the game starts. A prelaunch VFS check alone cannot ensure restoration.
Never send local registration paths in the HTTP request.
Native `connect` leaves the existing settings alone. The prepared file must
preserve their contents with `alwaysActive` set to true. The registry entry
selects the input by resource ID, destination and SHA-256. An explicit
`staged_plugins` entry can use these three fields without a local source path.
An alternative is a positive VFS pin for ready settings in a protected mod.
File Watchdog prevents staging in Overwrite. Install the required resources
in a separate mod and pin them in that case.

Agent mode and world snapshots use the edition's bundled
`SkyrimWorldObserver.dll`. Register its exact bytes for
`SKSE/Plugins/SkyrimWorldObserver.dll` or pin that existing VFS provider.
The host pin for the built-in reader comes from Bridge when omitted. Autotest
checks the loaded DLLs, provider schema, session identity and world generation
before taking a sample. An explicit host pin must agree with the live provider.

For owned saves require `environmentOwnedSaves=client-save-pairs/2`.
The game must read the random mapping probe and Bridge must confirm its
absence from physical aliases. After each exit Autotest reconciles the complete
ESS and SKSE pairs with the game events and requests a checkpoint. On final
return it copies the verified pairs to the run's `saves/` directory, checks
sizes and SHA-256 again, and sends a receipt for that exact checkpoint before
Bridge may remove the temporary profile. An unresolved pair requires recovery.
No game results belong in the Bridge installation or shared Overwrite.

An incomplete ESS or SKSE observation resets the stability timer. The
executor waits within the existing deadline and reads again without sending
a second save request. A missing event still fails the test. During explicit
recovery of a failed run, an interrupted pair can be preserved in
`recovered-saves/` if its exact name, acknowledgement, launch identity and
the complete Bridge inventory match. This evidence cannot qualify a load.
Keep the lease open when the game or the file set cannot be identified.
Check the saved operation ID and terminal refusal details before recovery.
Missing confirmation is never permission to repeat a mutation.

For a managed SE restart the original live world supplies the localized
load-confirmation settings. After restart the Papyrus VM may be paused
at Main Menu. The executor matches the full text, button order and cancel
index twice against the native menu in the new process. Only the ordered
load events and the observed destination world can confirm completion.

Native acceptance checklist

1. Reconnect each test edition and verify the selected instance, original
   profile and server boot. Require a scoped lease for the temporary copy.
2. Verify VFS pins before launch. A mismatched pin must prevent launch.
   Source fixtures must be in the donor profile. Calibration and temporary
   plugins require matching registered Bridge resources.
3. Test native screenshots and virtual VR hand startup only with the matching
   capabilities. For owned saves use devbench-files, verify visibility in
   game and reconcile the complete set of pairs after each exit.
4. Wait for deployment return, checkpoint before restart, then verify the
   archive, original profile and guarded exit. Preserve an unresolved lease
   for recovery. Confirm the original saves and installation after cleanup.

### Existing Python Bridge installations

Optional `root_builder` and `root_builder_data` select the explicitly pinned VR
Root Builder copy-mode lifecycle. The loader may be absent in the physical game
root before MO2 autobuild, but its exact enabled source bundle must be present.
When connecting a VR profile, the enabled Root Builder source takes priority
over any temporary loader in the game directory. Multiple enabled sources
are rejected. Reconnect profiles prepared with an older runner if their
configuration omitted this policy during another test.
Borrowed/reusable MO2 and SE are not admitted in this mode. See
[Root Builder planning and restoration](root-builder.md). Without this policy,
the legacy physical game-root loader requirement remains in force.

`game_edition` is `vr` (legacy default) or `se`. Generate separate templates with
`init --edition vr|se`; use separate external runtimes and MO2 installations. SE
requires `SkyrimSE.exe`, `skse64_loader.exe`, a registered SKSE entry with that
exact loader/game working directory and no hidden arguments. No `openvr_paths`,
SteamVR, VRIK or HIGGS are required for data-only SE tests. Runtime discovery uses
the `devbench/se` mirror instead of `devbench/vr`; explicit runtime paths win.
The tested SE route uses a cold portable MO2 instance and a disposable
profile. If Root Builder is present, the explicit `root_builder_passive`
policy (`se-passive-5.1.1`) requires exact plugin, executable and settings
checks. This route does not deploy root mods. Keep VR controls out of SE.
The SE New Game UI requires the corresponding DevBench menu provider.
Opt in with `se_new_game_ui:true` in the
platform configuration. An explicit scenario `startMode:"new-game"` can omit
`cell` and use the actual starting world. Earlier cell-only scenarios can keep
their declaration with the same platform opt-in. A pinned save requires the
save-start path. The New Game opt-in needs qualification of actual UI/native lifecycle, gameplay,
subject API admission and normal teardown; see [session lifecycle](se-session-lifecycle.md).
The legacy default cell route is unchanged and does not prove New Game initialization.

For the exact live-tested SE setup, including the required separately staged
DevBench `alwaysActive:true` configuration, read [qualified SE setup](se-qualified.md).
`init --edition se` creates a path template and does not create that provider
configuration or install its dependencies.

SE preparation sets `General/bAlwaysActive=1` in `Skyrim.ini` and
`SkyrimCustom.ini` of the owned copied profile, retaining before/after hashes.
The source profile remains unchanged and the copied files follow normal archive
and removal. These INI values alone did not make the first0.3.7 SE candidate
complete its task probes. The successful configuration also staged DevBench's
`alwaysActive:true` setting and verified its effective native readback; do not
infer successful background execution from an INI write alone. Before the first
SKSE task probe, the executor waits on the independent
native event stream for contiguous `dataLoaded` and an open `Main Menu`, checking
the owned process identity. Event gaps, resets, unexpected world transitions and
late responses refuse admission. This startup admission is not world readiness;
the task, menu, world and scenario checks still run afterward.

The optional tool-owned `boundary_collection` plan records supplementary semantic
reads at exact, reviewed settled main-scenario boundaries. It defaults to absent
and needs its own live qualification. See [boundary collection](boundary-collection.md)
for the strict pin/anchor schema, deadlines, raw evidence and availability limits.

The executor records an identity-bound `heartbeat.json` separately from the
main run state, including only health and locked process/input recovery data.
The guardian validates that pulse against the exact run and runner identity;
stale, mismatched or malformed pulses cannot extend its deadline. Recovery
preserves late owned-process discoveries and newer input state without replacing
newer durable main-thread data. `result.json` includes `heartbeatHealth`; a
failed or non-stopping monitor makes the technical result fail even when game
checks and file restoration succeeded. Heartbeat health is not gameplay readiness.

Cleanup releases its own synthetic input, then checks current game/loader
identities before quitting any owned process. An unidentified, reused or unowned
game PID prevents shutdown, including shutdown of the owned shared SteamVR
runtime. Checks repeat between role groups and before individual close/terminate
requests. This is sampled observation, not an atomic exclusion of later manual
launches. It never adopts a Steam-created game merely because path/time matches.
The exact refusal remains in state/logs; ordinary recovery must wait for the
foreign session to end rather than closing it or altering live files under it.

Optional `"vr_shutdown": "console-qqq-grace-v1"` uses the shared owned-game
quit and recovery path with a ten-second observation grace. Enable it only for
VR. It preserves the existing guarded fallback after the grace and the
default VR route when the setting is absent. See [per-run review](run-review.md)
for the observations used to qualify this route.

Optional `"vr_shutdown": "main-menu-v1"` uses DevBench's built-in GFx
interface to observe the return to the stock VR Main Menu, select and confirm
the identified `$QUIT` entry, then wait for the owned process to exit. The
executor does not submit a console quit under this policy. A passing run
requires the menu intent and a retained-handle exit code of zero inside the
original grace period. If it cannot confirm that path, the existing guarded
cleanup can still restore the environment and the run reports a failure.

Optional `"vr_grip_fixture_transition": "qasmoke-marker-moveto-v1"` prepares
the QASmoke grip fixture with one native marker transfer. Use it with the VR
file driver and a `vr-mobility-probe` that declares `physicalGrab: true`,
`startMode: "new-game"` and an explicit gameplay cell. A pinned save fixture
is incompatible with this option. When the scenario already starts in
QASmoke, the executor verifies the current cell. Otherwise it verifies the
marker, records the transfer intent before dispatch and waits for a fresh
destination event and usable QASmoke scene. A failed transfer ends the probe.
The packaged continuation parks all three tracked devices at the measured
neutral pose after the grip test. It checks the exact world and all three
native pick results before retiring the disposable reference. The following
steps require a fresh playable and target-free observation after release.

Platform preparation code can use `copied_profile.project_additive` to
calculate a prospective MO2 profile from exact SHA-256-pinned
`modlist.txt`, `plugins.txt` and `loadorder.txt` bytes. It enables exact
disabled managed rows and appends new plugins in supplied order. It returns
canonical UTF-8/LF bytes and performs no filesystem or MO2 operations. The
planner still owns verification of the installed source files, VFS winners,
Root Builder effects and the disposable profile's lifecycle.

Optional `allow_steam_client_restart: true` requires an explicit `steam_exe` path.
With permission enabled, Autotest reads TEMP and TMP from the Windows user profile
independently of the runner. Both the shutdown request and the reopened client
receive these directories. The runner keeps its own temporary paths.

To use a dedicated directory for the client, set `steam_client_temp` to an
existing absolute directory outside the game, MO2 and the test runtime. Use a
permanent directory, for example `D:/TestStand/Steam/Temp`. Steam WebHelper may
keep writing to it after the ticket closes. Autotest checks the selected paths
at preflight and immediately before each command. The restart evidence records
only the two chosen directory paths under `clientTemp`. Missing or changed paths
block the command. Fix the directory before recovery.

The restart permission is independent of this optional directory. It authorizes one graceful `steam.exe -shutdown` only if the exact preflight
client is still alive, holds our staged null-driver module, its executable and
driver/backup hashes match, and current process ancestry plus Steam running-app
registry hints show no game/VR or non-helper descendant. The client is never
added to owned processes or force-terminated. Unknown identities, unavailable
inspection or a shutdown timeout block restoration. Durable shutdown/reopen
intents are not replayed after an interruption. After verified file restoration,
the executor reopens the matching client with `-silent` and records its new
identity; this proves presence, not application readiness or ownership. The
process/registry inventory is sampled, not an atomic exclusion of later manual
launches. The option defaults to off. Tests with the virtual driver on SteamVR
confirmed a graceful shutdown, original driver hash and client reopening
when Steam retained the module. Missing Steam registry observations block
this operation. Obtain explicit permission before enabling it.

A Steam process-list row may disappear before its executable identity is read
during graceful exit. The executor resamples the complete client inventory up to
three times,50ms apart. Only a fresh inventory establishes absence. A persistent
unidentified row, different executable or multiple clients still blocks cleanup;
this never replays shutdown or authorizes killing a process.
After a shutdown/reopen request is durably issued, unavailable identities remain
explicitly unknown and may be reobserved within that same45/25second wait window.
They never establish absence or extend the window; foreign identities still stop.

The opt-in path observes the exact client's modules for up to eight seconds,
allowing its delayed post-VR watchdog startup before deciding a restart is
unnecessary. A later Win32 sharing violation on this exact staged driver permits
one file-restoration retry only after the same guarded graceful shutdown is
observed. The original sharing error remains logged; unrelated file failures,
unobserved modules and repeated retries remain blockers.

Configuration is a JSON object supplied using `--config`. Relative paths resolve
against the config file's directory, never the working directory. Unknown fields
are rejected. No path value includes credentials; only `bridge_token` names a
file whose content is read immediately before an authenticated request.

| Field | Meaning |
|---|---|
| runtime | External writable backups/dependencies/queue/results root; outside Git and live MO2/game directories |
| mo2 | Installation folder |
| mo2_exe / mo2_ini | Optional explicit overrides; otherwise ModOrganizer.exe / ModOrganizer.ini in mo2 |
| game | Skyrim VR installation root |
| mods / profiles / overwrite | Explicit MO2 instance directories |
| bridge_token | MO2 API Bridge token file path |
| bridge_port | Local API port, default 8930, integer 1..65535 |
| openvr_paths | Actual openvrpaths.vrpath file, used to discover runtime/config/logs |
| skse_logs | External SKSE log directory |
| fixture_dir | Optional external authorized save-pair directory; if absent/null use selected source profile's saves |
| required_mods | Nonempty exact MO2 directory names. Both templates default to DevBench. Add the actual VRIK and HIGGS provider folders for the VR hand probe or a full physical qualification. |
| extra_files | Explicit paths to regular files that may change; existence/content snapshotted before launch |
| collected_files | Optional explicit subset of extra_files to capture before restoration; each file is required, at most64MiB, and hash-pinned in evidence; defaults to empty |
| staged_plugins | External source files staged into MO2 overwrite before launch, with source/destination/sha256 |
| plugin_order_pins | Optional MO2 active plugin order, explicit inactive plugins and last active plugin |
| vfs_pins | Optional file expectations for the owned MO2 profile, with `path` relative to `Data` and either exact `real`/`sha256` for a loose winner or `absent: true` for an unmapped path |
| root_builder / root_builder_data | Optional audited copy-5.1.1 policy and exact existing game/version cache directory; see root-builder.md |
| devbench_runtime_files | Optional discovery file override list; default LOCALAPPDATA/devbench/vr/runtime.json and overwrite/SKSE/Plugins/devbench/runtime.json |
| controller_start_positions_metres | Optional platform-owned left/right tracking translations, three finite metre values each within [-2,2]; open-hand pose applied once after common gameplay readiness and before subject actions |
| reuse_test_profile | Optional boolean, default false; candidate lifecycle requiring an already-open idle MO2 with session-bound native Bridge selection; reuse an owned archived profile across compatible runs/series |
| allow_background_physical_vr | Boolean for virtual VR on the owned file driver. `connect` defaults to true for virtual controllers and preserves an explicit false. With manual configurations, set it to true to run movement, buttons, hand motion and the packaged cycle while another app is active. |

Autotest observes focus without calling Windows window activation APIs. With
background input enabled, desktop focus is a diagnostic. The executor still
requires the exact owned process, live driver, appropriate neutral controls
and independent evidence of the requested effect. It verifies the final
release. When the selected route requires focus, the executor can wait or
refuse the action. It never replays an interrupted movement.

Native character creation uses Papyrus/UI and the game menu. It verifies
confirmation, name readback, actual closure and gameplay readiness. The
virtual-driver policy grants no desktop input. A physical headset, player
handoff and the player's return hotkey have separate requirements.

The optional controller start pose is explicit fixture preparation in the frozen
platform configuration, not a subject-order action or a larger reach allowance.
It requires the owned file driver; defaults remain unchanged. The executor logs
its publication without claiming consumed/gameplay state. A later bounded reach
starts at this recorded initial pose and keeps its original maximum displacement.
Qualify the configuration and actual measured hand behavior; never change it mid-run.

A staged plugin is `{ "source": "C:/Build/WorldObserver.dll", "destination":
"SKSE/Plugins/WorldObserver.dll", "sha256": "<64 lower-case hex digits>" }`.
Destination must be relative and remain under overwrite; existing files are
backed up/restored, new files removed. Source hashes are verified before setup
and again at staging. Include the mod's configuration/output files in extra_files
when they are not already captured under enabled mod directories.

A staged DLL directly under `SKSE/Plugins` needs a predispatch VFS receipt
from MO2 Bridge. Add `vfs_pins` entries for other loose files the test depends
on, such as an ESP or NIF. Set `real` to the expected file in the selected
instance or game, including overwrite if the executor stages the file. When a
pin names a staged destination, its physical path and hash must agree with
the staged file. An installed file can be pinned without staging it. The
combined plan allows up to 256 unique paths. Bridge versions that omit
`capabilities.vfsBatchPathLimit` are limited to 128 paths by the executor.
An advertised limit can be lower, so larger plans require matching Bridge
capacity in the exact test instance. `config-check` reports
`vfsPlan.minimumBridgePathLimit` for plans above the legacy threshold.

When Bridge returns a coherent batch byte-limit response, Autotest splits
the read into smaller batches within the same launch deadline. It checks the
same profile, mod and plugin order and mutation generation throughout. Each
batch must verify all its paths twice against the frozen pins, with stable
winners. The run retains the original limit response and both successful
passes. A single file that exceeds the Bridge limit refuses launch. This
records sampled consistency. External changes between reads can go unseen.

Use `{"path":"SKSE/Plugins/Example/optional.xml","absent":true}` to require a
path to be unmapped in the sampled MO2 profile. A staged destination or needed
standard SKSE provider DLL cannot also be declared absent. A usable absence
sample needs both native mapping observations, a complete batch and an exact
`not-found` row with no origins or backing identity. An unreadable mapped file,
timeout or uncertain mapping stops preparation. A verified loose winner or an
identified archive member blocks dispatch and keeps the competing mod and the
available backing identity. These observations are scoped to MO2's own reported
mappings. They do not inventory every BSA or prove continuously absent files.

Use a Bridge that advertises `vfsBatchVerification` and supports the
[shutdown checks](#closing-an-owned-mo2) for owned sessions.
The executor checks the exact test profile in one batch before
each cold launch or game restart and retains the response with the reserved
operation. The Bridge must advertise a consistent effective limit across its
initial and predispatch readings. The executor refuses an oversized plan
before the batch request. It does not split one guarded plan into separate
snapshots. Path capacity, the original deadline, file hashing budgets and
journal size are independent bounds.
The batch verifies loose-file winners and bytes at the sampled boundary.
BSA members, active ESP records, loaded modules and rendered geometry
require their own evidence.

Use `plugin_order_pins` when a test needs an ESP to be active in the same
owned MO2 profile whose VFS winners were verified. For example:

```json
{
  "plugin_order_pins": {
    "active": ["Subject.esp", "Fixture.esp"],
    "inactive": ["Competing.esp"],
    "lastActive": "Fixture.esp"
  }
}
```

`active` is an ordered subsequence of MO2's active load order, and each
named plugin must have a loose-file VFS pin or a matching root-level
`staged_plugins` entry. `inactive` is optional and names present plugins
that must be disabled. Optional `lastActive` must be the last name in
`active` and the last active plugin in MO2. The executor reads `/plugins`
and checks the roster digest against the same profile's VFS receipt. Missing,
disabled or out-of-order required plugins stop the SKSE request. This check
does not toggle plugins or write order files. It observes the sampled MO2
roster and backing files, while actual record use still requires a game
observation.

`extra_files` protects restoration; it does not publish file contents. Select
non-private runtime outputs explicitly through `collected_files` when the report
needs their full bytes. Missing, linked, changing or oversized selected files make
collection incomplete. Collection faults do not skip safe restoration: result/state
retain `collectionComplete:false` and `collectionErrors` separately from `restored`
and `restoreErrors`. Such a run is failed technical collection, never successful
subject evidence. SteamVR/Bridge logs and pre-restart artifact copies are also
declared in the flat hash manifest consumed by Polygon. Old packets remain unchanged.

For unattended crash collection, stage a pinned copy of the actual winning
`SKSE/Plugins/CrashLogger.ini` with `[Debug] Auto Open Crash Log = false`.
Crash Logger otherwise opens its default viewer after a crash; that child can
keep MO2's virtualized launch chain alive. Preserve every other setting and keep
the generated copy outside Git. The ordinary `staged_plugins` mechanism also
accepts this INI destination: it backs up the existing overwrite file, stages the
verified copy before launch, and restores its original content afterward. Logs
remain enabled and collected; do not solve this by terminating an unrelated
editor or disabling the logger. Record crash-spawned viewer identity/ancestry
when reviewing a blocked historical session.

`config-check` validates schema and path policy without launching programs.
For malformed staging entries, `config-check`, `setup` and `doctor` report
the zero-based row and field in `configurationError.field`. A row with missing
or unexpected keys reports their names. Use `source`, `destination`, and `sha256`
in each staging entry. Store auxiliary metadata in the order's evidence.
With `--scenario`, it also checks the initial gameplay source, executable step
sections, known edition restrictions, and required owned-save authorization.
Scenario planning compares DLL SHA-256 pins for active providers and staged
SKSE plugins. Two declarations for the same DLL basename can share one hash.
Conflicting pins are refused before profile preparation, including when the
configuration leaves the DLL to be provided by an installed mod.
`preflight` checks actual configured binaries,
profile, busy processes, SteamVR input profile, Root Builder stock DLL and
selected mod configurations. Each run stores its resolved config for recovery.
Do not move runtime or installed code before recovery finishes.

## Closing an owned MO2

For a cold start or an explicitly authorized idle restart, install a Bridge
whose `GET /session` advertises both `capabilities.guardedMO2Close=true`
and `capabilities.downloadActivity="mo2-download-state/1"`. Check the
capabilities on the intended installation. Some earlier 2.6.5 builds share
the version number but lack these capabilities. Research is optional.

The executor waits up to ten minutes for active transfers, pending requests
and finalization, then checks the exact process, instance, profile and boot
before requesting a graceful close. A new download returns the executor
to the same wait budget. After sending a request this requires a positive
receipt that Bridge skipped the close for that exact operation. A lost reply
never permits resubmission. The process has up to 30 seconds to exit. Paused,
failed, unknown or expired observations block automatic close.

Research and the final close check request `GET /session?include=ping`. Bridge
2.6.5 ignores the option, so the client reads `/ping` separately. When
`capabilities.sessionPing` is true, the embedded ping must include an explicit
`busy: null` and a positive health check. Either way the two observations do
not reserve MO2. The executor rechecks ownership and the download sequence
before sending a close.

If Bridge advertises `mo2-close-deferral/1`, resuming also requires its
`mo2Close` evidence for this operation, process, original sequence and phase,
with `closeAttempted=false`. The next verified idle observation must reach
at least the sequence Bridge observed when it deferred the close. Without
this capability, Bridge 2.6.5 still uses the exact refusal or the matching
operation stage. The optional Research extension has no role in closing MO2.

The tested Bridge build reports `downloadActivity.preexistingPaused` separately
in `GET /session`. This covers only empty, uniquely identified partial files
that predate the current MO2 process and were already paused on its first scan.
If a transfer resumes and pauses again, it counts as a current pause. Autotest
always honors `closeBlocked` and never removes or resumes a user's downloads.

A borrowed manager stays open. An unconfirmed exit
leaves recovery pending. Preserve the work directory and the reservation.
Inspect the indicated manager and resolve outstanding transfers before
recovering the same session. Do not dismiss a download interruption prompt.

For an existing shared installation, upgrade Bridge first, then every
Autotest client, then the optional [Launch Queue](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/launch-queue-install.md).
This executor works with Queue 0.5.1 through 0.5.5 and 0.6.0, or
without a Dashboard. Queue 0.5.5 adds download reporting to its own commands.
Queue 0.6.0 adds target identity and compatible handoffs. Clients pinned only
through 0.5.5 reject 0.6.0. Verify client support
before changing a shared Dashboard. An idle download state never grants
permission to launch or take over another manager.

## Candidate reusable profile lifecycle

`reuse_test_profile: true` keeps the exact preflight MO2 process open. It requires
Bridge `/session` and native `/profiles/select`; process path/birth, boot, instance,
profiles directory and selected profile are verified. No `selected_profile` disk
write occurs while MO2 is alive. An explicit restart flag does not override this
mode. The current source path is covered by non-game tests, not live qualification.
Keep existing qualified platform configurations unchanged until Polygon qualifies
this candidate outside any active attempt.

The inactive working profile is keyed by source path and hashes of its top-level
files. Saves are reset independently from the pinned fixture. Settings and lists
are reset from the source before each attempt, with local saves/settings and
no-autosave preparation retained. The original profile's saves are never copied
into the working save directory. Changes in source composition/settings select a
new compatibility key; old archived copies remain available as evidence.

At run completion the executor switches back through Bridge, verifies idle MO2,
restores per-run file snapshots, copies working-profile evidence into the run and
moves the same working profile outside MO2 into `runtime/reusable-profiles`.
The next compatible attempt moves that directory back, checks archive integrity
and resets saves/settings without constructing another profile. An interrupted
lease blocks reuse until the owning run is recovered. This applies across series;
profile lifecycle itself grants or revokes no launch authority.

If the borrowed MO2 exits or its Bridge boot changes, or the owner selects an
unrelated profile, automatic recovery stops with retained backups instead of
writing settings under an unknown instance. Recovery of that boundary is not yet
automated. Activation-hand startup selftest fixtures are unsupported in this
candidate. It is not a replacement for all existing recovery qualification.

Restoration waits up to30seconds for the verified borrowed MO2/Root Builder busy
status to clear after owned game exit. Each wait iteration rechecks process and
Bridge identity; a new game/VR process or identity failure stops recovery. Busy
responses remain logged as `bridge-restoration-idle-wait`; profile selection is
issued only once after an idle read. Setup continues to refuse a busy MO2 without
waiting. The first live reuse candidate exposed an immediate-busy cleanup failure;
its independent guardian subsequently restored the original profile/files. That
historical normal failure remains a failed qualification, not a retroactive pass.

`allow_owned_save_load` (boolean, default off) enables attempt-owned save/load
actions. It grants no access to owner saves or permission to restart. With
native Bridge, verify the mapping in the game and the pair through Bridge.
The client copies verified ESS/SKSE pairs to the external run's `saves`
directory before requesting restoration. The legacy path uses a private
profile and its own mapping checks.

An optional `owned_fixture_confirmation` specifies the full `bodyText`, an
ordered `buttons` array of two different labels and the zero-based `index` to
answer. It requires an explicit game edition and owned loading. In SE it
applies during fixture or owned-save loading. In virtual VR it applies only
after the ordered load events for a pair created by this run, while waiting
for gameplay to resume. It never applies to headset sessions, new games or
imported VR fixtures. Supply the exact localized strings including whitespace.
The client rechecks both the pair and the dialog before one native answer,
verifies closure in VR and still requires a stable world in the expected cell.
An unknown choice remains blocked. A lost reply cannot trigger a second answer.

Additional opt-in candidates are `native_runtime_fixtures:true` and
`subject_state_bindings`. Read docs/runtime-fixtures.md and
docs/subject-state-provider.md before configuring/qualifying them. A read-only
binding maps a stable subject name to `inspectKind`; owned settings variants also
require exact overwrite-relative JSON/INI destinations, an allowed private
profile INI name and an external immutable slot-baseline path/SHA256. Configuration
automatically snapshots the declared overwrite targets and temporary files.
Never point the baseline at mutable mods/profiles/overwrite or edit installed
subject files during a run. Bytes written and native settings observed are
separate evidence. Collection pins every owned variant before restoration.
These capabilities do not install their providers, release orders or grant
launch authority. They remain pending live qualification in the paused setup.

## Finish an owned interactive session

For a run configured with `interactive_session`, the authorized operator can
ask the active executor to finish after it has logged `interactive-ready`.
Use the run's exact directory.

```powershell
python run.py finish-interactive --run-directory 'D:\path\to\runtime\runs\20261124-120000-abcdef'
```

The command queues one request on that runner's admitted channel. Repeated
requests during the hold have the same command ID. Queue acceptance, the
executor's `interactive-owner-finish-acknowledged` event, the game exit and
restoration are separate observations. Use the final result and original
process observations to confirm exit, then check collection and restoration.
The executor uses the configured shutdown route after it releases owned input.
For SE the explicit `window-close-v1` policy uses the exact owned game window.
With `se_shutdown: "main-menu-v1"` and pinned `se_look`, stage
`AutotestSECameraObserver.dll` under `SKSE/Plugins/` and pin its SHA-256 in
`se_look.cameraObserverSha256`. Releasing an occupied reference through
relative mouse input requires ordinary first-person play. A steep view starts by moving toward level, and a level
view can turn horizontally. Both axes share the six-input limit and the
release deadline. The read-only camera observer measures both axes from the
native projection, independently of the selected reference.
Returning to the menu requires two fresh empty cache reads and a final
recheck in the same world. An already empty cache needs no mouse input.
In ordinary third-person play (`stateId=9`), an empty typed cache can be
confirmed passively. The runner checks a stable player and camera, inactive
free camera and orbit, an advancing game frame between empty samples, and
a fresh empty result before requesting the menu. A new reference or a
change of world, cell or camera cancels that path. This route cannot send
look input, force first person, revert transformations or replace the
standard first-person qualification anchor. A successful cleanup preserves
the original scenario outcome.
If the bounded motion ends with an occupied cache naming the exact owned
combat fixture, the runner can sample the native engine pick on both sides
of a fresh typed cache read. It records stable agreement, a stable empty or
different native pick, or unavailable observations. The comparison fits
within the existing shutdown grace. If both sources still select the
verified disposable combat NPC created by this run, the runner can move
that fixture once to an already observed player position on the same
interior floor, behind the current camera. It verifies the exact live
identity and two settled positions. The original cache guard still controls
the menu request. The runner records the menu attempt and any fallback
separately.
Full-cycle qualification still selects `window-close-v1`.

Preview providers can perform finite setup and return to the executor's built-in
interactive hold. They can use the ordinary interactive channel for reads while
the owner inspects the game. A custom loop outside that hold has no such command
channel. Closing the game window outside the executor can leave the exit cause
unknown. It can also prevent active collection from finishing.

Use [`interactive_session.agentInput`](interactive-agent.md) to connect a text or
final-ASR source to an agent and link a scene read or an opted-in movement
action to the owned game session and a separate reply receipt. The SE and
virtual OpenVR movement providers have separate admission policies.
Use the same [interactive agent route](interactive-agent.md) for optional owner
takeover and original DevBench PNG capture within the owned run.
