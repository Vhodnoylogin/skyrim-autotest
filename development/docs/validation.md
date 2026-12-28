# Validation and scope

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
within a failed attempt. The underlying cause of the timeouts is unknown.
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
