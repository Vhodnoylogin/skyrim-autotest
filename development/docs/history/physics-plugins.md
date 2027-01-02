> Historical reference. For current commands see the [native guide](../native-actions.md).

# Optional physics observers

Use the smallest observer that answers the question. For custom builds see
`docs/plugin-api.md` in the full developer kit. Each project in `plugins` builds independently and
uses `test-extension`, ABI 1, operation `sample` and a runtime actor FormID.
Choose the matching edition in the optional **Skyrim Autotest Physics** archive.
Install the selected observers in one separate mod on the test profile. Use a managed
run and check restoration. Dashboard coordinates the launch when installed.

| Project | What a valid read establishes | What remains unknown |
| --- | --- | --- |
| `havok` | The bound actor's scene nodes, direct shapes, capsule dimensions, world poses for attached bodies and contact constraints | A manifold point, or a shared phase with a separate plugin |
| `cbpc` | Named SKSE collision callbacks whose sender matches the primed actor, callback frame, sequence and payload | The other endpoint, active solver parameters, signed depth, impulse and exact solver step |
| `fsmp` with stock FSMP | Matched Bullet rigid bodies, motion across an FSMP interval, shape dimensions, mass, damping and constraint values | The skinned contact manifold |
| `fsmp` with the private diagnostic build | The above plus captured manifold points, substeps, gravity and wind factors | Whether the contact caused a visible animation change |

## Read a subject

Build the selected project with `plugin.py build --test`. For the `cbpc` and
`fsmp` examples pass `--module` with the exact `cbp.dll` and `hdtsmp64.dll`
respectively to `prepare`. Supply that same dependency in the private test
profile. The SDK pins the DLL and leaves its dependencies, configs and meshes
under operator control. Prepare a separate packet for each edition.

Insert the generated step before the stimulus, then repeat it after a new
simulation interval. For a pair, prime both actors first. Match the actual
reference, plugin and local ID where available, runtime handle, cell, process
birth and lifecycle epoch. For the player check the reported perspective.
Do not substitute a first-person node for a missing third-person node.
Use both endpoints of one contact in a single sample. Never infer a contact
by proximity or by joining separately observed poses. Reject a changed
binding, ambiguous ownership, partial window or missing requested endpoint.

`producerFrame` is the stable renderer counter across a host read.
`fsmp.pre.renderFrame` and `fsmp.post.renderFrame` mark solver callbacks.
`cbpc.events[].callbackFrame` marks event delivery. Equal counters alone
cannot establish a shared simulation step or a causal effect. Use
`observedNs` within one process, compare the same phase and record a matched
negative control. None of these plugins proves the absence of all contacts.

## Havok

Read `bodyStatus`, `truncated`, `gameUnitsPerHavokUnit` and the returned rows.
Inspect `nodeWorld`, `nodeLocalScale` and `bodyWorld` from the same row.
Only `cell_world` supports a body world transform. A detached body can still
describe local geometry. Do not apply node scale twice. Body selection and
contact windows from other tools have separate lifetimes.

Version 1.1.0 of the Havok observer adds `poseWindow`. Use its own manifest,
DLL and step version together. The observer uses the runtime-specific
`AsActorState()->GetKnockState()` immediately before and after the node
traversal under the Havok world read lock.

- `startNs` and `endNs` bound the traversal on the process steady clock.
  `frameBefore` and `frameAfter` are renderer counters, null when unavailable.
- Preserve `knockStateBefore` and `knockStateAfter` as raw actor state values.
  The tested SDK declares 0 as normal, 6 as get-up and 7 as down.
- `consistent` requires `traversalComplete`, increasing timestamps,
  `knockStateStable` and `frameStable`. Otherwise `knockState` is null.
  Matching endpoints cannot exclude an intermediate change.
- For comparisons require the outer `producerFrame` to match both boundaries,
  the expected incarnation, `cell_world` membership and stable body UIDs.
  Keep transitions as separate evidence. The state is not a solver substep
  or confirmation that the renderer uses the same pose.

Reconstruct runtime capsule endpoints with `bodyWorld.translation +
bodyWorld.rotation * localPoint` in game units. A static HKX mapping from
`nodeWorld` can disagree during motion. In two pushed VR fixtures the
COM-to-head directions of the scene and rigid poses differed by about 90
degrees despite unchanged body UIDs. Measured local points still reproduced
the corresponding Havok endpoints within 0.0024 game units. A common render
counter does not establish a common animation, physics or skinning phase.
The sampled knock state is an actor state only. The rendered hand still
requires its actual geometry, skin binding and bone palette at draw time.
Use [Geometry](geometry-plugin.md) with `includeHavok` to sample both poses
within one callback. Check each contact window separately, including its
own body selection. A valid pose cannot repair a changed callback window.

## CBPC

