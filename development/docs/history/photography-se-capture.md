> Historical reference. For current commands see the [native guide](../native-actions.md).

# Strict original PNG capture for Skyrim SE

Paired SE photography requires the captured PNG, the renderer's `capture.ready`
event and the corresponding DevBench `capture.saved` event. Autotest chooses a
per-capture request token, retains the contiguous event interval, and verifies
the expected cell, request identity, renderer frame, HUD flag, dimensions and
file size. It hashes the original PNG after a bounded read of the stable file.
DevBench's completion `frame` and the renderer's `renderFrame` are distinct.
Camera and skeleton samples bracket the capture. Matching observations do not
identify the exact animation state in that render pass.

## Host requirements

New sessions require [DevBench 1.44.0 or later](configuration.md#devbench-inputs).
Before requesting strict captures, confirm `requireProviderEvent` in the
running host's capture schema. If it is missing, strict capture is unavailable.
A PNG alone cannot establish the renderer frame or the provider that wrote it.

## Reproduce the historical DevBench host

The following patches only reproduce older builds with their matching
executors. They do not qualify a host for the current runtime.

Apply the recipe to the official [pinned DevBench 1.39 source](devbench-139.md)
in an external working tree after staging the SE combined recipe. Keep that
recipe's input `src/Capture.cpp` identical to the pinned official blob.

```powershell
python tools/apply_devbench_136_capture_events.py --source '<build>/source' --devbench-version 1.39.0
python tools/apply_devbench_136_capture_events.py --source '<build>/source' --devbench-version 1.39.0 --apply
```

Build the host with the pinned toolchain and pin the output DLL in the SE
photography policy. The patch adds `requireProviderEvent:true` for an explicit
registered single-shot provider. It retains a matching early event while
the writer closes the output and requires both the event and the closed file.
DevBench's normal capture polling and native screenshot behavior remain
available to their existing callers. Autotest checks the strict property in the
actual DevBench schema before starting photo actions.

Historical compositions using [DevBench 1.36](devbench-136-arraydecode.md)
can use the same recipe with `--devbench-version 1.36.0`, which is its default.

## Acquire an SE renderer candidate

Use the [Open Shaders 2.22.1 release](https://github.com/alandtse/open-shaders/releases/tag/v2.22.1),
source `5eb8662ec232f2ffa6ae179fe33d3c39fde1c2a4`. Obtain the two official
archives separately. Preserve their package paths and verify their hashes
before selecting them in an isolated test profile.

| Asset | SHA-256 |
| --- | --- |
| `CommunityShaders-2026-11-17T11-46Z.7z` | `43d5b38dc91527e343485a65ba5609a1f54e6adb57c907d536d5d709408c37dc` |
| `HDR.Display-2026-11-17T11-46Z.7z` | `a611c28f8f5f69ae88544b0ea79dca69dbffdb92251ce548ef99d6f627c6eb1f` |
| Core `SKSE/Plugins/CommunityShaders.dll` | `9e7b11e183079ff30093708395453c0c466b56e5f8087aba61cac94dab86bcf4` |

The provider key is `openshaders`. The descriptor in this exact DLL expands its
brand to `Open Shaders`, giving canonical descriptor SHA-256
`ddcecdec1cf02f43505d2505ff814cdcf968b8901afccb126d499dc3a91575e4`.
Verify the actual registration at runtime. The descriptor's text describes
an older HDR-only restriction. The [pinned screenshot implementation](https://github.com/alandtse/open-shaders/blob/5eb8662ec232f2ffa6ae179fe33d3c39fde1c2a4/src/Features/ScreenshotFeature.cpp)
also reads the clean SDR scene if the UI-start hook has supplied it.
Retain the Screenshot feature from the core package. The
[HDR Display feature](https://github.com/alandtse/open-shaders/blob/5eb8662ec232f2ffa6ae179fe33d3c39fde1c2a4/src/Features/HDRDisplay.cpp)
installs that hook and can stay loaded with HDR output disabled. In the reviewed
renderer user settings use the `HDR Display` object with `enableHDR:false` and
`hdrAutoDetected:true`. Keep Upscaling out of this exact composition. Use
`General` → `Enable Disk Cache:false` for the disposable profile to avoid
writing a persistent shader cache. Pin the winning renderer settings alongside
the renderer DLL and feature payloads. Before the order starts, Autotest reads
the loaded Screenshot and HDR Display features, confirms inactive Upscaling,
and checks the actual HDR Display settings through Open Shaders' read tools.

Use the matching Address Library for Skyrim 1.7.104.0. On flat Skyrim this
Open Shaders release also requires `EngineFixes.dll` to load its renderer hooks.
The [official Engine Fixes 1.7.104 artifact](https://github.com/aers/EngineFixesSkyrim64/actions/runs/33271374296)
from commit `b289e3deae71ce3915bb19c5faeeda8bf6c6a25c` is the FOMOD artifact
`9720260297`, archive SHA-256
`300054ad86c0562e537f14d46eddb6c97eee9e90f326c60b5ea694ea5806296b`.
Select the 1.7.104 AE plugin and the FOMOD's required common files. The
selected DLL SHA-256 is `a7769e73c432af84f297ed0fa0227a99ccbe245e5863bc67b74ad3c09269b6a3`.
Acquire these tools independently. Their files stay outside Autotest Git and
its release archives.

The [renderer source](https://github.com/alandtse/open-shaders/blob/5eb8662ec232f2ffa6ae179fe33d3c39fde1c2a4/src/Features/Upscaling/Streamline.cpp)
can change the Skyrim NVIDIA driver profile during flat startup if a stored
DLSSG setting is nonzero. Verify the actual setting before using that stock
renderer for an isolated test. A nonzero setting needs a deliberate deployment
choice because normal MO2 file restoration does not restore NVIDIA DRS.

## Isolate a supervised SE screenshot

For a single supervised capture, follow [the handoff and capture
protocol](interactive-agent.md#owner-control-and-original-png). Use the matching
strict host for all enabled policies that name a DevBench DLL. Include the core
shader sources, interface resources and both feature INIs. Place the SDR
settings above in `SKSE/Plugins/CommunityShaders/SettingsUser.json`.
With temporary staging, protect existing files using the normal snapshot
mechanism. Include the following generated paths under the instance's
overwrite directory in `extra_files` when they are not already staged:

- `SKSE/Plugins/CommunityShaders/OpenShadersPresetState.json`
- `SKSE/Plugins/CommunityShaders/SettingsDefault.json`
- `SKSE/Plugins/CommunityShaders/SettingsTest.json`
- `SKSE/Plugins/CommunityShaders/SettingsTheme.json`
- `SKSE/Plugins/CommunityShaders/FeatureFlipImpact.json`
- `SKSE/Plugins/CommunityShaders_ImGui.ini`

Compare overwrite with its pre-run inventory afterward. A successful declared
restore can still leave a file generated by a third-party renderer outside
the declared snapshot. Preserve unknown files for review.

For this route use `verify-owner-capture --run-directory RUN --action-id ID`
with the capture action ID. DevBench may report a Windows path with forward
slashes. Archive replay compares just the separators equivalently while keeping
the original provider event, output location, image hash and name checks.

## Qualify the file provenance

The planned proof uses full-size SDR PNGs, with no `subrect` or scale request.
Check the actual accepted `capture.ready` event and file. Inspect an original
for the expected gameplay scene, source viewport and HUD exclusion. A fallback
or unverifiable result remains unavailable. Check that the paired observations
address the same actor in the owned world and that the camera and environment
restore at exit. Request a gameplay window through Polygon for each claimed
runtime.

## Verify a retained run

```powershell
python run.py verify-photo --run-directory "D:/path/to/runtime/runs/RUN-ID" --group fixed-actor-profile
```

Use the exact `comparisonGroup` from the scenario. Use `--section postSteps`
when the entire comparison is in that section. Retain the complete run
directory, including `steps.jsonl`, `state.json`, `result.json`, the scenario,
the executor source catalogue, original step receipts, photo metadata and
`photography-artifacts/photography/original`. The retained directory can be moved.

A verified result matches the original provider registry and capabilities,
native camera, skeleton and lighting observations, the contiguous capture
events, and the PNG bytes. A group with multiple originals also checks their
actor identity, pose, framing and resolution. The output reports the historical
run result separately. Visual content still needs inspection. Older native
fallbacks and archives missing the strict SE contract return exit code 2.

## Select a comparison for visual review

Capture the same ordered baseline and variant at each candidate location with
its own comparison group. Use the same pose and framing within each group.
Keep an unobstructed wall behind the subject and try a different location
if the lighting clips the subject. Leave the full originals in the archive.

For each original use its SHA-256 as the filename of its reviewed, full-size
black-and-white silhouette PNG, with the subject white. Store the masks in
`<runtime>/review-masks/<sha256>.png` beside `<runtime>/runs`. Use opaque
8-bit RGB or greyscale PNG. From the executor directory run

```powershell
python -B -m skyrim_autotest.photo_selection --pair "D:/Test/runtime/runs/RUN-ID" wall-a --pair "D:/Test/runtime/runs/RUN-ID" wall-b
```

The selector verifies the original SE archive for each pair. It rejects failed
runs, groups other than two captures, changed originals and insufficient masks.
The score penalizes clipping, low subject detail, poor separation, colour cast,
high background edge density and background motion outside both silhouettes.
The worse frame determines the pair score. The command reports original hashes,
mask hashes and reasons. Exit 2 means no suitable pair. This is an offline
shortlist. Check the full images for occlusion, inappropriate content,
particles, light direction and visible change before using them. Two frames
cannot rule out intermittent effects. VR mirror pixels lack this SE proof.

## Start a new comparison after an owned load

Restore the normal camera before `load_game` or `restart_game` and use a new comparison group
after the load has reached gameplay readiness. The first typed photography
action admits both native providers against the new world. A replacement
process must match the original certified restart, its DevBench listener
and fresh native provider sessions. Old disposable NPC tags retire and the
player is sampled again. Use a fresh tag for any new NPC. Existing originals,
photo IDs and the per-run capture limit still apply.

Verify each group separately. For a post-load group, `verify-photo` also
verifies the matching original save/load receipt, ESS/SKSE pair and native
World Observer lifecycle. When the group uses a replacement process, the
verifier also links to the restart that certified that process and listener.
It uses that same restart proof for later loads in the replacement process.
Keep the owned save pair and the replacement's mapping evidence with the
full run archive.
