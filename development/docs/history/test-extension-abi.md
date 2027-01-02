> Historical reference. For current commands see the [native guide](../native-actions.md).

# Mod-owned test extension ABI

ABI version 1 lets a mod repository own a JSON extension manifest and its
scenario. The operator selects the exact manifest bytes through the frozen
configuration. Autotest retains common startup, the owned game/profile,
phase and deadline handling, evidence collection and restoration.

This ABI imports no executable extension code. It dispatches these routes:

| Export kind | Route |
|---|---|
| `native-binding` | One exact entry also present in the operator's `nativeBindings` policy; normal native signature and owned-actor guards still apply. |
| `fixture-npc` | The existing owned fixture creator, with a request accepted by `fixture_actors.validate_request`. |
| `devbench-inspect` | A pinned provider's [read-only snapshot](test-extension-observations.md) through the owned DevBench endpoint. |

The manifest has `abiVersion`, `id`, `version`, `editions` and `exports`.
The export name selects an operation. Each scenario request must name the same
extension ID and version; it cannot select a script, native function or an
arbitrary tool outside the manifest. Declaring `se` or `vr` records supported
editions, rather than qualifying the installed provider or a game flow.

For a new mod-owned observer, start with the [plugin SDK guide](plugin-api.md).
For a direct registration example, see the [native player observation example](owned-snapshot-example.md).
For external file evidence, the
MorphBench companion in the MorphBench checkout (`development/src/test/game/plugins/semantic-companion/README.md`)
has its own request and receipt format. The operator runs it separately
and attaches the result to the test report.

## Load-order example

[The manifest](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/test-extension-load-order.manifest.json)
exports `mod-index` as the native `Game.GetModByName(String) -> Int` call and
declares the separate `spawn` fixture route. [The scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/test-extension-load-order.scenario.json)
uses only `mod-index`, after common startup into `QASmoke`. It checks the actual
typed return for `Skyrim.esm`; the expected base-game index is zero. It creates
no NPC and needs no subject mod.

Merge this native-session policy into a separate reviewed operator configuration,
retaining its required machine paths and explicit `game_edition`. The binding
entry is identical to the manifest's `mod-index.binding`:

```json
{
  "native_session": {
    "nativeBindings": {
      "schemaVersion": 1,
      "fixtureActorBases": [],
      "allowedRaceForms": [],
      "bindings": [
        {
          "id": "example.get-mod-by-name",
          "script": "Game",
          "function": "GetModByName",
          "scope": "global",
          "params": ["string"],
          "returnType": "int",
          "effect": "read",
          "actorSelf": false,
          "actorArgs": [],
          "raceArgs": [],
          "completion": "native-return"
        }
      ]
    }
  }
}
```

The empty actor-base allowlist intentionally leaves `spawn` unavailable in
this load-order example. An operator who selects a separate NPC test must
declare its exact disposable bases and fixture policy.

Copy the manifest to the external operator inputs, resolve its absolute path,
and hash the exact copied bytes. For example, in PowerShell:

```powershell
# Run from the extracted portable directory.
$inputs = Join-Path $env:LOCALAPPDATA 'Skyrim Autotest/example-inputs'
New-Item -ItemType Directory -Path $inputs -Force | Out-Null
$manifest = 'test-extension-load-order.manifest.json'
$extensionManifest = Join-Path $inputs $manifest
[IO.File]::Copy((Resolve-Path "skyrim_autotest/examples/$manifest").Path, $extensionManifest, $false)
(Get-FileHash -LiteralPath $extensionManifest -Algorithm SHA256).Hash.ToLowerInvariant()
```

Put that resolved path and printed digest into the same configuration:

```json
{
  "test_extensions": [
    {"path": "<resolved absolute manifest path>", "sha256": "<printed SHA-256>"}
  ]
}
```

Recompute the pin after any manifest edit. Keep the selected scenario and
provider/build pins with the attempt's ordinary provenance. Offline admission
can then be checked from the matching source or portable distribution:

```text
python -m skyrim_autotest --config <operator-config.json> config-check --scenario <test-extension-load-order.scenario.json>
```

For scenarios that use this ABI, `testExtensionPlan` lists each operation and
its step locations, manifest digest, effect and provider or binding identity.
The plan digest identifies the complete declaration. `liveAdmission: pending`
means the configured provider or binding still needs to be checked in the
running owned game before the declared actions can begin.

When selected exports share one provider DLL basename, they must pin the same
SHA-256. An operator who stages it under `SKSE/Plugins` must pin those same
bytes in `staged_plugins`. Configuration checking refuses either mismatch.
An already installed provider is checked against its pinned image during
owned gameplay admission.

### Pin native dependencies of an export

An export can include a `requiredModules` array of 1 to 16 images next to
its `kind`. Use it when an operation relies on an exact subject or dependency DLL. For example,
include this field in a native binding export and replace the placeholder
with the SHA-256 of the approved build:

```json
"requiredModules": [
  {"basename": "examplemod.dll", "sha256": "<64 lowercase hexadecimal digits>"}
]
```

