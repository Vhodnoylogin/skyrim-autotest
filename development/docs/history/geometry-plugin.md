> Historical reference. For current commands see the [native guide](../native-actions.md).

# Geometry for Skyrim Autotest

Geometry is an optional SKSE observer for SE and VR. It reads the selected
actor's attached meshes and skin binding on demand. You can request Havok
shapes in the same game-thread callback. The base observer installs no render
hooks. The separately built graphics diagnostic remains experimental.

## Connect a test profile

1. Follow [the core installation guide](nexus.md). Choose your edition and
   **Geometry** in the optional **Skyrim Autotest Physics** installer.
   On a shared stand acquire one Dashboard turn before opening MO2.
2. Install the ZIP as its **own mod**. Enable it in the test profile. Expect
   `SKSE/Plugins/AutotestGeometry.dll` and exactly one
   `SKSE/AutotestPlugins/autotest.geometry.<edition>.json`. Use one version
   per profile. The optional integrated Havok read requires no extra DLL.
3. Close MO2 and release any installation ticket after restoration. Reconnect
   Autotest to the profile to record the manifest and physical VFS winner.
   For a hand-written config include the enabled folder name in `required_mods`.
   A developer using the SDK's temporary `config-fragment.json` instead must
   keep the installed copy disabled. Never stage two copies.
4. Prepare one of the steps below in an existing scenario with a loaded
   actor. Run `python -I -B -X utf8 .\run.py --config <config.json> config-check --scenario <scenario.json>`
   before a managed run. Autotest uses Dashboard automatically if installed.
   To remove the observer disable its mod between sessions and reconnect.

## Select geometry in two steps

Inventory first. This example uses player form 20 (hex 14). For an NPC, supply
the loaded **reference** ID for this load order. Keep the version equal to
the selected manifest.

```json
{
  "name": "List attached meshes",
  "tool": "test-extension",
  "timeout": 20,
  "args": {
    "extension": "autotest.geometry",
    "version": "1.1.4",
    "operation": "sample",
    "request": {"targetFormId": 20}
  },
  "assert": [
    {"path": "result.actor.form", "equals": 20},
    {"path": "result.geometry.status", "equals": "inventory"},
    {"path": "result.truncated", "equals": false}
  ]
}
```

Read `result.geometry.matches` in the step artifact. Replace the example
`name` with one unique skinned shape from that inventory and choose valid
runtime indices. If several names match, add its exact `path`. Save the
updated scenario and validate again. The following assertions require a
complete pose and synchronized Havok data. Drop the Havok request and its
assertion for a mesh-only test.

```json
{
  "name": "Sample three vertices and the rigid pose",
  "tool": "test-extension",
  "timeout": 20,
  "args": {
    "extension": "autotest.geometry",
    "version": "1.1.4",
    "operation": "sample",
    "request": {
      "targetFormId": 20,
      "selection": {
        "name": "ExampleShape",
        "indices": [0, 1, 2],
        "nodes": ["NPC L Hand [LHnd]"],
        "topology": true,
        "includeHavok": true
      }
    }
  },
  "assert": [
    {"path": "result.truncated", "equals": false},
    {"path": "result.geometry.status", "equals": "available"},
    {"path": "result.geometry.window.consistent", "equals": true},
    {"path": "result.geometry.skinStatus", "equals": "available"},
    {"path": "result.geometry.vertexStatus", "equals": "available"},
    {"path": "result.geometry.vertexSamples", "equals": 3},
    {"path": "result.geometry.topologyStatus", "equals": "available"},
    {"path": "result.geometry.sameFrameHavok", "equals": true}
  ]
}
```

