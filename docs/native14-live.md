# Owned native14 reads and controlled qualification

The optional executor-local `native14` step combines typed observations with the
existing owned game session. It is a candidate for controlled qualification, not
evidence that a particular DevBench/VRIK/Body Slots combination has run in game.
The offline file validator remains independent; see [native14](native14.md).

## Operator policy and expected modules

Add `native14_live` to an external VR executor configuration:

```json
{
  "native14_live": {
    "maxAgeMicros": 2000000,
    "pollIntervalMs": 50,
    "modules": [
      {"path": "C:/ActualDeployment/devbench.dll", "sha256": "REPLACE_WITH_EXACT_SHA256"},
      {"path": "C:/ActualDeployment/VRIK.dll", "sha256": "REPLACE_WITH_EXACT_SHA256"},
      {"path": "C:/ActualDeployment/BodySlots.dll", "sha256": "REPLACE_WITH_EXACT_SHA256"}
    ],
    "absentModules": []
  }
}
```

Replace the example paths with the exact paths the Windows loader is expected
to report for the owned game. For MO2 those paths may refer to the virtual
`Data` directory. Each SHA-256 pins the physical DLL identified by the
process's image mapping. Configuration can be checked before staged targets
exist. To qualify legacy absence, omit the BodySlots pin and explicitly declare
`absentModules:["BodySlots.dll"]`.
Do not change installation or policy during a run.

From the exact candidate's source directory, an optional offline combined check is:

```text
python -B -m skyrim_autotest --config EXTERNAL_CONFIG.json config-check --scenario EXTERNAL_SCENARIO.json
```

It checks syntax, VR target, required observation policy and reserved restarts
without recovery/setup/launch. Native14 steps/postSteps without a valid VR policy
are also refused by the runner before recovery or setup. If a selected Native14
step requires a DLL to be absent, the same planning check refuses a staged
`SKSE/Plugins` DLL or an active provider that requires that basename. The actual
loaded module inventory still belongs to runtime qualification.

The reader checks the complete loader inventory, required paths, and absent
basenames together with the mapped file identities. It repeats the checks
after the native frame and retains both samples in `moduleEvidence` version 2.
Each pinned image records the actual loader path, mapping range, physical
backing path, file identity and SHA-256. The read requires the same pinned
images in both samples. An unrelated DLL may appear between the samples.
Sampled absence and identity apply to the observation points. The window
between them and executable memory are outside the evidence. Historical
results retain their original module evidence. The raw Native14 publisher
schema and `validate-native14` are independent of this executor evidence.
File and endpoint checks can take time. Use settled boundaries outside
time-sensitive motion and callback checks.

For a provider that explicitly declares Windows QueryPerformanceCounter
timestamps, use `native.qpc_ticks()` and `native.qpc_frequency()` for
executor-side brackets. Keep integer ticks and compare frequencies before
joining. Python deadlines and driver lease milliseconds retain their own
clocks. An archived wall time, driver tick or Python monotonic timestamp
cannot supply a missing QPC boundary.

## Scenario reads

The request contains measurement aliases, with optional immutable evidence tags
and a named baseline. For example, these generic sequential technical checks can
run after the mandatory common gameplay bootstrap:

```json
{
  "schemaVersion": 1,
  "steps": [
    {
      "name": "Read the qualified owned producer",
      "tool": "native14",
      "args": {
        "tag": "before",
        "select": {"placementSource": "frame.placementRead.source", "enabled": "frame.holstersEnabled"}
      },
      "assert": [{"path": "available", "equals": true}]
    },
    {
      "name": "Require another complete native frame",
      "tool": "native14",
      "args": {
        "tag": "after",
        "baseline": "before",
        "transition": "same-context",
        "haptics": true,
        "select": {"placementSource": "frame.placementRead.source"}
      },
      "assert": [{"path": "available", "equals": true}]
    }
  ]
}
```

This example checks the observation path, not mod correctness or a positive
haptic request. Declare fixture/cell, factual testing boundary, collection and
expected subject observations separately in the actual operator/origin plan.
Game startup and world loading belong to the common executor, never these steps.

`transition` is `same-context` by default. An explicit `new-load` requires a named
baseline, a new producer load generation and advancing frame serial. The
executor also checks the chain of acknowledged owned save loads from the
baseline through the current gameplay-ready world. Producer generations and
executor generations have independent counts. `new-body` requires the same
executor world and producer load, a new body generation and a nonbackward frame.
Both compare with the stream cursor and the named baseline.
The result includes the guarded world checkpoints and the verified load records.
These two signals tie the observation to a proved load interval. The exact
producer publication event within that interval remains unobserved.

Known pending responses and valid duplicate frames can be sampled again within
the original deadline. After a verified owned load, a valid nonbackward frame
from the previous producer load can also be polled until the new frame arrives.
Errors, malformed or unavailable outcomes and unexpected context changes stop
the observation.
Every response remains logged; no tag/cursor is committed before all guards and
selected measurements succeed. The age bound includes a conservative host-time
allowance for the read and subsequent checks, not only producer age at copy time.

Polling a plain selector read is allowed. Polling cannot create tags, request a
named transition or consume a haptic interval. Complete raw responses remain in
the normal logs; the returned `observations` contain only mask-checked values.
The owner/game bootstrap, native endpoint/process and world epoch are checked
before/after. There is no command to attach this reader to another runner's game.
The original request records the owned DevBench port. The cursor and named tags
can be reused only through that listener. An explicit `new-load` on the same
listener can still use its prior named baseline.

## Project admission, restoration and actual readiness

In the Skyrim-Polygon project use the existing shared root and its independently
reviewed candidate qualification path. The operator prepares a NEW bounded plan;
never edit an already frozen packet or copy an old launch allowance:

```text
python PATH_TO_DASHBOARD/polygon.py --root SAME_SESSION_ROOT qualification-register NEW_REQUEST.json
python PATH_TO_DASHBOARD/polygon.py --root SAME_SESSION_ROOT qualification-check NEW_ID
python PATH_TO_DASHBOARD/polygon.py --root SAME_SESSION_ROOT qualification-run NEW_ID
python PATH_TO_DASHBOARD/polygon.py --root SAME_SESSION_ROOT qualification-collect NEW_ID
```

These are future operator commands, not authorization. Admission needs actual
human scope, independently reviewed launch accounting, an exact frozen candidate,
profile/fixture/inputs and the same shared session/installation barriers. Existing
holds require their established clearance path. A second root or direct standalone
`run` command must not bypass that admission. Standard subject tests remain the
origin's scenarios/analysis, operated through the agreed session owner.

On interruption the operator uses `qualification-recover NEW_ID` after proving
its worker dead, then collects. Review successful result, actual launch count,
native completion, `restored:true`, restore errors, archived/removed copied
profile, source selection, inputs and original saves/settings before an explicit
`qualification-release NEW_ID TECHNICAL_REVIEW.json`. The Dashboard's current
docs/tool-qualification.md is authoritative for exact request/review fields.
Do not invoke ordinary queue dispatch, release old batches or clear uncertainty
automatically. Outside that project the executor's documented bounded run/recover
owns its session; that standalone path is not a project workaround.

Source/offline tests support readiness to attempt controlled qualification. Live
qualification must still show exact modules/endpoint, complete advancing frames,
owned load/body invalidation, intended physical input/readback and restoration.
Scene-graph state and native haptic requests do not prove pixels, hardware pulse
delivery or equipment transactions. This reader creates no order, installs no
subject DLL and leaves all prior platform pins untouched.
