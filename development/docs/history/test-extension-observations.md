> Historical reference. For current commands see the [native guide](../native-actions.md).

# Read-only DevBench exports

An external mod-test manifest can export an observation from a provider
registered under DevBench's `inspect` tool. The author selects allowed
arguments and types for the returned measurements. The operator pins the
manifest and the provider build in the usual attempt configuration. An
observation-only export needs no Papyrus `nativeBindings`.

This example is one entry under the manifest's `exports`. Replace the example
provider name, version, DLL and hash with the selected producer's values. Copy
its exact `inputSchema` from the `inspect` registry for the pinned build.

```json
{
  "read-status": {
    "kind": "devbench-inspect",
    "provider": "example_state",
    "providerVersion": "1.0.0",
    "providerModule": {
      "basename": "ExampleProvider.dll",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
    },
    "inputSchema": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "kind": {"const": "example_state"},
        "action": {"enum": ["snapshot", "capabilities"]},
        "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
        "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
      }
    },
    "inputs": [],
    "responseContract": "owned-snapshot-v2",
    "resultTypes": {"subject.active": "boolean", "subject.count": "integer"}
  }
}
```

Use the normal `test-extension` step with `operation: "read-status"` and
`request: {}`. Assertions see the native response under `result`, for example
`result.subject.count`. Include separate assertions about the behavior you
intend to test. The export's type checks establish the shape of the
measurement. Use [requireEvidence](scenarios.md) with tested availability
fields such as `result.render.available` when a valid native reply can leave
a domain unobserved. The scenario sets the expected observed value and units.

The exporter calls only `capabilities` and `snapshot`. It supplies the provider
key, action and native timeout. Callers can set only fields named in `inputs`.
The executor validates arguments before setup and again verifies the actual
wire request. The supported schema subset has closed objects, arrays, primitive
types, const, enum, oneOf, numeric and length bounds, plus the anchored
hexadecimal FormID and capture ID patterns. Other schema keywords are refused.

