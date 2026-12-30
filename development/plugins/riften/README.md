# Riften benchmark preparation

Route study only. The plugin and playable scenario are pending.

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

For the first trial, compare a repeatable camera pass across both editions
using the DevBench 1.44.0 per-frame probe and an independent rendering window
from `inspect` with `kind=draws`. Keep engine ticks and Present intervals
separate. Record world, weather, camera, settings, save and load order.
Exclude warm-up and flag interruptions, missing samples and ring overwrites.
Keep video capture disabled when collecting a performance baseline.
