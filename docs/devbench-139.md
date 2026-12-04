# DevBench 1.39.0 candidates for SE and VR

Build the base host compositions from the same official release. Both use the
CommonLib TypeInfo repair and the narrow UTF-8 repair for scalar Papyrus
`Game.GetGameSettingString` returns. VR keeps the official DevBench tool set.
SE also uses the inventory, native input, hit witness and persistent NPC
additions from the [combined SE recipe](devbench-136-se-combined.md). The same
public DevBench API and CommonLib SDK are present in DevBench 1.36 and 1.39.
New runs require at least DevBench 1.39.0. After the engine task queue
answers, Autotest checks the release from the owned endpoint's
`inspect kind=state` response before admitting the gameplay and provider
checks. The response must identify the same PID, port and edition. The
minimum version is separate from exact module pins and capability discovery.
Existing run archives remain available for offline replay.

## Prepare source

Use separate disposable external checkouts for VR and SE, each with its own
parent build directory. Keep any build archive, symbols and external source
outside the Autotest repository.

```powershell
git clone --depth 1 --branch v1.39.0 https://github.com/alandtse/devbench.git '<build>/source'
git -C '<build>/source' submodule update --init --recursive --depth 1
```

For VR, review and apply the decoder and scoped startup text repairs together:

```powershell
python tools/apply_devbench_136_arraydecode.py --source '<build>/source' --devbench-version 1.39.0 --vr-modal-text
python tools/apply_devbench_136_arraydecode.py --source '<build>/source' --devbench-version 1.39.0 --vr-modal-text --apply
```

For SE, first stage the decoder inputs:

```powershell
python tools/apply_devbench_136_arraydecode.py --source '<build>/source' --devbench-version 1.39.0
python tools/apply_devbench_136_arraydecode.py --source '<build>/source' --devbench-version 1.39.0 --apply
```

The checkout must match `294f40e5b24ff5e75cd77ebb74da0fc4e7d35262`. The
recipes also verify CommonLib, cpp-mcp and OpenVR as listed in the
[decoder recipe](devbench-136-arraydecode.md). The upstream tag also pins
cpp-mcp's test submodule googletest at
`6910c9d9165801d8827d628cb72eb7ea9dd538c5`. Record the recursive submodule
status. The exact official unmodified release asset SHA-256 is
`06b1fce4103ef7cc652f2ab7ee2b92a49c34f07a4fa8dbcd315f9539a665758b`.
It is an upstream acquisition reference.

For the SE checkout only, review and apply the combined recipe after the
decoder repair and before any subject-owned provider overlays.

```powershell
python tools/apply_devbench_136_se_combined.py --source '<build>/source' --devbench-version 1.39.0
python tools/apply_devbench_136_se_combined.py --source '<build>/source' --devbench-version 1.39.0 --apply
```

## Build and record evidence

Use the pinned Xmake 3.1.1 and x64 toolchain procedure in
[the decoder recipe](devbench-136-arraydecode.md). In the build environment
clear deployment/prebuilt SDK variables as described there. Build the
decoder controls, the stock native suite and the host. Run the actual native
suite and preserve DLL/PDB hashes, source receipts, logs and compiler identity.

The upstream dependency lock is unchanged between 1.36.0 and 1.39.0.
If Xmake 3.1.1 requires the previously observed key migration on Windows x64,
review the exact change to the suffixes `31fecfc4 → f56260b5` and
`9c36f0a9 → 09c8c173`. Keep the official lock and record the before/after
digests. The dependency versions and repository commits must remain the same.

The VR character-creation guard compares the native modal body, button order
and cancel index to the exact Papyrus settings. The decoder-only build returned
mojibake for Russian settings in run `20261202-213220-4cc3a1`. The VR composition
above fixes the encoding in the producer and preserves the modal checks.
The earlier scalar-only composition is available as `--vr-papyrus` for rebuilds.
It passed the Russian confirmation in run `20261204-125536-222493`. At the next
RealmLorkhan notice, `UI.GetString` returned incorrectly decoded text from the
previous Scaleform view.
The `--vr-modal-text` recipe preserves UTF-8 for the explicit MessageBoxMenu
body and first two button labels. Malformed UTF-8 fails closed. The runner
still checks both previously visible labels, the current queue identity and
post-answer closure. Qualify the new binary in VR on its own.

## Optional SE capture composition

For an order that needs a renderer-verified original PNG, apply the capture
overlay after the SE combined recipe in its dedicated build checkout. It
changes `src/Capture.cpp` and verifies its exact upstream blob. Keep the base
SE DLL and the strict capture DLL as separate artifacts.

```powershell
python tools/apply_devbench_136_capture_events.py --source '<build>/source' --devbench-version 1.39.0
python tools/apply_devbench_136_capture_events.py --source '<build>/source' --devbench-version 1.39.0 --apply
```

Build and pin the resulting host. The renderer, its capture provider and
the winning configuration need their own pins and a separately qualified
profile. See [strict original capture](photography-se-capture.md).

## Prepare exact operator configurations

- **SE:** bind the new staged `devbench.dll` digest to `se_look`,
  `se_motion`, and `engine_hit_witness` wherever configured. Continue to pin
  World Observer, the other native readbacks, and the winning Inventory SWF
  separately. Run the selected startup path to actual gameplay readiness.
- **VR:** bind the new staged host digest to `vr_save_mapping.devbenchSha256`
  when using the independent owned-save provider. Qualify stock and
  direct-controller mappings against their own physical input evidence.
- **Both:** keep external DevBenchGFx disabled. Its registration can replace
  the built-in `gfx` implementation. Preserve exact provider registration,
  subject-independent world readiness, closure and restoration evidence.

Check compositions offline first. Polygon admits each edition only after
native qualification of its exact build and configuration. Preserve frozen
attempts and retain the old platform artifacts for recovery. Legacy Body
Pouches orders that depend on the historical dynamic-ALCH `runtime_fixture`
contract still require their separate platform inputs. The generic VR
composition above does not implement that contract. Node transform recording
is optional and outside the initial gameplay qualification.

Upstream references: [DevBench release](https://github.com/alandtse/devbench/releases/tag/v1.39.0),
[GFx merge](https://github.com/alandtse/devbench/pull/158).
