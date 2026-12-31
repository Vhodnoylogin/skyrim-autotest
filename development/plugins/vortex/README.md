# Vortex deployment inspection (experimental)

This extension inspects an existing deployment and can request an interactive SKSE launch.
Use a disposable instance for evaluation. The implementation targets the
Vortex 2.9.1 extension API. Only mock-store and local filesystem tests have
run so far. No changes to the default MO2 launch path are required.

Load the contents of src/main as a Vortex extension and choose **Inspect
Skyrim deployment**. Select a private directory for the JSON inventory.
The inventory includes your game path, profile and enabled mod IDs.
For ordinary Data deployments, verify the bytes independently with

    python -m skyrim_autotest vortex-inspect inventory.json --edition se --game "D:\Games\Skyrim Special Edition" --profile PROFILE_ID --plugins "D:\TestProfile\plugins.txt"

Use the profile ID in the export. The CLI verifies listed file hashes and compares the order of explicit starred entries in the supplied plugins.txt. Implicit masters are outside this check.
It cannot attest to an active profile, exclude unmanaged files, or prove
that plugins.txt, INIs or saves are isolated. Never treat the inventory as
launch permission. Unsupported deployment types, merges and redirections
must be resolved separately. Do not purge a personal deployment to test this.

Run node src/test/check.js with a private TEMP and the common Python
test_vortex_inspect suite.

## Interactive launch preview

Use a freshly deployed, disposable profile named `Autotest - ...` with
profile-specific saves and settings, an empty Saves/<profile ID> directory,
a stock SKSE loader in the game root and DevBench 1.44.0 or newer in Data.
Only ordinary Data deployments are supported. Use a physical headset for
VR. Launch Queue users must start with the runtime idle. Keep the profile
and deployment unchanged until the game exits. Do not use an existing save.
Inspect the deployment first. From a private workspace run

```
python -m skyrim_autotest vortex-launch inventory.json --edition se --profile PROFILE_ID --game "D:/Games/Skyrim Special Edition" --session "D:/Runs/new-session"
```

The session path must be new. Select **Launch Skyrim Autotest** in Vortex
and choose that directory within five minutes. The client requests the
installed Launch Queue if present. The extension rechecks the deployment
and starts the edition-specific SKSE loader with the Vortex executable API.
Use --port for non-default DevBench ports. Wait for ready.json before using
DevBench. The client checks loader parent, game path, PID, edition and
version. It checks every explicit plugin against the full and light runtime lists, preserving order within each index space. Additional implicit files are outside this check. Exit through the game menu. Keep the console open until finished.json.

This preview does not create a profile, deploy mods, run arbitrary scenarios,
or roll back a changed deployment. A changed INI, new save, lost startup
receipt or process mismatch can require manual recovery. The session may
contain the private queue token. Do not share it. Check game and manager
state and restore changes before releasing an acquired ticket with the
documented Launch Queue recovery procedure. Do not launch twice.

## Disposable QASmoke checks (development preview)

Add --scenario smoke.json only for an unattended, dedicated test profile. The
client loads QASmoke from the startup menu, checks scene, state or mods, saves
scenario-result.json and requests qqq after the checks. A failed assertion
remains a failure even after a normal exit. Inspect exit.json and finished.json.
On a startup prompt or an uncertain process identity, recover manually. There
is no automatic deployment rollback. This path has only been tested offline.

```json
{"schemaVersion":1,"requireSaveCustody":true,"cell":"QASmoke","steps":[
  {"name":"Loaded","tool":"inspect","args":{"kind":"scene"},"assert":[{"path":"playerLoaded","equals":true}]}
]}
```
