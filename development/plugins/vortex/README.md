# Vortex deployment inspection (experimental)

This extension checks an existing deployment. It cannot yet launch Skyrim.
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
test_vortex_inspect suite. Before enabling launches, test deployment,
conflict resolution, active downloads, save isolation and rollback on
disposable instances of both editions under Launch Queue.