After common gameplay readiness, the executor requires a unique registration
with `readOnly:true` and an exact match for the pinned input schema. It checks
the version and the capabilities reply on the owned endpoint. It locates the
unique provider DLL in the owned process and hashes the stable physical file
named by its committed image mapping. The receipt records the loader path,
mapping range and backing file identity. Module proof alone does not identify
the code that registered an inspect key or attest executable memory bytes.
The current collector uses Windows x64 and local volumes. Opening the file
named by the mapping is a separate operation. A same-name replacement before
that open can escape detection. [GetMappedFileNameW](https://learn.microsoft.com/en-us/windows/win32/api/psapi/nf-psapi-getmappedfilenamew),
[GetFinalPathNameByHandleW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew).

Qualification archives retain the original evidence format for older runs.
The Native14 diagnostic keeps its separate loaded-path and absence checks.

Use a reviewed provider build. The executor compares the selected module
before and after reading capabilities, then rechecks the admitted extension
images before committing combined qualification. It also checks the exact
process, world generation and module around the snapshot and retains their
evidence with the step, scenario and manifest identity.

## Response contracts

All contracts require `ok:true` on an accepted reply. A response contract
versions the provider's wire reply inside extension ABI version 1.

- `owned-snapshot-v1` uses `schemaVersion:1`, exact `provider` and `providerVersion`,
  `readOnly:true`, and a `process` with `identityAvailable:true`, numeric
  `pid` and numeric `createdFileTime100ns`. Capabilities declare
  `actions` including `snapshot` and an integer `lifecycleEpoch`. Snapshots
  include `available:true`, the same epoch, and a `sample` with that epoch,
  a positive `sequence`, a positive `producerMonotonicNs`, a stable `clock`
  label and `phase:"skse_main_thread_task"`. Put mod-specific fields in the
  payload, with explicit availability and units when applicable.
- `owned-snapshot-v2` uses those same fields with `schemaVersion:2` and
  `contract:"owned-snapshot-v2"` on capability and snapshot replies. The closed
  schema declares `requestNonce` as shown above. Capabilities omit it. For each
  snapshot the executor provides a new 32-digit lowercase hexadecimal nonce.
  The provider requires it and echoes it in `sample.requestNonce` after sampling
  the game on its main thread. The executor checks the echo even on the first
  snapshot. The scenario's `inputs` leave this field to the executor. Use the
  [native example](owned-snapshot-example.md) for a new provider.
- `world-observer-v1` uses `schemaVersion:1`, the existing `world_observer` registration and
  `observerVersion`. Capabilities identify the provider session, phase and
  available domains. Snapshots retain that session token, `loadGeneration`,
  `sampleId`, `producerMonotonicNs`, phase, world space and engine units.
  The executor accepts the SE null frame and preserves the provider's
  physics and render availability fields. The generic read route excludes
  the `physics` request because that object can carry capture-start actions.

The sequence must increase for successive accepted samples from the same
process and provider. The producer clock cannot go backward and the time is
never compared with the host's wall clock. A World Observer sample, including
the first one, must match the latest ready `world_observer.lifecycle` event
for the same session in the current owned transition. A save load needs that
producer's successful load event. If the initial observation itself establishes
the producer epoch, the following world guard can witness that event. Missing
lifecycle evidence is an explicit refusal. A duplicate, invalid, unavailable
or late result does not pass. Extension steps never poll or replay. For
`owned-snapshot-v1` the first sample is matched to the advertised capability
epoch. That version has no per-invocation check for a cached first response.
With v2 the nonce correlates the reply with the current call. The provider
implementation remains responsible for copying fresh data on the game thread.

## Reporting refusals

An inspect provider or a typed Papyrus function can include `providerRefusal`
in a completed reply to report why it could not produce an observation.
This object has its own version, independent of the observation contract.

```json
{
  "status": "refused",
  "providerRefusal": {
    "schemaVersion": 1,
    "reasonCode": "observation-unavailable"
  }
}
```

Use that object in the JSON returned by the Papyrus function as a string.
For inspect, add `ok: false` and `provider` with the exact registered name
from the request's `kind`. The inspect route covers `snapshot`, including a
request with the default action. Return the diagnostic through the normal
reply path with no transport error. Keep any free-form explanation in the
original domain payload. The diagnostic object contains only `schemaVersion`
and `reasonCode`. The code starts with a lowercase ASCII letter and uses up
to 96 lowercase letters, digits and single hyphen or underscore separators.
Choose a stable category instead of identifiers or runtime values.

The run review records the provider's declaration and its original log line.
A refusal supplies no measurement, successful snapshot or mod verdict. The
executor keeps its existing world and provider checks, deadlines and retry
policy.

## World Observer geometry

Declare `refs` and `nodes` in `inputs` and use the exact schema of the
selected SE or VR build. A node selection uses an exact reference, node name
and optional `firstPerson:true`. Matching response rows must report the
requested reference, native handle and current generation. Node rows must also
match the node name and tree. Rows for one FormID in the snapshot must agree
on the runtime handle. The provider may report the reference even when its
scene tree is unloaded. Assert `loaded3D` or choose a node observation when
the test needs actual loaded geometry.

An earlier `fixture-npc` step can supply a reference dynamically. Put
`{"fixtureTag":"EarlierTag"}` in `refs` or in a node's `ref` field. The
executor resolves only a verified same-run disposable fixture and rejects
an observation from a different native incarnation. For example:

```json
{
  "refs": [{"fixtureTag":"EarlierTag"}],
  "nodes": [{"ref":{"fixtureTag":"EarlierTag"},"name":"NPC Root [Root]"}]
}
```

Choose result paths such as `refs.0.position` or
`nodes.0.world.translation` with type `number[]`. Reference and node samples
describe the copied engine state. A test needs separate evidence for pixels,
physics contacts or other domains outside that snapshot.

The executor validates the provider-owned scene fields even if the export does
not select them in `resultTypes`. Positions, angles and bound centers contain
exactly three finite numbers. Each available scene/node transform has a
three-number translation, nine-number row-major rotation and finite scale.
Zero and negative scales remain observable and callers can require a
positive scale when their geometry operation needs it. Node world and local
transforms, nonnegative world-bound radius and a
boolean `sceneCollisionObjectPresent` are required. Numeric booleans, empty
vectors and partially described transforms are refused; primitive `number[]`
alone does not establish valid geometry. This admits a zero bound radius and a
false collision-object flag. It does not impose orthonormality or infer a
collision shape, reach, contact, clear path or rendered visibility.

Reference `loaded3D`, `deleted` and `disabled` flags must be actual booleans.
A readable reference with unloaded 3D remains supported: `loaded3D:false` has
`sceneTransform:null`, while its reference position/angles/scale remain typed.
A scenario that needs loaded geometry must assert it or request an available
node. These core fields were already emitted by the original Observer0.1.0
source; newer sampled `rootIdentity` tokens remain optional for older VR builds.
When supplied, their loaded/null token and tree must agree with the sampled row.
Rows with the same reference and tree within one reply must agree on any
observed root token. The first-person tree has its own token scope.
Physics/render availability and asynchronous phase information remain unchanged.

In a VR mobility probe that transfers to its grip cell, the executor captures
the Observer's native lifecycle and sample cursor before the transfer. The
destination must have a fresh native cell-loaded event, ready gameplay and
the original bounded process and Observer session. This cell transfer
advances the executor's world generation and keeps the Observer's native load
epoch. An actual owned save load requires a successful native load event
and a new Observer epoch.

## Prerequisites for an existing inspect handler

When an existing scenario calls a mod's `inspect` kind directly, the operator
can declare `inspect_dependencies` in the attempt configuration. Use the same
kind as the raw step and pin the exact `inputSchema` JSON from `inspect`
`kind:extensions`. Hash its UTF-8 encoding with sorted keys, compact separators,
and non-ASCII characters preserved. A selected scenario must use each declared
kind. If the scenario uses the same registered kind through an ABI export,
both declarations must pin the same schema. A scenario with
`requireEngineHit:true` uses the same DevBench DLL hash
for the event witness and all declared inspect dependencies.

For each kind, provide the `inputSchemaSha256`, a `modules` object from DLL
basename to SHA-256 (including `DevBench.dll`), and a `probe` with literal
`args` and an `equals` object from result field path to expected JSON scalar.
The executor supplies `kind` itself. Use a reviewed read-only probe whose
fields can be verified before any subject-specific preparation. For instance,
an available actor reader may report a valid provider session before the
requested actor has accumulated mod state.

The executor checks the registry, module pins and probe after common gameplay
readiness and before any scenario steps. The registry entry must explicitly
declare `readOnly:true`. At that point it also checks each planned request to
the pinned provider whose arguments are already available, including references
to the run ID. A request using the future `probeObject` is checked with the
actual value at dispatch. A mismatch reports the section and zero-based step
index. The admission is scoped to the exact process, endpoint,
owned world generation and configuration. A new game process or a completed
owned world transition requires new admission. Each declared raw read checks
its arguments against the schema and verifies the native world event stream
before and after the request. Preserve the original registry, probe and read
responses in the journal along with the step receipts.

`verify-load --index <load-step> --readback-index <inspect-step>` checks a
later literally declared read in that load's world. It verifies registry
registration, the configured DLL images, probe fields and the accepted
response. DevBench's raw registry does not identify the DLL that registered a
given entry. Use the versioned observation export above for producer nonce,
native lifecycle epoch and clock evidence.

## Bounded sample series

For a read-only `devbench-inspect` export using `owned-snapshot-v2`, put
`"sampling":{"samples":8,"intervalSeconds":0.5}` in the step's `args`.
Select 2 through 64 samples, a 0.2 through 5 second interval and an explicit step
timeout that covers their schedule and the provider's minimum timeout. The
extension checks the owned world across each independent request and admits the
expected process, provider, sample sequence, monotonic time and nonce. Missed
slots or unusable samples stop the series. There is no catch-up burst or replay.

Assertions for successful series can address `result.count`, `result.complete`
and `result.samples.0.result`. The sampled result and provenance stay together
in each row. `producerSpanNs` and `maximumProducerGapNs` measure the sample
times. Each row also retains the host request and receive times. The manifest's
typed fields apply to each raw result. A stopped series writes a partial JSON
artifact when storage is available. Accepted rows are also recorded in the
durable run log and can be joined to raw replies using their request nonces.

For an export with `requiredModules`, the executor checks the admitted images
before each request and again before accepting the sample. The sample and its
journal marker retain `requiredModuleImagesSha256`, the digest of that image
set at both checks. A missing or changed image stops the series and preserves
previously accepted samples in the partial artifact. These paired checks
observe image identities at their boundaries only.

This feature is used by the [SE player locomotion observer](se-locomotion.md).

## Wait for an observed state

Add `until` to a bounded series to stop at the first group of consecutive
samples that satisfy the declared comparisons. The host keeps one step receipt
and the original read-only inspect operation. The following sampling object
requires the export to declare an integer `actor.handle` and numeric
`nutrition.reserve`.

```json
{
  "samples": 8,
  "intervalSeconds": 0.5,
  "until": {
    "identityPaths": ["actor.handle"],
    "assert": [
      {"path": "nutrition.reserve", "min": 0.00475},
      {"path": "nutrition.reserve", "max": 0.00478}
    ],
    "consecutiveSamples": 2
  }
}
```

Include `{"path":"result.convergence.status","equals":"matched"}` in the
step's outer `assert` array. Keep `timeout` large enough for the full schedule.
Comparisons use literal scalar or typed array `equals`, numeric `min` and
`max`, or `exists:true` on a declared non-null manifest path. Select identity
paths such as FormID and runtime handle that identify the native object for
each sample. Use an empty identity list for
world-scoped values. Assert the expected initial identity from the provider
reply when it is known, including through `result.samples.0.result`.

`matched` means the last accepted sample completed the required group.
`exhausted` means the declared number of valid samples ran out before that
happened. The mandatory status assertion then fails, and the step receipt
retains the sampled responses. A transport error, unavailable typed field, or
change of identity stops observation and leaves `unavailable` in the partial
artifact when storage is available. Each accepted row binds the comparison,
provider nonce and monotonic host request, response and acceptance times to the
original sample. The provider's monotonic clock stays in a separate field.

For an item-use scenario, observe the inventory count for the intended actor
and FormID before the mutation, run the mutation once, then observe count again.
Use a separate read-only series for the resulting effect. Those observations
address the item count and the sampled effect. A native consumption event, if
required by the mod test, needs its own witness. Consecutive matching samples
establish a sampled condition and do not measure the engine's exact response
time or continuous state between observations.

## Polling from a Polygon subject plan

For an operation mapped to a pinned `owned-snapshot-v2` extension, the
operator can add the following `subjectSampling` object to the mapping's arguments.
The subject order retains its existing `poll:true`, timeout and assertions.

```json
{
  "samples": 8,
  "intervalSeconds": 0.5,
  "identityPaths": {"actor.form": "targetFormId"}
}
```

Each identity entry binds a typed response path to a string or integer field
in the frozen extension request. Every accepted sample, including the first,
must report that exact identity. The mapped assertions use the usual
`result.<provider-path>` form. Autotest waits for all assertions to match one
sample in the same owned world and preserves one step receipt with the original
series. `verify-snapshot-series` replays the comparisons and identity checks
from those original samples. The schedule must fit the subject timeout.

The manifest must declare each identity and comparison field. Missing fields,
unsupported comparisons and mutation routes fail preparation. A nonpolling
mapped read uses one snapshot and still requires every declared identity to
match the request. The returned evidence retains the matched identities. The
operator pins the mapping and provider for each test profile and verifies
runtime delivery separately.

## Per-sample identity and phase

`witness` applies to each accepted sample in a fixed or converging series.
Declare the provider's precise identity and observation fields in the
export's `resultTypes`. Each `identityPaths` entry must be a typed integer
or string, present and unchanged from the first accepted sample. Each
`requireEvidence` entry must satisfy one of the typed comparisons above
condition in the raw provider reply. Either list can be empty when the
other list defines the required evidence.

For a provider that reports `actor.handle` as an integer, `actor.form`
as a string and `scene.phase` as a string, a `sampling` declaration can use:

```json
{
  "samples": 4,
  "intervalSeconds": 0.5,
  "witness": {
    "identityPaths": ["actor.form", "actor.handle"],
    "requireEvidence": [{"path": "scene.phase", "equals": "post_scene_update"}]
  }
}
```

The phase name is an example. Use the producer's documented phase in the
measurement payload. For a known initial actor, also require its expected
FormID or handle. The executor copies the observed identity and prerequisite
values into each accepted sample and its original journal marker. A missing
prerequisite or changed identity stops collection with `evidence_unavailable`
and preserves accepted samples in the partial artifact. An ordinary subject
assertion still evaluates the behavior after successful collection.

The phase and identity are scoped to this observation provider's reply.
To compare different producers, establish their actor mapping, their clock
relationship and the relevant collection phases independently. An executor
world generation or a numerically identical local epoch is insufficient to
bind a native solver token to an actor or to align two phase measurements.

## Verify a retained standalone series

Use `verify-snapshot-series` on a finalized archive and the declared
zero-based step index. The command replays the standalone v2 read series
from the frozen scenario, manifest, admission, and original journal and step
receipt. It checks accepted samples against the scoped native responses and
recomputes the sample witness and convergence when declared.

```powershell
python run.py verify-snapshot-series --run-directory 'D:\runs\20261124-120000-abcdef' --index 2
```

Use `--section postSteps` for a series after a VR probe. For series inside a
declared mutation and readback witness, run `verify-effect` on the original
triplet. Archive replay qualifies that retained observation and its declared
scope. Live gameplay, mechanism outcomes and comparison of two different
provider clocks require their own evidence.
