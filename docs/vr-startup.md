# Cold startup with the SteamVR synthetic device adapter

For a cold Skyrim VR run, the executor admits SKSE after SteamVR has connected
its automatic Room Setup scene. The executor observes SteamVR's calibration
201 decision, `vrmonitor`'s dispatch request and the room process's scene
connection. It checks those events against current process identities under
the exact SteamVR runtime. The source derives from the general launch and
custody portions of the retained VR qualification work. CLAW's fixture and
mod-specific preparation remain with that case.

In retained VR13b, SteamVR's later room launch displaced a Skyrim process that
the executor had already started. The subsequent retained `20261122-134215-068e08`
case used a room-first startup, reached the Realm of Lorkhan and restored its
prepared environment. That case included a preconfigured in-game height
fixture. Its records support the startup ordering and process custody route.
The common executor build still needs qualification in a fresh authorized
Polygon attempt, including real controller and world assertions.

## Prepare the configuration

The chosen `openvr_paths` entry supplies the registered runtime and its exact
log directory. Provide `vr_process_custody` with mode `exact-steamvr-children-v1`,
the `moduleSha256` of your actual Autotest `skyrim_autotest/vr_process_custody.py`,
the absolute `runtime` directory, and the eight lowercase SHA-256 image pins
listed by that module's `IMAGES` catalogue. For the pinned paths and hashes
without calling any running program, run this from an extracted Autotest
package, replacing `<registered SteamVR runtime>` with the actual directory:

```powershell
python -c "import json,pathlib,sys; from skyrim_autotest import vr_process_custody as c; p=pathlib.Path(sys.argv[1]).resolve(strict=True); print(json.dumps({'mode':c.MODE,'moduleSha256':c.digest(c.__file__),'runtime':str(p),'images':{n:c.digest(p/t[0]) for n,t in c.IMAGES.items()}},indent=2))" '<registered SteamVR runtime>'
```

Use the JSON output as the `vr_process_custody` object and retain it with the
other operator pins. `config-check` validates its structure and source pin.
`preflight` checks the real runtime images and registered launch context.
Offline templates can be prepared before runtime selection. A VR launch
requires the populated configuration and the verified preflight paths.

## Interpret the evidence

The startup checks use the original phase deadline and fresh complete log
records. A same-process Room Setup reconnect may settle under that deadline.
The executor records a single durable SKSE dispatch intent and checks the room
again before the one guarded MO2 request. A lost request response remains
unknown. The ledger retains the exact process and log evidence for this
decision. `run-review.json` summarizes whether room proof was recorded, the
SKSE request disposition, and whether gameplay readiness was later recorded.

This admission currently covers the automatic calibration201 scene route.
Other calibration routes need their own positive evidence. The source makes no
chaperone or physical room calibration changes. It still checks the loaded
world in the common bootstrap. During teardown it uses the original exact
runtime custody, the controlled room and monitor close sequence, and verified
quiescence before restoring tracked files. Ambiguous close outcomes preserve
the recovery boundary. Recover private historical attempts through their
frozen executor and configuration.
