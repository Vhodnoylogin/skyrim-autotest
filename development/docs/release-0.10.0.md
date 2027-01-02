# Skyrim Autotest 0.10.0 and Launch Queue 0.7.0

## Who should upgrade?

This pair is for local Windows x64 testing with a model or another controller
that can use the Queue CLI, MO2 API Bridge 3.0.0 and the DevBench tool API.
Keep using the 0.9.0 environment if your workflow requires its bundled Python
launcher, MCP registration, scenario format, automatic VR staging or reports.
Those commands are absent from the native packages. Do not overlay one
installation on the other.

## What changed since 0.9.0 and 0.6.0?

* Autotest runs inside the game as a C++ SKSE plugin. A shared core validates
  a script or an individual agent step. The Skyrim adapter reads the scene,
  reference pose, node transforms, menu state and inventory. Adding an item
  requires a write permit and verifies the resulting count.
* Discover capabilities at runtime. A session identifies one game process.
  Generation changes invalidate old actions after a load. Compact and detailed
  receipts let the client check the same sample without repeating a mutation.
* The model controls startup and restart through Bridge. Bridge handles profile
  copies, providers, order, deployment, protected settings, checkpoints and
  return. The caller verifies saved pairs in its own results directory before
  releasing the copy. No root-management plugin is required for an already
  deployed game. Never combine Root Builder and RootDNA.
* Queue combines a native broker, CLI and read-only Dashboard in one program.
  It observes manager reservations, downloads, SKSE, game and SteamVR state.
  It serializes both editions, preserves history, requires explicit recovery
  after interruption and refuses unverified transfers. Active Vortex is a
  blocker. This release does not deploy or launch through Vortex.
* The virtual VR driver is bundled with protocol v2. The external controller
  supplies poses, button frames and cleanup. A physical headset and the
  older SE/AE runtime family have separate test coverage requirements.

## Upgrade checklist

1. Drain all callers and recovery on the existing scheduler. Keep the 0.6.0
   files and board. Back up profiles and settings. Leave manual games alone.
2. Install the matching Bridge and DevBench releases. Follow the Queue
   START-HERE guide for target selection, migration, broker startup and
   rollback. Install one game ZIP per edition as a new mod.
3. Follow [the native guide](native-actions.md). Start with a disposable
   profile. Inspect the catalogue, bind the process, verify the scene and
   try a read before granting a write. Menu navigation and save/load are
   separate DevBench operations. A Bridge checkpoint is not a game save.
4. Verify return, including original saves and configuration, before closing
   the ticket. For rollback stop the drained broker, use the 0.7.0 rollback
   command, restore the previous packages and confirm the original board.

## Tested builds

See the [six release-candidate checks](native-rc-acceptance.md) for exact
ZIP hashes and limitations. Tested with [MO2 API Bridge 3.0.0](https://www.nexusmods.com/skyrimspecialedition/mods/194799),
[DevBench 1.46.0](https://www.nexusmods.com/skyrimspecialedition/mods/181326)
and the [native Queue](../products/queue/README.md). The [Autotest page](https://www.nexusmods.com/skyrimspecialedition/mods/194830)
hosts the game and Queue downloads. See the [earlier live test log](native-live-acceptance.md)
for historical builds.
Use the SHA-256 list and acceptance record corresponding to the exact ZIPs.
Publication and production cutover are separate operator decisions.
