# Riften camera benchmark 0.1.0

A single 30-second free camera pass in a fresh disposable game. The player stays at the north gate. This measures a camera path, not character pathfinding.

The local SE and VR master files both contain RiftenWorld (00016BB4).
The compared fields of 1,619 placed references and actors, 30 cell entries
and the NVNM data of 23 navigation meshes matched across both masters.
The comparison covered base records only. City overhauls still need a live
route check. No master records or meshes are distributed here.

| Skyrim.esm | SHA-256 |
| --- | --- |
| SE | e198c3b85e5e48e0c92a6580d8f66e644256b68d812ee32b61735cf9b753df73 |
| VR | c6f323113ea79422a52887ac7982b44a13f649c290eb6a6571e3e75dda62b3b3 |

The candidate route runs south from the north gate, across the canal,
around the west side of the market, then up the stairs to Mistveil Keep.
RiftenOrigin (00042247) has its COC marker west of the market. Verify
the arrival location before setting up the starting view.

| Landmark | Reference | Approximate XYZ in engine units |
| --- | --- | --- |
| RiftenFastStart | 00064AE0 | 174307, -92523, 11113 |
| RiftenPlazaGeneralMarker05 | 00063F14 | 173475, -96182, 11131 |
| RiftenPlazaGeneralMarker06 | 00063F19 | 172574, -96911, 11128 |
| RiftenKeepFast | 000CD854 | 174301, -99854, 11475 |


## Run

Build this directory with the Autotest plugin SDK and DevBench 1.44 headers.
Use plugin.py prepare with the DLL and the matching edition. Append both
test_extensions and staged_plugins from config-fragment.json to the external
script configuration. Keep the DLL and manifest at their pinned paths.
Use a disposable profile with the matching core. VR needs Realm of Lorkhan
and support for its plugin format. Do not enable video or other probes.

Generate a scenario with python route.py --edition se (or vr). Save stdout
as UTF-8 JSON. If a new SE game prompts for Survival Mode, review the
localized menu describe response and pass --decline-survival PATH only if
the second button means No. The generated scenario checks the full message
and both labels. The test sets noon and clear weather in the temporary world.
Run the script using the normal Autotest API and Launch Queue.

Run python report.py RUN_DIRECTORY after restoration. Compare clean passes
only within the same runtime, mod order, graphics settings and camera FOV.
SE uses the probe clock. VR uses the monotonic timestamp at the first input
dispatch for each distinct BSGraphics frame. Both exclude the clamped endpoint.
Present covers a slightly larger window between the two draws calls. If any
hook was replaced, the report omits Present. Reject interrupted passes even
when the scenario itself passed. Fixed waits do not guarantee a stable
world on every system. Close the game between passes.

## Development checks, 2026-12-31

DevBench 1.44.0 and Autotest 0.8.0 candidate on fresh profiles with the
physics observers enabled. Test DLL SHA-256
`f8acd9ce8a3918907e3ac2eb4a1f36b7f65fefbd81ab3b090d552607e1187174`.
The initial direct arrival encountered a Survival prompt and an access
violation during shutdown. A subsequent pass triggered an NPC dialogue.
Neither contributes to the sample. Moving the player to the north gate after
entering the city gave these clean SE 1.7.104 runs at world FOV 80.

| Run | Engine intervals | Median ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: | ---: |
| 20261231-010321-1525a8 | 1791 | 16.724 | 17.458 | 18.097 |
| 20261231-010614-da544e | 1793 | 16.707 | 17.487 | 17.914 |

Scenario, load order and camera matched. Only four persistent UUID fields
differed in SkyrimPrefs.ini. Both passed 28 steps and restored the profile.
OMSetRenderTargets was reported replaced, so Present data was withheld.
These figures describe this test setup only.

VR 1.4.15 with a virtual headset reached the end pose (174290, -100046,
11620) and restored both times. Both 26-step runs exited normally.
The probe returned 897 rows with 134 missing frame IDs on
20261231-010847-357c8d and 901 rows with 133 missing on
20261231-011210-72f63a. Each gap was one frame, the dropped counter was
zero and OMSetRenderTargets was replaced. The report rejects both sessions.

## VR frame clock

In [DevBench 1.44 GameClock.cpp](https://github.com/alandtse/devbench/blob/6d8be08e49bfa2c515b90d069594499952a6fa68/src/platform/skyrim/GameClock.cpp),
Pump posts SKSE work after a 4 ms sleep. Tick coalesces same-frame calls
and reports one observation even when the frame counter advanced by two.
This is a polling clock. It cannot supply the timestamp of a missed frame.
The exact scheduler delay behind an individual gap was not measured.

In VR the input event sink advances the camera on the first dispatch of
each engine frame. It records the raw frame ID and elapsed nanoseconds in
a bounded array. The read-only timeline tool exposes it only after the
last pose. The simultaneous probe is diagnostic. The report requires
adjacent native IDs, strictly increasing timestamps, matching sample count,
full route duration and final pose. It never fills gaps. This measures
engine intervals, not headset FPS or compositor reprojection.

Rebuilt DLL SHA-256
`4d615529a4c28df5e734ba1538de82ade3114afc5cc00eaa6e71c25cd84e94a5`.

| VR run | Frame range | Samples | Native gaps | Probe gaps within route | Median ms | p95 ms | p99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 20261231-015535-13eca3 | 2022–3043 | 1022 | 0 | 173 | 29.408 | 30.365 | 30.949 |
| 20261231-020231-44fba1 | 2062–3083 | 1022 | 0 | 126 | 29.407 | 30.479 | 32.264 |

Both 27-step VR runs exited normally through Launch Queue 0.6.0. Original saves were unchanged. Root Builder returned the original OpenComposite deployment.
