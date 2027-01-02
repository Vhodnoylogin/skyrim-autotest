> Historical reference. For current commands see the [native guide](../native-actions.md).

# Validation and scope

## VR physics reads and a single startup recovery, 2026-12-30

These checks used DevBench 1.44.0, MO2 2.5.2 and the shared Launch Queue
0.6.0. The development builds came from `11ac670`. Neither the diagnostic
delay nor the message generator is part of a user package. The original
0.7.0 tag and its archives remain unchanged.

### Window traffic and read deadlines

The first VR report (`20261230-140741-3fdc79`) lost a CBPC snapshot at
the listener deadline. It did not record the message stream. The following
controls distinguish a reproducible scheduling defect from an inference
about the cause of that particular occurrence.

| Trial | Observation |
| --- | --- |
| `20261230-151305-9238b4` | 1,200 empty messages addressed to the owned game window over 3.364 s reproduced the CBPC timeout at 3,030.5 ms on 0.7.0. |
| `20261230-151532-b237cf` | Starting the traffic one read earlier also timed out Havok at 3,032.8 ms. No reliable message count survived this trial. |
| `20261230-152904-a88752` | With the [two verified read sites](owned-snapshot-example.md#vr-snapshots-with-a-busy-window), 1,241 empty messages over 3.604 s allowed 20 reads. Nineteen used the second site. All 47 steps passed. |

The read-only change applies to Geometry, Havok, CBPC and FSMP. The controlled
message tests used identical installed plugin bytes to the final Physics
archive. The latter also carries five DevBench license and attribution files.
For clean runs, the core and all four Physics modules were installed into
private profiles from the complete ZIPs. The two VR runs
(`20261230-154011-7c29d5`, `20261230-154145-439b95`) each passed 47 steps,
with ten CBPC reads between 37.7 and 69.1 ms. SE
(`20261230-154503-0ea1b6`) passed all ten steps. The checks included the
effective providers, loaded plugin order, process exit 0, restoration, original
saves and ticket closure. Times are elapsed observations between logged steps.

### SKSE before the first connection

The original stall (`20261230-141130-cbf7f6`) left an unpaired check
for devbench.dll. The loader's CPU time did not advance between the two
samples. No stack was recorded. The precise native cause remains unresolved.

For a controlled check of [MCP recovery](agent-testing.md#a-virtual-vr-boot-stops-before-devbench-connects),
a separate test-only SKSE plugin consumed one signaled auto-reset event
and requested 175 seconds of sleep on its first load. Two stack captures
of the loader thread showed the test DLL in SleepEx. The 150-second
connection deadline expired after 286 prelaunch discovery reads and zero
health requests. Run `20261230-154718-18ad6c` ended with verified forced
exit 125, zero scenario checks and a failed receipt. After full restoration
the same queue ticket admitted a new game process with matching input
hashes. Run `20261230-155019-42db5b` passed all 47 checks and exited 0.
The two receipts remained separate. Both protected save sets matched,
both restorations succeeded and the ticket closed. The delay demonstrates
the recovery path only. It does not reproduce the earlier native wait.

## 2026-12-29 VR recovery across a Windows restart

A virtual VR run on 0.5.1 lost its process handles across a host restart.
The normal executor refused to infer the exit of the old VR server.
The [previous-boot companion](vr-startup.md#previous-windows-boot-on-a-051-virtual-vr-stand)
at `829e8d0` verified 18 owned processes plus the runner and guardian.
Of 15 SteamVR members, three already had verified exits and 12 needed
previous-boot evidence. Two independent checks agreed on the same inputs.
The restricted process list had only four entries and was unsuitable.
The host check verified all 103 snapshot entries, including 75 original
files and 28 previously absent paths.

The CLAW operator recorded the evidence and used the unchanged installed
executor. The first restore stopped at a loaded virtual driver. After a
separately authorized restart of the idle Steam client, the operator
confirmed all 103 paths twice, unchanged saves, the original driver, no
temporary profile, no restoration errors and a closed queue ticket.
The interrupted test remained failed. No exit code was reconstructed.

Offline regression tests also exercise the ordinary recovery refusal,
atomic evidence recording, restoration, repeat recovery and a new SteamVR
process appearing after recording. These tests use disposable files and
simulated process inventories. Later stricter input validation was tested
on those fixtures without replaying the live recovery.

## 2026-12-28 Research compatibility engine

The [Research API guide](profile-compatibility.md) describes the client
contract. This check covered the library the Bridge worker imports.
It used the 15 `compatibility` and 18 `skyrim_autotest` modules from
`7cccc54983cf582606ad8cac39aa199636ea8969`. All 33 files matched Git.
The isolated runs used each instance's installed Research 2.6.5 reader
and embedded Python. They had no access to repository imports, writes,
child processes or sockets. No MO2 or game launch was needed.

For each instance, the full normalized JSON from `inspect_saved(saved)`
matched the SHA-256 of the previous analyzer at `9649b9d` on the same
inputs. Counts include repeated plugins across profiles. The selection
excluded disposable profiles from concurrent sessions.

| Instance | Profiles | Active | MAST | Gaps | Errors | Compact JSON bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SE | 5 | 276 | 792 | 0 | 0 | 2,281,610 |
| VR | 5 | 1,156 | 3,615 | 0 | 1 | 6,803,889 |
| SE test | 3 | 47 | 126 | 0 | 0 | 374,088 |
| VR test | 18 | 206 | 310 | 0 | 0 | 1,790,135 |

All four accepted reads returned `readComplete=true`. For each instance
the checker rejected five stale inputs before building the file index.
These tests varied only in-memory copies of the profile list, MO2 INI
digest and the three order document digests. Separate VR test passes
rejected changes in Overwrite during the scan. VR Core still had
14 local FormIDs outside the light range in `VR poison VFX.esp`. Risks
and review items remain in the reports. This comparison did not exercise
HTTP transport, deployment, live VFS or gameplay.

## 2026-12-28 VR QASmoke A/B

The saved `Autotest-5bc86c6-QASmoke-AB` profile kept two starred
plugins that the December 13 exit test staged in Overwrite for one
session. The original A/B recipe pinned both files and the load order.
Its fixture script resolves NPC `0x800` in both arms. Restoring Overwrite
left no active provider for either file. Only 13 of 15 active plugins
could be parsed, with 20 MAST links.

During one Launch Queue maintenance slot, a dedicated VR test mod
(`test_Autotest - QASmoke AB 5bc86c6`) supplied the exact files below.
Both have only `Skyrim.esm` as master. The four ARMA meshes resolved
to Elegant Werewolf and `Skyrim - Meshes0.bsa`. The race, class, voice,
combat style and audio template references resolved in the base master.

| File | SHA-256 |
| --- | --- |
| `CLAW.esp` | `cac9d75760dfda81315c760dd6769958eb125958c93e69806855b3073b768739` |
| `test_CLAW - VR CBPC Contact Fixture.esp` | `2eef81e8f56022d2adba1991b80f038d06e5f9689fb666edf53b00d8ad314305` |

Only QASmoke gained one enabled line in `modlist.txt`. The 226 other
checked documents, plugin order and other projected plugin providers
matched before and after across 24 VR test profiles. Both physical and
VFS projections selected the new mod in QASmoke only. Overwrite stayed
clear of both files. The temporary original was removed and the ticket
closed. No CLAW DLLs were enabled.

QASmoke now has 15 parsed plugins and 22 MAST links. Both
`active_file_missing` errors and both `plugin_missing_active_source`
risks cleared. Two independent Realm of Lorkhan VMAD risks remain.
Withholding either provider or both in memory reproduced exactly the
corresponding missing-file errors. The checker was unchanged.

| Instance | Saved profiles | Active entries | MAST links | Gaps | Errors | Exit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SE | 5 | 276 | 792 | 0 | 0 | 0 |
| VR | 5 | 1,156 | 3,615 | 0 | 1 | 1 |
| SE test | 3 | 47 | 126 | 0 | 0 | 0 |
| VR test | 24 | 294 | 444 | 0 | 0 | 0 |

Each instance used its own installed Bridge Research 2.6.5. All 65
manifest files matched per instance. The normalized JSON for the same
37 saved profiles matched with the development library (0.6.0a7) and
the installed libraries (0.4.0 gaming, 0.5.1 test). The gaming VR error
still reports 14 out-of-range local FormIDs in `VR poison VFX.esp`.
Complete reads do not establish generator coverage or runtime behavior.
No MO2 or game launch was needed. Replaying the historical test would
also require its scenario-specific inputs, including the fixture PEX.

## 2026-12-28 VR primary masters

Eight VR test profiles listed the six base masters explicitly without
stars in `plugins.txt`. All six were also present in the correct order
in `loadorder.txt`. Installed Research 2.6.5 returned `unknown` for the
48 explicit entries. The [previous pass](#2026-12-28-vr-test-model-directories)
reproduced 60 gaps on the original 22 profiles.

MO2 2.5.2 had `force_enable_core_files=true`. The installed VR game
plugin contained the same six names as the control profile. Both Bridge
projections selected the same physical game Data files. Their TES4 headers
and nine MAST links agreed with the saved order. Under one Launch Queue
maintenance ticket, only the six unstarred lines were removed from each
affected `plugins.txt`. The byte comparison covered all eight changes
(688 bytes total). All 34 starred entries, profile orders and other
checked documents were preserved. Temporary originals were removed and
the ticket closed.

| Affected profile | Active entries after repair | MAST links |
| --- | ---: | ---: |
| CLAW VR Legacy Morph Probe | 7 | 10 |
| CLAW VR Legacy Morph Test | 7 | 10 |
| Morphbench VR Bounds | 14 | 22 |
| Morphbench VR Diagnostic0.7.1 | 14 | 22 |
| Morphbench VR Human Colliders | 14 | 22 |
| Speech Broker VR | 9 | 9 |
| Speech Broker VR Local Components | 8 | 9 |
| VRIK Holsters VR | 9 | 12 |

The eight profiles alone passed with 82 active entries and 116 MAST links.
On the original 22 profiles the active count rose from 216 to 264 and
the link count from 324 to 396. All eight `unknown_state`, eight
`missing_primary_order` and 44 `unknown_master_state` gaps cleared.
Two new CLAW profiles were present for the full repeat. All 144 primary
entries across 24 VR test profiles were `implicit`.

| Instance | Saved profiles | Active entries | MAST links | Gaps | Errors | Exit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SE | 5 | 276 | 792 | 0 | 0 | 0 |
| VR | 5 | 1,156 | 3,615 | 0 | 1 | 1 |
| SE test | 6 | 110 | 278 | 0 | 0 | 0 |
| VR test | 24 | 294 | 442 | 0 | 2 | 1 |

The VR light FormID error and the two missing files in the older QASmoke
profile remain visible. For a negative control, the original eight lists
were reconstructed in memory, checked against their pre-change SHA-256
values and passed through the installed Research classifier. The updated
checker showed all 48 pairs of line numbers and reproduced all 60 gaps.
An incomplete report still returns exit 2.

The checks used each instance's installed add-on without launching MO2
or either game. A concurrent change to SE test Overwrite invalidated one
read. After that session restored the instance, the normalized JSON on
each of the four instances matched between Autotest 0.6.0a7 and its
installed library (0.4.0 on gaming instances, 0.5.1 on test instances).

## 2026-12-28 VR test model directories

The [initial scan](#2026-12-28-installed-bridge-research-265) found two
directory junctions under the Whisper RU model's `weights` directory.
Research 2.6.5 reported both as `redirected` in all 22 saved VR test
profiles. Only Speech Broker VR enabled the mod.

During a shared Launch Queue maintenance slot both directories were
replaced with ordinary folders containing the original Small and Turbo
files and their respective `SHA256SUMS`. The four installed files total
2,112,157,415 bytes. They have independent file identities and match the
source hashes. The shared files, 21 other mod files and 211 configuration
and profile documents stayed unchanged. The parked junctions and staging
directory were removed and the ticket closed.

The installed Research projection found both binaries and checksum lists
in the enabled model mod. Polygon Fixture still supplied both descriptors
with the same relative weight paths and required checksum verification.
The other 21 profiles kept the model mod disabled. All 22 generator
reports had complete reads, complete alternative inventories and no
`generator_read` gaps. The two Skyrim Autotest VR profiles passed together
with exit 0.

Each instance used its own installed Research 2.6.5. All 65 manifest
entries per installation matched. Both `project --view physical` and
`project --view vfs` completed without issues for the same 38 saved
profiles. The second view predicts the loose-file projection. There was
no live MO2 or game check. For each instance, the normalized Autotest JSON
matched using the 0.6.0a7 library and the installed Autotest library
(0.4.0 on gaming instances, 0.5.1 on test instances). The comparison
excluded a concurrent disposable profile from the second VR test scan.

| Instance | Saved profiles | Active plugins | MAST links | Autotest gaps | Errors | Exit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SE | 5 | 276 | 792 | 0 | 0 | 0 |
| VR | 5 | 1,156 | 3,615 | 0 | 1 | 1 |
| SE test | 6 | 110 | 278 | 0 | 0 | 0 |
| VR test | 22 | 216 | 324 | 60 | 2 | 2 |

The VR error still covers 14 out-of-range local IDs in `VR poison VFX.esp`.
In VR test, eight profiles listed all six primary masters without stars
in `plugins.txt`. Research returned `unknown` for those entries. The 60
remaining gaps comprise eight `unknown_state`, eight `missing_primary_order`
and 44 `unknown_master_state` findings. The older
`Autotest-5bc86c6-QASmoke-AB` profile still lacked projected files for
`CLAW.esp` and `test_CLAW - VR CBPC Contact Fixture.esp`. No saved lists
or checker rules were changed.

## 2026-12-28 installed Bridge Research 2.6.5

The earlier offline checker loaded Research from each
instance's own `plugins\mo2aibridge\research` directory. All 65 files listed
in each of the four installed manifests passed SHA-256 verification. The
checks used isolated Python 3.14.11 with bytecode writes disabled. The
standard JSON passes denied writes, child processes, networking and access
to other repositories. No Bridge checkout, MO2 session or game was required.

| Instance | Saved profiles | Active plugins | MAST links | Read complete | Exit |
| --- | ---: | ---: | ---: | --- | ---: |
| SE | 5 | 276 | 792 | Yes | 0 |
| VR | 5 | 1,156 | 3,615 | Yes | 1 |
| SE test | 6 | 110 | 278 | Yes | 0 |
| VR test | 22 | 216 | 324 | No | 2 |

Counts include repeated plugins across profiles. The comparison used
the same saved inputs for each pair, excluding other sessions' disposable
profiles. The checker with its own 0.6.0a7 library and with the full installed
Autotest libraries (0.4.0 on the gaming instances, 0.5.1 on the test instances)
gave matching normalized JSON within each pair. The earlier Research CLI used its
own 15-module 0.5.0 subset. Its `saved`, `project` and `generators` commands
were also exercised on one profile per instance. Separate 7-Zip listings
matched 9 Papyrus Extender files on SE and 8 on VR by size and CRC32.

- VR Core retained the light-plugin error for 14 local IDs in
  `VR poison VFX.esp`. The two gaming reports matched the earlier baseline.
- In VR test, both `project` and `generators` reported two redirected
  directories for the Small and Turbo Whisper models, including for a
  profile where that mod was disabled. Autotest preserved the incomplete
  read. Eight profiles had unknown primary states. All 44 dependent links
  remained individually visible as `unknown_master_state` gaps. Two active
  plugin files were missing from an older QASmoke profile's projection.
- A pass that overlapped an Overwrite change stopped with
  `Physical layer changed`. It was discarded. A new read after restoration
  confirmed the same two redirected paths, with 154 checked profile
  documents unchanged during that read.

These results cover saved data and the installed Python interfaces.
They do not establish live VFS, game startup or generator freshness.

## 2026-12-28 SE wait investigation

The two [log cleanup trials](#2026-12-28-skse-log-cleanup-on-se-and-vr)
failed on their second wait. No thread samples were taken in those runs.
The test profile was Skyrim Autotest SE, QASmoke, Skyrim SE 1.7.104.0,
SKSE 2.3.1, DevBench 1.43.0 and Autotest 0.6.0a7. All live trials used the
shared Launch Queue with one launch per ticket.

On `cb22c81` the one-hour and 24-hour pair passed in `121753-32cbe7`,
`121951-f088ac` and `122314-b1531e`. Five pairs passed in `122054-110798`.
Two further runs captured the failure.

| Run | Request | Frames at the 5 s deadline | Main thread |
| --- | --- | --- | --- |
| `122521-0c3767` | 24 h after a verified hour, with the log fixture | 1116 → 1117 | waiting for the hourly actor jobs |
| `123701-96b9fe` | first operation of 24 h, without the fixture | 1094 → 1095 | same wait |

Three noninvasive samples per owned PID at about 3, 6 and 11 seconds
showed the same stack, unchanged main-thread CPU time and all 16 job
workers idle. On that executable the return sites in SkyrimSE were
`+EBC142`, `+77BD7D`, `+7496A5`, `+745F40` and `+659F53`.
Address Library IDs 41301 and 40485 identify the non-high actor update
and `Actor::AdvanceSleepWaitTick`. The latter called the former at 3600
game seconds accumulated in 900-second ticks.

The normal frame launches the TES animation job before updating the
player. Both TES animation and the hourly actor update submit to, wait on
and reset job list 7. In the observed stall the list had no remaining
active work while the player update still waited for completion. This
supports a race over that list. The precise interleaving is unobserved.
DevBench first dispatches `StartWaiting` and later queues separate polls
for completion. A 504 saying the queued task never entered can describe
one of those polls even after the native wait started. An uncertain wait
must never be replayed.

A diagnostic limit of one worker in the profile copy did not help
(`124427-5499d7`) and was discarded. With the normal worker count,
`125704-009ded` observed two native wait starts on different worker
threads and the first wait stop on the main thread. A listener that only
accepted a start on the main thread did nothing. The second wait stalled
at the same call sites. In `130226-bda0ef` the ownership check rejected
the trial callback. At the stall, 69,300 of the requested 86,400 seconds
remained, direct evidence that the wait was already in progress. The
input callback in `130404-08d396` was also insufficient. Three samples
still showed 11,700 seconds left. These six failed trials required a
forced stop, retained their failure verdicts and restored the original
files and saves.

The [SE wait scope](se-wait.md) uses the game window thread to exclude
normal animation scheduling for just the native wait. There is no sleep
between actions to avoid the race, no changed time limit and no retry.
The probe in `131005-144a23` completed six full days. The first integrated
build in `132230-e90dba` correctly stopped before the first request because
the mapping name disappeared after the last handle closed. Keeping the
handle alongside the view fixed that channel. The run closed normally.

| Development build | Run | Result |
| --- | --- | --- |
| Integrated scope | `132734-d693c9` | Exact original 1 h and 24 h pair, 5 steps |
| Built from CommonLib sources | `133332-cb6ee3` | Eight adjacent pairs, 25 steps and 114 assertions |
| Sequence verification | `133934-6c39a1` | Six 24 h waits, no leading hour or log fixture |
| Explicit interruption check | `134143-86174b` | Original pair, 24 h in 1.881 s |
| Extracted SE package | `134733-f99d46` | Original pair, 24 h in 1.90 s, 167 executor files matched the archive |

Each successful row verified a single receipt per requested duration,
matching native event thread IDs, return of the flag, the same process,
world and cell, elapsed days and wrapped hour. Each exited normally with
the original saves unchanged. The original five-step scenario SHA-256
was `3bf4ee2de09b0539c180b44a217e7468061e3cb9056ebb151dee3064d30ad67a`.
The action timeout was 60 s and the game-hour tolerance was 0.1.

### Repeating the SE check

Use the [SE wait procedure](se-wait.md) with a disposable QASmoke scenario
and save custody enabled. Read `inspect` with `kind=scene` first. Require
`playerLoaded=true` and `cell.editorId=QASmoke`. Run one native hour, read
the scene again, run 24 hours and repeat the scene check. Give each action
a new ID. Require both completion flags and elapsed hours in the original
range (0.9–1.1 or 23.9–24.1). Do not insert a delay. For the adjacent
case keep both waits together, assert cell ID `0x00032AE7` before and
after each wait and read the scene after every pair. For the full-day
control start with 24 hours and omit the test log writer entirely.

The following trials used the executor in `d4b8506` and the same SE DLL, SHA-256
`324bcbed43085aba82ffb993a51ec0621ac8f5781b840bb82b07fcd325d34461`.
Four separate local builds reproduced it, including one from the portable
archive and one from the six tracked inputs read directly from Git with
the same compiler and external SDK.
Times below include the wait, scope acknowledgements and clock verification
from the saved intent to the outcome.

| Run | Executor | Actions | Steps / assertions | Time per 24 h |
| --- | --- | --- | ---: | ---: |
| `135358-a69579` | Checkout | Original pair | 5 / 14 | 1.884 s |
| `135953-0001d6` | Extracted SE | Eight adjacent pairs | 25 / 114 | 1.857–1.914 s |
| `140135-6e55c2` | Checkout | Six full days, no test log writer | 13 / 38 | 1.821–1.955 s |
| `140741-9f8503` | Extracted SE | Original pair | 5 / 14 | 1.864 s |
| `141323-6a1a73` | Checkout | Five pairs with the original scene checks | 21 / 62 | 1.880–1.911 s |

These five independent processes completed 69 steps and 242 assertions.
There were 36 single requests, 15 of one hour and 21 of 24 hours.
The median time for a day was 1.887 s. Across all 36 requests the maximum
deviation from the requested duration was 11.07 game seconds. The two
clock measurements differed by less than 0.032 game seconds. Every request
had a unique intent, matching completion receipt, both wait events on the
game window thread, an uninterrupted end and confirmed release. Ordinary
calendar time also advanced between the waits in the adjacent trial.

For each run the four input pins matched and all archived executor inputs
matched the selected source (224 Python files from the checkout or 167
files in the extracted SE runtime). The two package runs used the embedded
interpreter. All five processes exited with code 0, healthy heartbeats,
complete collection, verified restoration, unchanged saves and closed
queue tickets. The staged DLL, temporary profiles, backups and eight
log fixtures were removed. Only the summary is retained here. These
results cover the tested SE executable and QASmoke profile. They do not
establish the precise order of the original two stalls or the behavior of
third-party effects during the wait.

In the extracted SE package, the QASmoke scene check alone retained all
eight entries in the original VFS plan. The wait scenario added only
`SKSE/Plugins/AutotestSEWait.dll`. An explicit absence requirement or a
different SHA-256 blocked the plan in `config-check`. The VR archive did
not contain the helper or its Python module.

All six checkout suites completed with 3,002 passes and three skips.
Windows refused creation of file and directory symlinks (error 1314).
All 44 distribution checks passed, including the build recipe from an
unrelated directory and a separate run of the portable tests (2,567
passes, six skips including three checkout-only packaging tests). The
portable run overlaps the checkout tests.

### Primary checkout after the SE wait merge

The primary checkout at `edc63fb` had LF in `npc_persistence.py` and the
fresh worktree had CRLF per its Git attributes. That accounted for the
entire executor fingerprint difference. All 524 lines and all 224 compiled
Python modules matched. The local DLL path also changed the configuration
digest. The original file stayed untouched. Reusing either old pin failed.

After 111 local regression tests, a sixth Launch Queue ticket used the
primary checkout's own four pins and the exact original five-step scenario.
Run `141919-165526` passed all 14 assertions. The 1 h and 24 h requests took
0.393 s and 1.870 s. All 227 archived inputs matched the primary executor
byte for byte. Both wait events matched the owner thread for each operation.
The game exited normally with code 0. Restoration, unchanged saves, removal
of the two log fixtures and ticket closure were verified. Together the six
processes verified 22 full days and 16 single hours without a timeout or
reissued command.

## 2026-12-28 SKSE log cleanup on SE and VR

The [cleanup rules](run-review.md#skse-log-cleanup) were exercised through
the shared Launch Queue on Skyrim SE 1.7.104 in QASmoke and Skyrim VR 1.4.15
in Realm of Lorkhan with virtual devices and DevBench 1.43.0.
A temporary test-only SKSE plugin
used exclusive creation inside the game to write one ordinary log and one
clearly labelled synthetic CrashLogger report. Both included the actual PID.
The report used an exception address without a module. No exception was
injected. The plugin is outside both distributions.

Two development pairs (`094809-921be0` / `094857-a335ad` and
`100114-926c34` / `100200-4b1cab`) passed. In each of the following five
attempts, all 223 archived executor Python sources matched `cf4229b`.

| Run on 2026-12-28 | Edition | Scenario and game exit | New logs removed | Existing files retained |
| --- | --- | --- | ---: | ---: |
| `100821-6058a6` | SE | 24-hour wait returned HTTP 504, menu unavailable, forced stop 125 | 2 | 45 |
| `101427-000d49` | VR | New game, HMD and two hands, normal exit 0 | 2 | 233 |
| `101540-ea0ff5` | SE | Same wait failure and forced stop 125 | 2 | 45 |
| `102138-940ced` | SE | Both waits verified, normal exit 0 | 2 | 45 |
| `102224-3169a3` | VR | Second new game and tracked devices, normal exit 0 | 2 | 233 |

The first two SE attempts on this revision hit the existing five-second
DevBench main-thread deadline. In each case only one frame elapsed during
the request. The last SE scenario retained all five steps and added a
two-second read of the game frame counter between the one-hour and 24-hour
waits. It observed 124 frames in the same world. The calendar advanced by
1.002 and 24.010 hours within the original tolerance. No command was retried
within a failed attempt. The [SE wait investigation](#2026-12-28-se-wait-investigation)
above covers the later reproductions.
The final pair used the persistent work-drive temp directory so a Steam
client reopened during restoration would not inherit the test folder.

All nine queue tickets closed after one launch each. Both failed SE verdicts
were retained. All 18 test logs were removed.
Each source disappeared only after its complete evidence was collected.
The evidence size, SHA-256, file identity and process times were checked.
All 19 existing VR crash reports kept their SHA-256. The test profiles and
rollback copies were removed and saves matched. When Steam held the staged
VR driver, the existing idle-only recovery path reopened the client.
Temporary run data was discarded after review.

Separately, a Windows child process wrote and closed a synthetic report,
then exited with code 1. Its retained process handle and report were sufficient
without a live writer observation. Read-only parsing recognized 19 historical
VR reports and rejected all 57 wrong PID, edition and time-window controls.
These checks do not establish a real in-game crash on either edition.

The six offline suites discovered 2,991 tests, with 2,988 passing. Windows
denied symbolic link creation (1314) for three save tests. The SKSE-specific
hard link, directory junction, locked source and file replacement tests ran.

## 2026-10-25 independent0.3.4 candidate — not qualified

The Root Builder candidate passed source/portable tests and installed read-only
planning, but its bounded VR run did not reach a fresh matching DevBench API.
None of the declared menu/Papyrus/typed-return/save-load checks ran. An owned
game process was observed; a later Steam-created game was outside SKSE/DevBench/
USVFS. Its relationship to the original launch and the exhaustive start count
remain unproven. The observed lower bound is two game processes, not an exact
attributed count. One Bridge launch request does not establish one physical start.

The first cleanup refused the foreign game only after shutting down owned shared
VR services. The later game's fatal exit followed that runtime shutdown; this
cannot explain the initial missing API. Recovery subsequently verified tracked
Root/source/cache/settings restoration, archived the copied profile and restored
the source selection. This does not attest unknown write domains of the unowned
game or convert the failed attempt into successful qualification.

Version0.3.5 moves the foreign-game guard before shutdown and repeats it during
the sequence; ownership is never inferred from time/path alone. Its regression
tests prove call ordering and refusal, not a new live run. Original plans, unknown
accounting and the retained qualification barrier must remain unchanged. Current
SE1.7.104 also needs a separately compiled/qualified modern SDK/provider and exact
normally acquired game dependencies; a VR candidate is not SE acceptance.

## Historical independent extraction

The extracted independent source passes 59 regression checks: original recovery,
PID reuse, ancestry and delayed-modal checks, plus explicit configuration,
external runtime policy, staging confinement, durable config recovery, portable
guardian imports, fixture validation before mutation, queue independence, bounded
physical publication, numeric assertions and typed post-step reference contracts.
No test in that suite launches Skyrim or SteamVR.

Fresh ZIP extraction and standard wheel installation passed 12 smoke checks
from an unrelated working directory and an isolated Python process, including
the full 59-test extracted suite. The native C++ lease harness also passed: a
complete frame survives a partial read and original expiry releases input.
Regression mutex tests use their own real Windows mutex namespace, so they
cannot contend with an independently running game test.

A clean external driver rebuild fetches 15 exact-commit SHA-256-pinned files and
the pinned OpenVR SDK header, with source/compiler/binary metadata. The known
incomplete full-history Git cache is retained; it is not needed by the builder.

`tools/build_distribution.py` emits ZIP/wheel/manifest outside Git. Use
`tools/check_distribution.py --distribution <output> --work <new external dir>`
to verify fresh extraction from an unrelated working directory, init overwrite
refusal, standard pip --no-index --no-deps wheel installation, isolated Python
imports/commands and the extracted regression suite. Installed/extracted copies
do not reference the original project path provider or journal ledger.

The predecessor support executor was qualified in a combined physical grip plus
reference/node observer session with 20 passed checks and 739 verified restoration
paths. That evidence establishes the inherited workflow, not fresh acceptance of
this packaged source. Record each independent live qualification separately,
including the exact distribution manifest, scenario, external fixture hashes,
driver build manifest, session result and restoration checks. Physics/contact
coverage depends on the separately installed data provider.

Known limits: no universal filesystem sandbox; additional mod writes require
extra_files declarations. Ordinary-radius and arbitrary controller controls are
not qualified by the enlarged-radius firewood probe. Direct DevBench input and
background OpenVR observations are not proof of physical scene input. Reliable
visual goldens require a registered capture provider. A frame command publication
has no driver ACK; tests must assert the actual game outcome. Runtime dependencies
are separately installed licensed third-party programs/mods, not bundled files.

Independent live recovery acceptance (2026-10-04): session
20261004-221841-eb9c93 deliberately exited after-ready with code99. The independent
guardian completed recovery; all738 snapshot paths were independently compared
with their pre-run state, with no restoration errors. Original fixture save
hashes were unchanged. Expected run result is failed, not a passing mod test.
This run stages no observer plugin; physics acceptance is separately qualified.

Upstream scope update: Devkit's author does not plan the full automation API.
The maintained adapter is now treated as our owned automation-backend candidate;
its qualification and prototype limitations remain unchanged by that decision.
See ownership.md for the credited provenance and exact author reply.

Retained combined-run failure: 20261004-222952-4157c4 failed at owned foreground
acquisition before physical/physics assertions; restoration completed. The
executor had made one SetForegroundWindow request and immediately checked the
result. Browser activity during bootstrap is a possible contributor, not an
established cause. The revised helper uses asynchronous owned-window restoration,
bounded settling/repeated requests, rechecks process/window identity, and may
briefly attach only the executor and its own game's threads, always detaching.
It never attaches to the foreign foreground application's queue, injects keys,
or changes global foreground policy. A positive API return alone is insufficient;
Windows' actual foreground PID must match the live owned process. Four mocked
regressions cover settling, denial/deadline, PID loss and detach-on-error.

API references: [SetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow),
[ShowWindowAsync](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-showwindowasync),
[AttachThreadInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-attachthreadinput).
Windows can still deny focus; the probe fails closed in that case.

Configuration isolation correction: the failed 222952 run also exposed recovery
activating a completed historical session's saved configuration before checking
`done`, replacing the caller's staged-plugin/token settings. That run therefore
is not observer/physics evidence. Recovery now skips completed records before
constructing sessions, freezes its original scan directory, restores abandoned
sessions under their durable environment, and restores the caller configuration
in `finally` including exception paths. Four regressions cover live-owner refusal, completed old
runs, multiple abandoned runs with a different runtime, and failed recovery.

Retained setup failure: 20261004-223713-06a43c failed before game launch because
initial input publication and heartbeat used the same temporary frame file
concurrently. Restoration completed for733 snapshots. The intended observer
staging configuration was preserved, but this is not physics evidence. Initial
frame selection/publication now holds Session.lock, matching heartbeat, generic
driver steps, built-in pose/release and cleanup. The hardware writer separately
serializes file transactions. Deterministic threaded regressions verify the
shared temporary file cannot race and an expired heartbeat cannot overwrite a
newly selected pressed frame.

Retained foreground failure: 20261004-224033-9d21d3 staged observer0.2 correctly,
but Windows denied all31 foreground requests even without concurrent browser
interaction. All739 snapshot paths restored without mismatches. Focus acquisition
is not qualified by the mocked tests alone. Read-only diagnostics found a
foreground ChatGPT window in the interactive Windows session, rather than a
locked/service desktop. The helper now records owned window handles/classes/titles,
actual foreground PID/thread and AttachThreadInput success/errors, and initializes
its message queue with PeekMessageW before an owned-thread attach attempt.

An explicit allowBackgroundVR option can empirically qualify the same physical
probe without treating focus as a mandatory assumption. It is restricted to the
physical backend, records each failed focus request, and preserves every existing
controller/world outcome assertion. It is not enabled by default; the later run
below qualifies this mode. Five regressions cover strict default failure, recorded
opt-in semantics, backend gating before mutation, and scenario option validation.

Background physical qualification and retained combined failures: session
20261004-224650-11b401 passed all14 unchanged physical hand/grip/hold/release
checks with both foreground requests denied. This positively qualifies physical
input in that explicit background mode, but the complete run failed later. Its
own cleanup verified739 restoration paths; a later comparison made during
another live session is not independent before/after evidence for this run.

Updated-distribution recovery fault225005-d96d1c: independent guardian reported
failed/done/restored, and738 paths were independently compared with zero errors;
source save-pair hashes were unchanged. The fault intentionally terminates the
executor after-ready; no assertion is made about the PTY wrapper exit code.

Corrected failure attribution for224650-11b401,225250-e074c8 and225925-02925d:
the physical probe itself called Disable/Delete on its fixture before postSteps.
The observer correctly reported the deleted/disabled reference and unavailable
physics; missing bodies cannot be attributed solely to a Get3D/body getter.
Run225925's739 restoration paths were independently verified with zero errors.

Fixture lifetime now spans postSteps: the copied session's spawned entity stays
live until owned game shutdown; there is no late Delete of a potentially reused
FormID after a reload. Default no-continuation cleanup remains, but checks its
reference lifetime first. Typed probeObject substitutions check the contiguous
DevBench lifecycle event stream and fail closed on load/new-game transitions,
event gaps, stream resets or an unreconciled racing head. Explicit world-changing
post-step requests invalidate the variable before mutation. The cursor is captured
before spawning and immediately reconciled after creation, so a concurrent load
cannot be adopted as the newly spawned reference's baseline. Eleven additional
regressions cover live continuation, immediate default cleanup, stale-ID refusal,
world-changing command classification and event cursor/gap/race behavior.

Retained combined run232311-1e8ba5 passed all14 physical checks plus actual body
availability, center-of-mass relocation, falling velocity, contact events and
missing-reference handling. The whole run failed after its intentional save
reload: the observer explicitly abandoned a queued read before starting it, and
the executor treated that structured transient as a terminal tool error. That
is partial qualification, not a passing complete scenario.

Polling observer snapshots now retries only structured abandoned_before_start
responses within the original step deadline. Every attempt retains identity
checks and logs; capabilities, mutations, unknown failures and any started-read
outcomes are not retried. Six regressions cover eligible retry/evidence,
ineligible calls, unknown outcomes, the absolute deadline and late success.

Complete fresh portable acceptance: session20261004-232801-17bda0 passed all24
records (21 assertion checks and3 explicit observations). This was extraction11
of runtime commit1a33c33: ZIP SHA-256
`a812b6ac680568fb99c2e5278238784fc120ddec404c55c972f4fab79e9bd460`,
scenario SHA-256
`8b188b67c0ea2f96e17528c3ddf1442aafbdfcc1d2ee27113d911b9349395eeb`,
and separately staged Observer DLL SHA-256
`6d0302e082af7ef2d3fd8f2f019794ff44019e893423f44023fc5f3d289cde28`.
The exact qualification scenario and authorized save pair remain external;
distributed examples contain no private save names or paths.

All14 physical hand/grip/hold/release checks passed, followed by capabilities,
body availability, actual center-of-mass relocation, falling velocity, contact
events, missing-reference handling and observer load generation2 after reload.
Measured center-of-mass Z moved99.754234->102.929619 and subsequent velocity
Z was-2.556703. Body UID changed281->283 with attachment epoch1->2; those values
describe this session only. The collector returned22 callbacks, including5
non-speculative, enabled touching records with negative signed separation, with
no reported busy drops or sequence gap. This proves observed callbacks and
motion in the declared sampling phases, not final solver impulses or deterministic
physics. Empty collection cannot establish absence of contact.

Immediately after completion, all739 snapshot paths were independently compared
with their pre-run state with zero errors, before another session could modify
the environment. Original fixture save hashes were unchanged and the temporarily
staged Observer plugin was removed. The run result was passed/restored with no
restore errors. This qualifies the stated physical background probe and chosen
observer checks; arbitrary mods, ordinary grab radius, free-form controller
timing, visual goldens and undeclared filesystem writes remain outside that scope.

Final recovery qualification with the same extraction11 runtime: session
20261004-233010-420ef0 deliberately terminated the executor after-ready while
Observer was staged. The independent guardian recorded the expected failed
test and restored all739 snapshots. Immediate independent comparison reported
zero errors, original save-pair hashes were unchanged, and no physical checks
were expected in this fault run. The source uses os._exit(99); no claim is made
about the outer execution wrapper's child exit code. The final distribution
changes only documentation after runtime commit1a33c33; all packaged runtime
Python/header/JSON bytes are compared with the live-qualified extraction11.

## 2026-10-05 cell-readiness correction (offline validation)

Three retained launches on two mod scenarios stopped before subject tests at
an empty HTTP500 `api/tool/inspect` response immediately after `coc QASmoke`.
The runner prematurely aborted its existing cell-readiness loop. The server
cause is unknown; this does not establish a mod defect or a transient condition.
The correction retries only candidate scene-readiness failures under one
90-second deadline, retaining each error, owned-process checks and the stable
cell requirement. No mutation or scenario is retried.

Twelve new offline regressions cover recovery after candidate HTTP failures,
persistent failure, stability reset, wrong cell, error text containing the target
cell, terminal unknown/identity errors, structured abandonment, late responses,
no repeated load/coc, exact HTTP metadata, identity rechecks, and deadline
accounting including health requests. All71 executor tests pass. No game was
launched for this correction. Earlier live acceptance above qualifies its exact
historical build, not the changed runtime; live confirmation is still pending.


## 2026-10-06 common startup and current limits

The executor now handles identified character creation, Realm Begin and
Speech Broker confirmation dialogs using DevBench structured menu/queue data,
and requires stable loaded-world/gameplay readiness before subject actions.
Two separate identical Speech Broker notices were handled in the Core New Game
qualification. A responding API or an input publication is not readiness.
Unknown blocking prompts remain failures with their available text/buttons.

The last Core New Game qualification passed all fourteen HIGGS physical
hand/grip/exact-reference hold/release checks and restored its environment.
Vanilla controller activation into the player inventory remained unsuccessful;
this is separate from HIGGS holding. Minimal Realm qualifications also proved
world loading, movement, keyboard jump and hand movement. Controller jump
remains an optional failed check. Runtime and copied-profile activation-hand
fixtures did not establish left-hand selection; missing target coverage is
unavailable and cannot become a passing pickup assertion.

The metadata compatibility candidate is documented separately in
[devbench-compatibility.md](devbench-compatibility.md), with its acquisition
recipe. The current build passed 145 offline regressions and all twelve fresh
portable/wheel checks. This is not a fresh combined Body Pouches game run.
Body tests that require HIGGS/structured state can proceed with pinned repaired
DevBench instrumentation; broad control-chain acceptance remains incomplete.
No further diagnostic launches were made after the owner stopped them for
usage-budget reasons. Retained fixtures, reports and raw game code stay external.

## 2026-10-06 Body Pouches readiness blockers

The subsequent real Body attempt ended before subject testing: QASmoke loaded,
but87 scene requests failed with json.type_error.316 (final byte0xC7), and an
unresolved MessageBoxMenu opened during the transition. Zero of122 requested
checks ran. The copied profile was successfully archived and removed; a
separate diagnostic source-profile removal was blocked by command review.
This overrides the earlier provisional ability-to-dispatch assessment above.

The common cell wait now handles late startup modals, checks loaded player3D
and exact editorId/formId, stops immediately on identified UTF-8 serialization
errors, and limits consecutive unclassified HTTP500 errors to three. One
deadline and no repeat of load/coc/input mutations are retained. Unknown dialogs
remain terminal with collected text/buttons. Five added offline regressions
cover the actual UTF-8 failure, modal arrival, unknown choices, unrelated cell
text/no loaded player, and safe display-text degradation versus unavailable
identity. All150 executor tests pass. This is not a live Body acceptance result.

## Optional video recorder 0.1.0 on the 0.9.0 candidate

Both trials used the same recorder ZIP
`5810b2899449a0a9411d0877058f8635d1f5f7fa20156d6ea00daf765a8c058f`
and the managed Launch Queue path. The runs checked three timestamped
markers against actual video frames, the game process identity, final MP4
and original saves. Both closed normally with restoration.

| Runtime | Run | Checks | Frames | Seconds | Physics PTS (s) |
| --- | --- | ---: | ---: | ---: | ---: |
| SE 1.7.104 | 20261231-005221-e6d07c | 15/15 | 106 | 3.851556 | 1.127256 |
| VR 1.4.15 mirror | 20261230-162203-362603 | 52/52 | 165 | 6.916 | 2.040456 |

SE used libx264. Its MP4 SHA-256 was
`eb13ad23c98f02d011e178a62989b191d4ec02243364918ecff9b1178c904be2`.
These runs qualify short captures only. WGC frame counts cannot establish
engine FPS or headset display timing.

## Paired core releases from 0.9.0

Build SE/AE and VR from the same component manifest. Test both final ZIPs through Launch Queue before uploading either. Publish both under one version, including single-edition fixes. Check both Nexus hashes and internal versions. Physics and Launch Queue retain their own versions.