The tested binaries identified themselves as SE 1.7.3 and VR 1.7.2.
Use the provider's own configuration. Enable the affected node in
`CBPCMasterConfig.txt`, the affected and collider nodes in
`CBPCollisionConfig.txt`, and the player collider in
`CBPCPlayerCollisionEventConfig.txt`. Receiving callbacks depends on these
settings. Generic game events are observable and can also be sent by other
plugins. A callback by itself cannot authenticate its emitter.

Check `moduleLoaded`, `sinkReady`, `status`, `dropped`, `unattributed` and
`contentionDropsSinceLoad`. At most eight actors retain up to 128 callbacks
each. A new binding, load or 60 seconds idle resets a window. Deduplicate by
process, world, actor, window start and event sequence. `no_matching_events`
means no matching callback was retained. `signedContacts`, `solverStep`,
`solverParameters` and `activeShapes` remain null. Preserve `numberArg` as
received without inferring force or depth.

A separate positive control used an affected `NPC L Finger12 [LF12]`
sphere of radius 2.5 at local zero and `NPC L Finger22 [LF22]` as player
collider of radius 6 at zero, with the same values at both weights and
a 0.1 s minimum duration. For the negative control move **only** the
collider by 180 along local X in the private copy. The observed events
belong to the affected node. Keep deliberately enlarged test shapes out
of the configuration under study.

## FSMP

The stock adapter uses the exact-image ownership checks from CLAW.
The tested stock build is 4.1.1. It reports API 2.0.0 and Bullet 3.24.0.
Use the matching patched Bullet 3.25 headers and their ABI checks. A
matching version string alone is insufficient. See `plugins/NOTICE.md`
for provenance. Extend the SDK toolchain as follows.

- Add the Bullet include directory containing `BulletDynamics`, CLAW
  `development/claw/src/cpp/stock-fsmp` and its `upstream` directory to `includes`.
- Add `BT_USE_SSE_IN_API` to `defines` and the matching `LinearMath.lib`
  to `libraries` for the native test.
- Keep the tested layouts. An unqualified DLL, missing API or layout
  mismatch is a failed observation. Never remove the build or image checks.

The first read arms a five-second collection window. A usable read needs
a fresh pre/post pair less than 500 ms old. Up to eight actor bindings are
retained. The collector caps snapshots at 512 resolved bodies, 256 links,
128 output bodies for a subject and 256 diagnostic contact points per
interval. Watch `truncated`, `unresolvedBodies`, `droppedCallbacks` and
`contactsDropped`. Compare `solverBodyCount` with `skeletonBodyCount`
and `bodyCount`. A creation line in the log can outlive the active simulation.
If `no_bound_bodies` appears, check the current skeleton, visibility,
distance, actor state and simulation budget. Do not silently change culling
in the case under study.

Read each actor at least once every five seconds while collecting a series.
Leave a margin for scheduling and slow frames. The observer keeps up to eight
actor bindings. On a first read, a changed binding, slot eviction or a gap
longer than five seconds for that actor, expect `status: armed`. Wait for a
complete new PreStep/PostStep pair and read again. Do not count the arming
read as a zero measurement or join the series across the gap. Reading other
actors extends the collector lifetime but does not refresh this actor's slot.

Use increasing `fsmp.step` values. A step spans one FSMP pre/post interval.
Each body has a node, perspective, current `bodyIndex`, shape and two poses.
`bodyIndex` is local to the sample. A null mass indicates nonpositive inverse
mass. Six-axis constraints use XYZ linear then XYZ angular values in engine
units and radians. A zero rigid-body filter mask does not describe skinned
mesh collision filtering. A constraint is not a point of contact.

### Optional diagnostic build for contacts

The stock callback does not expose the dispatcher before manifold cleanup.
For a controlled local test, build a separate provider from retained FSMP
source revision `2215ec3ba09adf0843a3291ed0437a6ca6d385e2` with its matching
CommonLib and patched dependencies. Work in fresh external directories.
The generator checks the exact edited and layout-critical source files,
copies the tree, inserts a read after solving and before cleanup, and writes
`autotest-provenance.json`. It never changes the source checkout or installation.

```powershell
$diag = 'plugins/fsmp/src/diagnostic'
python -I -B "$diag/stage.py" $fsmpSource "$work/diagnostic-source"
if ($LASTEXITCODE) { throw 'Unexpected source' }
cmake -S "$work/diagnostic-source" -B "$work/diagnostic-build" -G Ninja `
    -DCMAKE_BUILD_TYPE=Release "-DCMAKE_TOOLCHAIN_FILE=$vcpkg/scripts/buildsystems/vcpkg.cmake" `
    -DVCPKG_TARGET_TRIPLET=x64-windows-static-md "-DVCPKG_INSTALLED_DIR=$installed" `
    -DVCPKG_MANIFEST_INSTALL=OFF "-DFETCHCONTENT_SOURCE_DIR_HDE64=$hde64" `
    "-DCompiledPluginsPath=$work/export" -DFETCHCONTENT_FULLY_DISCONNECTED=ON -DCOPY_OUTPUT=OFF `
    -DENABLE_SKYRIM_VR=ON -DENABLE_SKYRIM_SE=ON -DENABLE_SKYRIM_AE=ON -DAVX_VARIANT=noavx