Use a lowercase DLL basename with no directory and the exact lowercase
SHA-256. Each basename appears at most once in an export. Dependencies of
selected operations are admitted together, with up to 64 distinct basenames.
If two of those operations pin
the same basename, they must agree on the hash. A pin must also agree with
any selected inspect provider pin and any matching DLL declared for staging
under `SKSE/Plugins`. `config-check` reports a conflicting pin before launch.
It lists the selected requirements in `testExtensionPlan`.

The manifest declares a requirement. The operator supplies the approved
build through the test profile or `staged_plugins`. An installed DLL can be
used without a staging entry. After startup, admission locates the unique DLL
in the owned game and hashes the file named by its committed image mapping.
The proof records the loader path, mapping range and stable physical file
identity. The executor checks the selected operation’s requirements again
before and after its call and writes `requiredModuleImages` to the original
admission and step evidence. For an effect witness,
`verify-effect` checks those receipts against the frozen requirements and the
original admission. Papyrus signatures, inspect schemas, and test assertions
still provide their own evidence.

The example manifest and scenario are runnable inputs once that configuration
and the installed provider have been separately prepared and admitted. This
document does not authorize a launch or select a live platform.

## Requests, identity and evidence

A step uses `tool: "test-extension"` and exact arguments `extension`, `version`,
`operation` and `request`. A read-only inspect step with the `owned-snapshot-v2`
envelope can also request a [bounded sample series](test-extension-observations.md#bounded-sample-series).
The series can [await a declared state](test-extension-observations.md#wait-for-an-observed-state)
while preserving one scenario step and the original reads.
Native requests contain `args`, plus `self` only
when the frozen binding requires an actor self. Both actor self and each
declared actor argument use the exact object `{"fixtureTag":"EarlierTag"}`.
The tag must resolve to a previously witnessed owned creation; callers do not
supply raw runtime reference IDs or construct an ownership witness.

An ordinary owned load or restart ends the usable lifetime of earlier
extension fixtures. Create subsequent actors under fresh tags. Previous tags
stay reserved for the attempt. A persistence-aware restore has its own
identity remap and readback contract.

A `fixture-npc` request is the existing fixture request: `tag`, `base`,
`forwardGameUnits` and `rightGameUnits`, with only its existing documented
optional fields. The base must be in the frozen allowlist. Persistent creation
and save/load retain their separate opt-ins and identity/remap requirements.

Every extension step uses the regular scenario deadline and phase. No extension
step may use `poll:true`, including a native read. A native mutation requires
`observe:true` and a later asserted step. The scenario author must choose an
independent read that checks the effect on the intended object. The executor
can enforce the presence of a later assertion and verify its data, but cannot
deduce whether an arbitrary assertion proves the requested mechanic. Unknown outcomes retain the
existing refusal to replay. Fixture creation likewise uses the existing durable
once-only creation contract rather than a second spawn implementation.

The executor saves each used manifest as `test-extensions/<sha256>.json` in
the attempt directory. Step evidence includes that digest, the scenario digest,
run ID, edition, process identity, owned world generation and DevBench port. After common
startup, the executor checks native function metadata before subject actions.
Before the next extension call it refreshes admission if the world or port changed.
During admission or a call it refuses a changed process, world or port. A tool
reply from an earlier port remains in the journal if that port changes before
acceptance. Version 2 archive evidence correlates the original native requests
with the admission and receipts. This checks the recorded listener address,
process and provider identity across requests. Same-port listener replacement
between probes requires evidence from the provider's own session or epoch.

### Bind a mutation to an independent observation

For a disposable NPC, declare three adjacent `test-extension` steps in one
section. Take one baseline snapshot, invoke one operator-approved `native-return`
mutation with `observe:true`, then read the same export with the same arguments.
Create the fixture earlier in the section. The mutation needs one actor argument
or member target, using the same fixture tag as the readback.

Add this object as `args.effectWitness` on the last step:

```json
{
  "fixtureTag": "TestNpc",
  "referenceInput": "ref",
  "paths": {
    "reference": "actor.reference",
    "base": "actor.baseFormId",
    "runtimeHandle": "actor.handle",
    "value": "inventory.quantity"
  }
}
```

The same pinned `owned-snapshot-v2` inspect export must declare the reference
input and all four result paths. Omit this input from both scenario requests.
Autotest resolves the fixture and supplies the actor reference to both reads.
The provider returns observed native reference and base forms (strings or
integers), the integer runtime handle, and a scalar value. Game identity and
world generation stay fixed throughout these three steps. A different reference,
base, handle, or a changed source artifact stops verification. Invalid baseline
evidence stops execution before the mutation. The executor also rechecks the
mapped observation provider against the baseline and the original admission
before dispatching the mutation.

Assert `evidence.effectWitness.afterValue` for an expected final state or
`evidence.effectWitness.delta` for a numeric change. For example, an item count
check can require `result.inventory.quantity == 1` on the baseline and
`evidence.effectWitness.delta == -1` on readback. The readback can use
`sampling.until`, with its required convergence status assertion. Each sampled
reply must match the same native actor. The final accepted observation supplies
the recorded value.

The linked readback includes the original baseline and mutation receipt IDs,
files and SHA-256 pins, the actor incarnation, and both values. The mutation
receipt and its scoped `interactive-binding-invocation` journal row record
the request and response hashes of the typed Papyrus callback. Keep the
original tool rows and readback receipt. The joined evidence establishes an
ordered measurement on one actor. Item consumption, an effect's cause, and
uninterrupted state between samples require their own observations.

### Measure a timed operation at its source

The [timed actor alpha example](owned-snapshot-example.md#build-the-timed-actor-example)
ships source and a recipe for generating its test packet.

An extension can opt into `owned-producer-edges-v1` when its native provider
records actual apply and reset events. It uses the same baseline, mutation and
readback steps. The provider schedules and verifies the reset in its own engine
code, including rechecking the owned target before each write. The executor
sends one call and leaves scheduling to the provider. Keep the operation and
the native provider in the subject's repository.

Add the following object to `args.effectWitness` on the readback step:

```json
{
  "producerTiming": {
    "schemaVersion": 1,
    "nonceArgument": 1,
    "nonceInput": "operationNonce",
    "resultPath": "timing"
  }
}
```

The operator-approved `native-return` mutation must return Papyrus `Bool` and
pin the observation provider's exact DLL in `requiredModules`. Put `null` at
the declared zero-based `String` argument position in the scenario. Autotest
fills it with the durable mutation step receipt ID. `true` acknowledges the
request and leaves native completion to readback. A refusal or lost reply
ends the step without replay.

The `owned-snapshot-v2` provider must advertise
`producerTimingContract: "owned-producer-edges-v1"`. Give it the optional
`operationNonce` input with `^[0-9a-f]{32}$` as its string pattern and declare the
selected timing path as an `object` in `resultTypes`. Omit the timing input in
both scenario requests. Autotest injects the mutation ID into the readback
request. The normal inspect `requestNonce` still identifies each separate query.
The baseline can return an empty timing object. For bounded convergence,
declare the timing status path as a `string` and include an exact
`{"path":"timing.status","equals":"completed"}` rule in `sampling.until.assert`.
In this case the baseline should expose an idle status at that path.

The readback's completed `timing` object has this shape:

```json
{
  "schemaVersion": 1,
  "status": "completed",
  "operationNonce": "c468ebe1c2a841ddbd5a211f0d5b47c8",
  "actor": {"reference":"0xFF000D08","base":"0x000A2C91","runtimeHandle":124},
  "sessionId": "example-provider-session",
  "lifecycleEpoch": 1,
  "clock": "example-provider-monotonic-ns",
  "edges": [
    {"kind":"applied","sequence":41,"producerMonotonicNs":1000000000},
    {"kind":"reset","sequence":42,"producerMonotonicNs":1120000000}
  ]
}
```

Publish this receipt only after both writes complete and the provider records
their original timestamps. Use the same monotonic nanosecond clock, session
and epoch as the enclosing provider snapshots. The event sequence must be
strictly ordered. It is independent of the snapshot's sequence counter.
Autotest requires the baseline timestamp before apply and the final snapshot
at or after reset in the same admitted world and clock. It reports
`effectWitness.producerTiming.durationNs` in step evidence. Use a scenario
assertion on that value if the mechanic requires a particular range. The
original before/after value assertion remains required.

`verify-effect` recomputes duration from the original source events and binds
the receipt to the typed mutation, provider admission and actor incarnation.
Two snapshots alone cannot establish the exact write times or uninterrupted
actuation. Use separate evidence for the physical response, contacts or the
solver. Provider scheduling and window behavior need live qualification in
each supported edition.

Verify a finalized archive with the zero-based index of the readback step:

```powershell
python run.py verify-effect --run-directory 'D:\runs\20261123-120000-abc123' --index 3
```

Use `--section postSteps` for a triplet declared there. Keep the run state,
scenario, archived executor source, used manifests, step receipts and raw
journal. The command reconstructs the frozen plan, checks the actual callback
target and inspects every original snapshot in the series. It reconciles the
original world event stream across all three steps and preserves observed menu
and cell transitions. The command reports those events independently of the
measured effect. It exits with code 0 on a verified triplet or code 2 with a
refusal reason. When the original world guards are unavailable, the output
can still record that the measurements were corroborated.

For VR continuations with a retained probe object, also keep the probe
preparation checkpoint, native creation response, binding intent and original
guard envelopes. Autotest verifies these from the established world cursor
through the selected readback. An event gap, player cell change or load during
that interval invalidates the reference. The evidence records the actor under
test and the probe reference independently.

Assertions address the actual returned wrapper, such as `result.returned` in
the example. A native callback's typed return establishes that callback result.
The load-order example does not prove mod behavior, rendered state or gameplay
quality; a fixture receipt does not prove the NPC's later appearance or actions.
Live qualification still requires the exact provider composition, observed
native metadata, ownership/readback and normal collection/restoration for the
selected SE or VR flow.

This candidate uses ordinary executor scenarios. Polygon's semantic subject
order mapping and approval for installed providers remain separate integration
work. The operator's normal authority and admission rules still apply.
