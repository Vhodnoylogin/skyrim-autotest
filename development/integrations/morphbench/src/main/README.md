# Optional Morphbench companion

Use `morphbench.offline/1` to attach file-based NIF/TRI observations to an Autotest report. It can run before a game test or against preserved inputs afterward. Run the companion explicitly from the operator or agent workspace. A game order cannot invoke it.

## Set up the external tool

Use Python 3.11+ for the companion and a separate clean Windows x64 copy of Morphbench. The verified public combination is [Application 0.8.8](https://github.com/Vhodnoylogin/morphbench/releases/tag/v0.8.8) and [Launcher v3](https://github.com/Vhodnoylogin/morphbench/releases/tag/launcher-v3). A locally staged Application 0.8.9 also passed the same checks. Use the public 0.8.8 archive for new installations.

Follow [Morphbench installation](https://github.com/Vhodnoylogin/morphbench/blob/v0.8.8/src/main/docs/install-layout.md) and initialize its default settings in that copy. Leave `pynifly` and `addonDirectory` empty in `app/morphbench.json`. The companion requires the structured deployment with its original app and runtime manifests, bundled Python and PyNifly, and no local add-ons or unlisted files. The runtime is obtained separately.

From the repository’s `development` directory, save a pin for the approved installation. Reapprove the manifests and settings when upgrading Morphbench.

```powershell
$companion = 'integrations/morphbench/src/main/run.py'
$tool = 'D:/Autotest-tools/Morphbench'
$work = 'D:/Autotest-artifacts/morph-check'
python -B -X utf8 $companion pin --tool-root $tool | Set-Content -Encoding utf8NoBOM "$work/morphbench.pin.json"
```

The `pin` command describes the files you acquired. Verify their origin independently before approval. Use a trusted copy of Morphbench and keep it idle while the companion runs. The `inventory-sha256-before-and-after` receipt confirms matching filesystem inventories at the two checks. It cannot detect files swapped and restored during execution or attest the bytes loaded in memory. Windows system libraries are outside the inventory.

## Collect evidence

Place the selected NIF and TRI under an input directory. Copy [strain.request.json](strain.request.json) to your test workspace and enter their relative paths and SHA-256 values, the morph selector, the amount, and the geometric strain threshold. `Get-FileHash -Algorithm SHA256` gives the input hashes. Use lower-case hex in the request. The output directory must be new, with an existing parent, and outside the installation and input directories.

```powershell
python -B -X utf8 $companion observe --tool-root $tool --tool-pin "$work/morphbench.pin.json" `
  --input-root "$work/inputs" --request "$work/strain.request.json" --output "$work/strain-evidence"
```

| Operation | Request fields after `schemaVersion`, `extension`, and `operation` |
| --- | --- |
| `summary` | `inputs` with both explicit file pins |
| `morphs` | `inputs` and optional `morph`. Omitting the selector lists morph statistics for all shapes. |
| `strain` | `inputs`, `morph`, `amount` between −16 and 16, and `threshold` between 0 and 10 |
| `runtime-physics` | No additional fields. Receipt has status `unavailable` and reason `runtime-physics-needs-game-evidence`. |

Attach the entire evidence directory to the report. It contains the original request, a versioned receipt, and the raw Morphbench output when returned and verified. The receipt records input pins, the tool version and manifest pins, and the raw output hashes. Preserve the separately acquired inputs if another agent needs to replay the observation. Exit code 0 means Morphbench returned a verified observation. Empty morph results represent zero matching rows. Set the test's acceptance criteria separately. Exit code 2 represents unavailable evidence or a refused request.

`strain` measures geometry from the files. A claim about CBPC or FSMP contacts, timing, or solver behavior still needs observations from the game and the active physics provider.
