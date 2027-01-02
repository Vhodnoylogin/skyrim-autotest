> Historical reference. For current commands see the [native guide](../native-actions.md).

# Qualify ordinary VR pickup

In the archived Skyrim VR 1.4.15 attempts, the engine reported the exact firewood
on the primary ray. The stock mapping delivered `Teleport Or Activate` from
the secondary Vive controller, including both button edges, with inventory still
at zero. The minimal profile had HIGGS disabled. A separate copied-profile
attempt with both-wands activation enabled saw no exact secondary-ray target
and stopped before input. See runs `20261006-022050-1197d5` and
`20261006-023249-01eaf3` when interpreting those results.

The [direct pickup scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-direct-pickup.scenario.json)
qualifies a controlled one-binding change. It assigns the free primary Vive
trackpad click to the native gameplay `Activate` event. The secondary
`Teleport Or Activate` row is preserved for the existing movement route.
Fixture placement prepares a target, and actual controller input must acquire
it. This is a distinct qualification from an unchanged stock control map.

## Prepare the isolated input

Read `interface/controls/pc/controlmapvr.txt` from your installed
`Skyrim_VR - Main.bsa` into an external working directory. The exact stock
member's SHA-256 is
`a1a562ffd7537ff666cb169dd43102357fa857640d012471e2261bf6ad7b4676`.
From the portable distribution, run:

```powershell
python tools/prepare_vr_pickup_binding.py --source '<extracted>/controlmapvr.txt' --output '<external build>/direct-pickup'
```

Merge the generated `staged_plugins` entry into the external VR operator
configuration. The tool retains the exact source pin and changes only `0xff`
to `0x20` in the gameplay `Activate` row's Vive-primary column. The generated
SHA-256 is `d7d948d692ecf462dd8b21bc667c8ab0d1ebf7c279f800a1eb1181a9817be72a`.
The executor stages it under the owned override with snapshot/restoration.
Keep the game files and extracted control maps outside the repository.

For the full cycle, add `--full-cycle` to that command and use the generated
`vr-full-cycle-direct.scenario.json`. It derives from the exact full-cycle
scenario in your package, retaining original save custody and enabling the
required engine button recorder. Recreate it when changing the executor build.
The owned game must report the actual direct primary binding before any
controller input begins. The old trackpad jump diagnostic is skipped because
its pulse overlaps the activation fixture.

The full-cycle stock scenario requires the loaded Vive-secondary trackpad
click for `Teleport Or Activate`. The direct scenario requires the loaded
Vive-primary trackpad click for `Activate`. Both checks run before controller
input and at the pickup boundary. The archive verifier also checks the
selected binding against the original native observation. This confirms the
activation route used in the run. A loaded mapping does not identify the bytes
of the winning control-map file.

Native input observation compares the buttons and all five analog axis pairs
on both controllers to the intended frame. A release is neutral only when
the axes have also returned within the same observation tolerance.

## Acceptance

Preserve the before-press native reference, base, runtime handle and world
identity, the driver ACKs, the observed OpenVR press and release, the recorded
engine input edges, and the independent before/after item count and reference
state. The .45-second driver lease bounds the pulse even if an observation is
slow. The primary button must cause exactly one firewood to enter inventory,
with the exact reference no longer present as a loaded enabled world object.
Run qualification through Polygon in an authorized window. Offline checks can
verify the binding recipe and evidence rules. They do not establish that Skyrim
has loaded the override or that its `Activate` handler performed pickup.
