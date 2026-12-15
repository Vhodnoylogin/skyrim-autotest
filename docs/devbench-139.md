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

## Optional UTF-8 scene location names

Use this build option only for a profile whose game location names are
known to be UTF-8. On a Windows-1251 host, the default ANSI conversion
can corrupt localized names already encoded in UTF-8. For VR add
`--location-utf8` to **both** the review and apply commands with
`--vr-modal-text`. For SE add it to the two **combined** commands after
the regular decoder step. Build a new host and update its DLL pins.

This changes only `inspect` → `scene` → `location.name`. The provider
passes valid UTF-8 through and retains the original conversion for invalid
UTF-8. A legacy name can also happen to be valid UTF-8, so keep the default
for ANSI or unknown inputs. Compare the same location form ID with a trusted
localized label. Cell names, actor names and other forms keep their existing
conversion. Autotest preserves the returned JSON in its original journal.

## Optional VR driver provenance

For an evidence-only build on the exact 1.39.0 VR source, use the staging
recipe below after the VR decoder and startup text repairs. It preserves the
normal VR input and startup contracts. Use an independent external checkout
and pin the resulting DLL separately.

```powershell
python tools/apply_devbench_139_vr_provenance.py --source '<build>/source'
python tools/apply_devbench_139_vr_provenance.py --source '<build>/source' --apply
```

Check that `input { "action": "capabilities" }` reports
`vrTrackedSet.provenance` with contract `devbench.input.vrProvenance/1`,
`available: true`, `ready: true` and `readOnly: true`. The exact request
has the three fields `device: "vrTrackedSet"`, `action: "observeProvenance"`
and `nonce`, a caller-generated 32-character lowercase hexadecimal value.

A successful reply echoes the nonce and reports the producer PID, a process
sequence, a monotonic start/end bracket of at most 250 ms, the observed idle
DevBench override generation, tracking origin and three role-specific
observations. Each hand has a controller packet and pose from the same
successful original OpenVR call. Device identity keys are salted hashes of
driver-reported serial and tracking-system values. They can be compared
within one host process. Correlate them with independently verified game
process identity. An acquisition can refuse when either controller is
unavailable, identities or tracking scope drift, or the override is busy.

OpenVR can report software devices through the same original calls. Accept
this reply as a bounded driver observation. Physical acceptance also
requires independent SteamVR driver evidence and game-world effects within
an owned session. The 250 ms bound is an acceptance check on returned reads.
It cannot interrupt a blocked OpenVR call. Concurrent provenance requests
can receive a busy refusal. The acquisition window does not certify a simultaneous
three-device frame, input consumption or pixels presented in a headset.

## Build and record evidence

Use the pinned Xmake 3.1.1 and x64 toolchain procedure in
[the decoder recipe](devbench-136-arraydecode.md). In the build environment
clear deployment/prebuilt SDK variables as described there. Build the
decoder controls, the stock native suite and the host. Run the actual native
suite and preserve DLL/PDB hashes, source receipts, logs and compiler identity.

On Windows x64 with Xmake 3.1.1, prepare the lock **before** the first
configuration. An unmodified upstream lock can cause Xmake to select newer
packages and repository revisions. Use a clean external v1.39.0 checkout.
Run this from its root after staging the source repairs, with the deployment
and prebuilt variables cleared. Keep the original and resulting hashes.

```powershell
$lockPath = (Resolve-Path ./xmake-requires.lock).Path
$original = [IO.File]::ReadAllText($lockPath)
if (!$original.Contains('#31fecfc4') -or !$original.Contains('#9c36f0a9')) {
    throw 'Expected the official Windows lock before Xmake configuration'
}
[IO.File]::Copy($lockPath, (Join-Path $PWD '../official.lock'), $false)
Get-FileHash ../official.lock
$expected = $original.Replace('#31fecfc4','#f56260b5').Replace('#9c36f0a9','#09c8c173')
[IO.File]::WriteAllText($lockPath, $expected)
xmake f -c -y -m releasedbg -a x64 --skyrim_se=y --skyrim_ae=y --skyrim_vr=y --skse_patch_safety=y --rex_ini=y --skse_xbyak=y --rex_json=n --rex_toml=n --tests=n
if ($LASTEXITCODE -ne 0) { throw 'Configuration failed' }
$actual = [IO.File]::ReadAllText($lockPath)
if ($actual.Replace("`r`n","`n").TrimEnd("`n") -cne $expected.Replace("`r`n","`n").TrimEnd("`n")) {
    throw 'Unexpected dependency changes. Review the lock before building.'
}
Get-FileHash -LiteralPath $lockPath
```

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

On the same optional composition, `vrTrackedSet.driverProvenance` advertises
`devbench.input.vrDriverProvenance/1`. Call `observeDriverProvenance` with the
same `device` and 32-character lowercase `nonce`, plus the exact installed
SteamVR `driver` name. This operation resolves the registered driver handle
and compares it to the successful original parent-driver property for the
headset and both controllers at both acquisition boundaries. A successful
sample adds the driver name to the top-level reply and to each role's
`driverReported.parentDriver`. Raw handles are local to the observation.
Use the same process, scene and independently verified mapped driver when
evaluating the sample. The legacy capability and wire response remain
available on the composition.