| Selection field | Contract |
| --- | --- |
| `perspective` | Defaults to `third-person`. `first-person` requires the player's distinct loaded root and excludes `includeHavok`. Check `geometry.perspective` for the selected stream. |
| `name`, `contains`, `path` | Case-sensitive equality, substring and exact child route. All supplied filters must match one shape. The root is `0`. A route like `0.4.2` can change after a reload or outfit change. |
| `indices` | Up to 128 distinct integers in request order, each 0–65534 and below the global runtime vertex count. Requires a filter. |
| `nodes` | Up to 32 distinct exact names. Results include the path, local transform, world transform and parent if present. Verify uniqueness and presence before use. |
| `topology` | Optional triangle fingerprints. Requires a filter. Omit for repeated pose-only reads. |
| `includeHavok` | Optional shared [Havok](physics-plugins.md#havok) read. Off by default. |

The traversal accepts up to 4096 objects, depth 96, 128 shape matches and
64 matching node rows. A truncated search cannot establish uniqueness.
Check `status` and individual channel statuses. An available shape may lack
a CPU stream. Reasons include a busy renderer, dynamic geometry, conflicting
counts, ambiguous names, changed bindings and missing buffers. Retry only
transient cases. Check these fields even when transport succeeded.

## Interpret a sample

1. Check the run, edition, module SHA-256, manifest SHA-256 and step in
   `evidence`. In `result` match the process ID and creation time,
   `lifecycleEpoch`, actor form, runtime handle, cell and requested perspective.
   Use `sample.sequence` and `sample.requestNonce` for fresh reads. Repeat
   inventory after changes in equipment, cell, root or geometry.
2. For a synchronized comparison require `geometry.window.consistent`, a
   non-null `producerFrame` equal to both frame boundaries, and no truncation.
   The time interval uses the process steady clock in nanoseconds. The
   endpoints check renderer frame and actor knock state. Motion within the
   interval remains possible. An available inventory alone has no vertex data.
3. For Havok require `bodyStatus=available`, `geometry.sameFrameHavok` and
   a consistent `result.poseWindow` inside the geometry window. Check knock
   states, body UIDs and `cell_world` membership before comparing body poses.
   A renderer counter cannot identify a solver substep or validate contacts
   collected in a different callback window.

### Vertices and indices

`geometry.matches[0].countSource` distinguishes inline `BSTriShape` counts
from the fallback to `NiSkinPartition`. A skinned shape can have both inline
counts zero. A complete stream has at most 64 partitions, 65535 global vertices
and 65535 triangles. A section with zero vertices, triangles, bones and
strips retains its partition index. It contributes no faces or vertex data.
Its selected local rows are all -1. At least one section must have an indexed
triangle list. Dynamic shapes and absent CPU buffers cannot supply this read. A request can still return the scene pose when vertex data is unavailable.

`vertices[].cpuPosition` comes from the attached, pre-skin CPU buffer.
Runtime morphs or other edits may already be present. Skinned rows retain
the packed half-float weight bits, decoded weights and four byte-sized bone
indices. Each partition reports `boneMap` and `selectedLocalRows` in request
order. A value of −1 means no explicit local row was found. This is not an
identity mapping. Check `vertexMapPresent`.

The optional `topology.directFNV64` treats triangle indices as global.
`mappedFNV64` applies the partition vertex map where present. An invalid
interpretation yields null. Both use the CLAW winding-preserving convention.
Rotate each triangle cyclically to put its smallest index first, sort the
triples, then feed each unsigned 16-bit index in little-endian order to
FNV-1a 64. Triangle order and cyclic rotation do not matter. Winding matters.
Compare the exact installed NIF, shape, counts, order, weights, indices,
bind matrices and fingerprints in the consuming mod. `nifCorrespondence`
remains `unverified` in the general observer.

### Skin, pose and cache

The `bones` array preserves the original `NiSkinData` slot indices, up to 256.
`skinToBone` and `rootParentToSkin` are binding data. Each valid `world` is
the live `NiSkinInstance.boneWorldTransforms` value with a retained bone node.
The observer reports a separate `nodeWorld` if the scene node differs or
the transform slot is absent. `transformCount` counts usable transforms.

With `skinStatus=partial`, `missingBoneNodes` lists absent nodes and
`missingBoneWorldTransforms` lists null transform pointers. These lists can
overlap. A non-null pointer without a node has no confirmed owner. Its
`world` and `skinToWorldRows` stay null. Never compact the bone array, infer
a missing transform from a name or replace it with a cached matrix.

`skinToWorldRows` contains three rows of four values. Rotation acts on a
column vector, scale is included in the linear part and translation is last.
The observer composes `world * skinToBone` in game units. For skinned
vertices the prediction assumes the packed bone indices are global.
`rawWeightedWorld` sums the weighted transformed points. `predictedWorld`
divides that sum by `weightSum`. Zero-weight slots are ignored. An unresolved,
repeated or out-of-range positive influence leaves the prediction null.
For a rigid shape the observer applies the shape's world transform directly.
Allow for single-precision rounding at the actual world-coordinate magnitude.

`cache.rawFloat12` is a separate copy of `NiSkinInstance.boneMatrices`.
The copy requires a stable cache frame ID, three registers and exactly 48 bytes
per slot. Check `cache.frameID` against `producerFrame`. The cache can remain
stale for many frames, including after an actor leaves the camera view.
Its coordinate origin is unspecified. Neither cache freshness nor
`appCulled=false` proves that a draw occurred.

## Optional developer diagnostic

The public Geometry ZIP has no graphics hooks. The private developer build
`autotest.geometry-pass` adds separate lighting and utility observations.
Use `plugins/geometry/src/diagnostic/build.py --toolchain FILE --output NEW_DIR`
from a full developer kit in an x64 MSVC shell. The build runs an offscreen
Direct3D test. Use its own edition fragment, exact manifest version and
`autotest.geometry-pass` in the scenario. Replace the corresponding temporary
Geometry inputs. Keep this diagnostic out of player profiles and release ZIPs.

- A successful selected read can return `geometry.lighting.armedId`.
  Repeat the same selection on the same actor. Keep at most four distinct
  targets between reads. The first matching callback must start within 500 ms,
  from the armed frame through four frames later. An incomplete pose needs a
  valid bounded cache before arming.
- Match `lighting.previous.id` to the **earlier** `armedId` for that actor,
  incarnation, mesh and perspective. `previousUtility` is a separate channel.
  Require `status=pass_observed`, `pipelineActivity`, matching vertex and
  index buffers and the intended stage. For same-frame comparisons also
  require `frameBefore = frameAfter = armedFrame = earlier producerFrame`,
  `sameFrameAsArm` and the earlier and reported `sameFrameHavok` flags.
  Missing, pending or expired data provide no measurement. Ignore the view
  field on unmatched passes in diagnostic builds through 1.0.2.
- `palette.rawFloat12` copies the vertex shader constant buffer at slot 10
  with the reported offset in 16-byte constants. Check `palette.status`,
  `paletteMatchesCache` and the matching cache frame. This comparison uses
  the cache captured at the pass boundary. The CPU read on the earlier step
  may have a different cache frame. Establish the mapping and coordinate
  origin independently. Never apply `rendererPosAdjust` by default.
- Statistics cover the interval between shader setup and restore for one
  matching partition. `viewForward` and `rendererPosAdjust` describe renderer
  state. `stereo` does not identify per-eye vertices or prove equal eye
  coverage. The diagnostic supplies no individual draw ID, post-shader vertex
  positions, depth test result or proof that any specific pixel was visible.
  Keep derived surface distances labelled as reconstructions.
