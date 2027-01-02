> Historical reference. For current commands see the [native guide](../native-actions.md).

# Paired fixture photography in Skyrim SE

The SE candidate measures a flat projection on the game thread and uses
DevBench's existing `engine` free camera. The optional
`photography.seReadback` policy enables semantic fixture operations with these
providers. The old top-level `photography_readback` tool remains VR-only.
Ordinary DevBench capture has its own capture path.

## Build and pin the providers

The standalone `AutotestSEPhotographyObserver.dll` supports the exact
Skyrim SE 1.7.104.0 runtime and uses the public DevBench extension interface.
Use the [pinned DevBench 1.36 SDK receipt](devbench-136-arraydecode.md) and the
[standalone observer build pattern](owned-snapshot-example.md#acquire-the-sdk-and-build)
from a disposable external SDK checkout. Use `AutotestSEPhotographyObserver`
as the target. Keep `native/observation/DevBenchHost.h` alongside the other
shared headers. Use `native/photography/SEPhotographyObserver.cpp` as the owned
source. Keep `SKSETaskThread.h`, `SEGameWindow.h`, `SEObserver.h`, `SECameraBasis.h`
and `SELookGeometry.h` in `native/observation` next to
the `native/photography` directory. Build the native test with `tests/native/se_photography_observer.cpp`
and the same SDK companion and include directories. Keep the downloaded SDK,
runtime libraries, binaries and generated configuration outside Git.

For a photo order, use the [strict DevBench capture build and Open Shaders
candidate](photography-se-capture.md). Frame-only orders can use the pinned
camera and World Observer composition without an image capture provider.

Use an SE World Observer build that returns `rootIdentity.sampledRootToken`
for third-person references and nodes. The 0.3.1 SE candidate in
[the internal provider](https://github.com/Vhodnoylogin/Skyrim-Autotest/tree/947010578cdd527e57bc255ee949c67b12e5ebd9/development/plugins/world-observer) has that source contract
from revision `84a1c4e016534171e29abbd7e89385304b1cb692`.
Record the exact built file hash. Source support and the earlier SE observation
qualification cover different builds. Pin this new composition independently.

In the reviewed SE operator configuration set `distanceGameUnits` and
`maximumPhotos` under `photography`. Set `captureProvider` when the order
captures an original. Add `seReadback` with these fields:

| Field | Value |
| --- | --- |
| `readbackSha256` | SHA-256 of the separate `AutotestSEPhotographyObserver.dll`. |
| `devbenchSha256` | SHA-256 of the selected loaded `DevBench.dll`. |
| `observer` | [Exact World Observer export](test-extension-observations.md#response-contracts), with its `providerModule`, exact registry `inputSchema`, the `refs` and `nodes` inputs, and `resultTypes` such as `{"refs":"array","nodes":"array"}`. |
| `pose` | `bones` with the explicit third-person node names for the subject skeleton, plus `translationTolerance` in engine units, `rotationTolerance` per dimensionless matrix element, and `scaleTolerance`. |
| `capture` | Required for original PNG capture. Provide the producer DLL `basename`, its `sha256`, and `descriptorSha256` of the exact selected `capture {"kind":"extensions"}` descriptor. Use the same provider key as `captureProvider`. |
| `regionProjection` | Set to `bone-segment-aabb/1` with the pinned observer 1.1.0 DLL. The executor checks the versioned schema and advertised capability during admission. Omit this field when using the legacy observer 1.0.0. |

Hash descriptors as UTF-8 JSON with sorted keys, compact separators and
non-ASCII characters preserved. Stage external binaries through the existing
owned profile snapshot and restoration flow. `config-check` validates the
policy and order shape without loading a plugin. A later game run checks the
actual unique registrations and pinned DLLs after common gameplay readiness
and before the first fixture operation. A capture provider's descriptor and
module pin establish its selection. The runtime capture receipt is required
for its actual original image and UI exclusion.

## Frame, capture and restore

An order may use the existing semantic fixture steps. After camera acquisition,
the executor measures the actor's enclosing bound and the flat `NiCamera`
matrix, viewport and frustum. It checks the applied camera transform and fixed
comparison framing. Its original projection and pose stay fixed throughout the
comparison group. The game camera restore checks the original world, backend,
point of view, state ID and UI state.

After a verified restore, a later frame may acquire the SE camera in the same
admitted world. It records the current normal camera and UI as the return state
for that interval. Reusing a comparison group retains its original camera,
lighting and pose baseline. Each successful restore is recorded in
`photography.json` under `cameraRestorations`. A restore with an uncertain
result prevents further photography in that session.

To frame or photograph the existing player, supply
`"actor":{"reference":"0x00000014","base":"0x00000007"}` if the observed
base is `0x00000007`. The executor verifies the actual base and retains the
same native handle and world generation. This also works for the readback
operations. The fixture mutation operations require a created NPC tag.

Choose the bones and tolerances appropriate to the actual claim. For a body
comparison include relevant limb and trunk nodes in addition to the root.
Before and after a capture, the executor requests them together from the pinned
World Observer, with the same actor handle, world epoch and sampled skeleton
root. It checks pose against the original baseline. Retained metadata records
both samples and the original image hash. These measurements bracket capture.

### Frame a segment of the skeleton

For a close-up, use `targetRegion: "bone-segment"` in the existing
`frame_fixture_actor` framing and add a `region` object. Put both exact
third-person bone names in the operator's pose policy. An example left calf
region for a full-resolution 1920×1080 comparison is:

```json
{
  "bones": ["NPC L Calf [LClf]", "NPC L Foot [Lft ]"],
  "paddingGameUnits": 7,
  "distanceGameUnits": 60,
  "imageWidthPixels": 1920,
  "imageHeightPixels": 1080,
  "minimumAnchorSpanPixels": 400,
  "maximumAnchorDriftPixels": 0.5
}
```

The actor's third-person anchors determine the aim point. A single native
camera sample projects those anchors and the eight corners of their padded
world-axis bounds. The executor checks the full viewport, requested margins,
forward depth, and minimum projected anchor separation. Each paired image
uses the comparison group's original camera command, raster and projection
baseline. The projected points also have to match immediately before and
after capture within the declared pixel tolerance. The untouched PNG must
have the exact declared raster dimensions.

Choose padding and distance for the subject's actual scale and orientation.
The measured envelope is based on bone anchors. In-game qualification must
also establish visibility, align the native projection to the original
renderer pixels and confirm the same capture, lighting and pose evidence.
Render synchronization and equivalence of the engine projection to the capture
viewport need separate game evidence.

To observe naturally occurring keyed morphs, request for example
`"configuration":{"morphKey":"ExactKey","morphs":["Exact Morph"]}`.
The capture retains both actual reads and refuses a change across that capture.
Use `expectedMorphs` only when the scenario has a stated expectation. Evaluation
of the morph model and visual appearance remains with the scenario's owner.

Before treating an SE composition as usable, qualify the exact provider set and
original PNG through Polygon. Verify the projection, relevant named limb nodes,
capture resolution without scaling, visible content without HUD, and camera and
environment restoration. Current checks use the native build and synthetic
provider responses. They establish neither the live composition nor the
registration or rendering in the actual game.