if ($LASTEXITCODE) { throw 'Configuration failed' }
cmake --build "$work/diagnostic-build" --target hdtsmp64 --parallel 3
if ($LASTEXITCODE) { throw 'Diagnostic build failed' }
$diagDll = "$work/diagnostic-build/src/hdtsmp64.dll"
python -I -B "$diag/pin.py" $diagDll "$work/pin"
```

The tested diagnostic compiler was MSVC 19.44 x64. Set `$vcpkg` to the
vcpkg root, `$installed` to its prepared triplet parent and `$hde64` to the
local HDE64 source directory. The command expects those dependencies
already available offline. Use your SDK compiler for the adapter as before.
Add `$work/pin` to the FSMP toolchain includes and `AUTOTEST_FSMP_DIAGNOSTIC`
to its defines. Rebuild the observer and pass `--module $diagDll` at
preparation. Stage that private DLL at `SKSE/Plugins/hdtsmp64.dll` for
this test only. Replace the stock entry in a copy of the private run config.
Never load both. Label the results as diagnostic and retain both hashes.

Require `diagnostic=true` and `contactStatus=observed` for a positive contact.
Check `a` and `b`, `substep`, `pointA`, `pointB`, `normalOnB` and
`signedDistance`. Points are converted back from the solver's translated
origin. For skinned contacts, FSMP 4.1.1 merges weighted positions and
depth-weighted normals separately in `hdtSkinnedMeshAlgorithm.cpp`.
`signedDistance` preserves Bullet's manifold value. Recomputing it as the
distance between the two reported points or projecting their difference
onto the normal can give a different value. Keep the raw fields separate.
`appliedImpulseField` is the raw Bullet field. A zero value cannot
establish whether the solver produced a reaction. For stock observation
`contacts=null` and `contactStatus=unavailable`. A complete diagnostic
interval without a matching point reports `no_matching_points`.

A matched test used two private per-vertex shapes on an existing
`HIMBO - Hands` mesh. Both used margin 1.0 and reciprocal tags. One
allowed the peer bone `NPC R Finger12 [RF12]` and the other allowed
`NPC R Finger22 [RF22]`. The negative control changed only each
`can-collide-with-tag` to an unused tag. The original bone-only setup
remained a separate stock test. Do not ship the test mesh or modified DLL.

## What the local controls measured

On 2026-12-25, five independent plugins were selected together in each
edition on DevBench 1.43.0. They included a world example, a separate
actor example and the three physics observers. Both script and live-agent
runs completed restoration and released their Launch Queue tickets.
Those runs used the Havok 1.0.0 build. They do not qualify the new 1.1.0
pose window. The following counts describe the first matched set for the player (0x14)
on that stand. A repeat from the portable kit yielded 23 and 28 LF12
callbacks in SE and VR, with the same three and six diagnostic FSMP points.

| Measurement | SE | VR |
| --- | ---: | ---: |
| Distinct LF12 callbacks, near / displaced CBPC collider | 27 / 0 | 22 / 0 |
| Stock FSMP rigid bodies / six-axis links in the bone-only fixture | 3 / 1 | 3 / 1 |
| Diagnostic RF12–RF22 points across three completed intervals, enabled / masked | 3 / 0 | 6 / 0 |

The two positive diagnostic runs used the same third-person hand. Each
pair came from one solver interval. These counts are samples, not fixed
expectations for future runs. The stock build returned no contact data.
In the masked case, two additional live-agent reads per edition reported
`no_matching_points`. Repeating one live world command with its original
ID returned its original frame and sequence. A fresh ID advanced both.

## Review a collected run offline

```powershell
$reader = 'plugins/physics-evidence/src/main/physics_log_evidence.py'
python -I -B $reader $run --samples
python -I -B $reader $run
```

The `--samples` option reads scenario snapshots and live-agent plugin
receipts in delivery order. It removes repeated CBPC window entries and
checks the recorded manifest, process, provider and dependency identities.
Live reads include `interactiveCommandId` and `sourceStep`. The reader
matches the source step and actor and checks the hash of each file-backed
response inside the run. Inspect the original outputs for full body data.
This diagnostic summary does not replace full archive qualification or
the managed restoration receipt. Without the flag the tool reads
`CBPC-Collision.log` and `hdtsmp64.log` separately. An actor ID on an event
line applies only to that line. A node update, config entry or constraint
creation carries no independently known actor incarnation or renderer frame.
