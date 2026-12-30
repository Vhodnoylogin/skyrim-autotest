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
The engine times come from the probe clock, excluding the clamped endpoint.
Present covers a slightly larger window between the two draws calls. If any
hook was replaced, the report omits Present. Reject interrupted passes even
when the scenario itself passed. Fixed waits do not guarantee a stable
world on every system. Close the game between passes.
