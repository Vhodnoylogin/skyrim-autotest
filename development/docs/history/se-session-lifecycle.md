> Historical reference. For current commands see the [native guide](../native-actions.md).

# SE initialization and process-exit boundary candidate

Version0.3.10 uses the direct `devbench-startup-ui/1` native menu contract for
explicit SE startup. It replaces the0.3.9 Papyrus UI path, which actually timed
out on the main menu before VM initialization. The native contract is provided
by the separately pinned owner DevBench compatibility fork; there is no silent
Papyrus fallback. Snapshot, one checked NEW selection and one checked confirmation
are distinct. Unknown contract/typed state and uncertain mutations stop; no replay.
Use the [direct startup provider acquisition recipe](devbench-native-startup.md).

Version0.3.9 addressed two different operational prerequisites. Neither a source
test nor27passed ABI assertions is complete native qualification or mod acceptance.
The frozen0.3.8 package, existing subject orders and old failed evidence stay unchanged.

## Read-only settlement during shutdown

A complete Windows Toolhelp snapshot can still list an owned game whose later
creation-time/path query returns unavailable during exit. Missing identity does
not prove death or ownership. The shutdown guard now performs only fresh complete
inventory/identity reads for up to2seconds/40waits when the unresolved PID belonged
to a previously recorded game/loader. It sends no command, close or termination
while the row is unresolved. It proceeds only when a fresh complete inventory has
no such row or its full current identity exactly matches the recorded identity.

An unknown foreign PID or a known changed identity fails immediately. Persistent
unknown owned rows, empty/partial/unavailable inventories, PID reuse or a foreign
game appearing during the wait retain the shutdown barrier. Both pending and
settled observations are logged; PID membership never grants ownership. Existing
native close/termination handle checks remain unchanged.

Guardian recovery now checks the latest state after acquiring the session mutex:
a session that already completed is left unchanged. A genuine recovery remains
failed, retains the prior concrete reason, and adds a separate guardianRecovery
trigger/prior record in state/result. It never converts recovered failure into a
normal successful shutdown. Historical reports are not rewritten.

## Explicit initialized SE world before subject actions

Cell-only main-menu `coc` can produce a loaded actor/cell without an observed SKSE
newGame/postLoadGame event. Mods that enable their tasks on those events may then
return false for every call despite healthy transport and loaded geometry. A
native Bool result is factual admission data; its type alone does not prove readiness.

Optional platform-config `se_new_game_ui:true` selects the existing identified
stock main-menu NEW/confirmation path for SE. It requires an explicit SE target
and refuses a pinned-save fixture. With explicit scenario `startMode:"new-game"`,
omit `cell` to keep the natural starting scene. A cell-based subject can declare
its destination as before. Configuration/attempt pins own this startup choice; no mod name
chooses behavior. Default SE and VR configurations retain their original behavior.

The actual installed1.7.104 stock startmenu movie was inspected offline: its root
MenuHolder.Menu_mc, NEW index1, Main/MainConfirm states and StartNewGame delegate
match the identified UI adapter. At runtime the adapter verifies UI metadata,
unique enabled NEW entry, selected-entry identity and confirmation before invoking
the UI. No desktop coordinates, guessed key sequence, raw engine call or synthetic
SKSE message is used. After character creation/startup menus settle, SE additionally
requires the unique actual contiguous native newGame event. Menu/cell transitions
alone cannot pass this gate. The executor then verifies settled gameplay in the
observed starting cell or in the declared destination after a transfer. State
records `startMode`, `startupSelection`, the requested destination and the actual
scene separately.

## Confirmed process and owned save mapping

Before dispatching SKSE, the SE executor checks the exact owned MO2 boot,
instance and profile. The Bridge session must advertise protocol 1,
`launchOperationEvidence`, and guards for those three targets. After reserving
the operation, the executor brackets the final profile read with two Bridge
session reads, checks the live MO2 process identity and retains the checked
context with that operation. The same gate protects initial launches and
owned restarts in both editions. A predispatch refusal records `not-sent`
before restoration checks. The retained
loader receipt and a native direct Skyrim child inside that loader's lifetime
are required before DevBench attachment. The executor records one dispatch per
cold launch or declared restart slot. A lost reply can be reconciled through
the same Bridge boot's retained process and original terminal operation
records. An unavailable or ambiguous receipt leaves shutdown and restoration
deferred. An abandoned attempt uses a separate bounded readback during cleanup
to establish exact live or closed custody, without resuming scenario work.

An initial owned SE dispatch may instead produce a terminal Bridge busy
refusal before the loader starts. Recovery accepts this specific refusal
from Bridge 2.3.8 and 2.3.9. The predispatch target, original journal and
both live observations must agree on a single version and manager identity.
The two observations must also show the same build fingerprint, an idle
manager and the original retained operation. Recovery records
`bridge-refused-before-start` without dispatching SKSE again. A version
change or missing proof leaves this recovery path unavailable.

The inspected Bridge source is the local MO2 API Bridge 2.3.7 candidate,
commit `4822d6ea33648a249f84abadc86299ed4055688f` in
`Vhodnoylogin/MO2-ApI-Bridge`. Use this revision in a separate checkout and
run `python src/main/pack.py <external-output-directory>` from its root.
Record the produced archive's SHA-256 and keep the Bridge package outside
Autotest Git. Check the chosen MO2 instance's `/session` contract before
testing either edition. The v2.3.6 tag predates the required retained evidence. If a future
SE installation starts through an intermediate process, the current direct
parent proof will refuse it. The retained Bridge reply currently omits the
full chain through arbitrary non-SKSE intermediates.

After an owned SE restart, the executor confirms native `dataLoaded` and
Main Menu events before asking for the saved world. From the new process's
default DevBench save list it verifies a fresh, randomly named copy of the
pinned ESS in the disposable profile. The listing must read its header and
resolve the owned directory or the MO2 save alias. It then rechecks the
original ESS/SKSE pair and requests that name once through the same default
path. The route needs no ordinary Papyrus or scene probe before loading.
Native lifecycle and common world readiness remain mandatory before subsequent
subject actions. A blocking confirmation still requires the existing exact
dialog evidence. The probe is kept with the archived disposable profile.

## Required qualification

Polygon must independently select/pin the effective game/UI assets, enabled mod
composition, provider DLLs/configuration and exact fresh portable executor. The
offline movie inspection covers this stock layout only; a replacement movie must
meet the runtime identity contract and its own reviewed pins. Extracted game
assets and external inspection programs stay outside Git. The existing menu
recovery rules for unknown dialogs and late character creation remain in force.

One separately authorized bounded tool run must prove actual NEW selection,
native newGame initialization, settled declared world/actor and usable API admission
before the original subject is dispatched. Require true admissions where the probe
needs initialized task handling; true still is not async completion or rendered
geometry. Then prove normal owned shutdown, stopped healthy heartbeat, no guardian
takeover/forced-stop if claiming graceful exit, complete restoration, archived and
removed test profile, collected evidence and cumulative physical start accounting.
An ended/restored run with passed action checks but teardown failure remains failed.

Use a new immutable tool order/lease and frozen executor for any prospective
qualification. Preserve previous failed packets, pending subject identity and
unconsumed one-shot release. This candidate does not clear a hold, extend a lease,
grant a launch or restart old cycles. SE fresh startup and the shutdown change
have source/fresh-package coverage only until that actual qualification succeeds.
