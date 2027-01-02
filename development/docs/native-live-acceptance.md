# Live acceptance on 2027-01-02

Both Skyrim editions passed with the exact private [native previews](native-preview-acceptance.md).
The shared Queue was temporarily migrated and returned to 0.6.0.
This is a test record. No release was published.

| Input | Revision | SHA-256 of archive |
| --- | --- | --- |
| Autotest SE/AE 0.10.0 | `2365215` | `f2088c8fc4fa5e80ddcf4b4cf9b8048aff217f20095965eeeccedff17c3112dc` |
| Autotest VR 0.10.0 | `2365215` | `118b63973a5321486815f17e7acb5e5ed308dd81b3ef4ae070716b580fabeebe` |
| Launch Queue 0.7.0 | `29227a0` | `2fe5a8f5a2c6f633ef74b1149a1fb6ae5f8521b562fec4f1cef23a0bb3b904b2` |
| MO2 API Bridge 3.0.0 | `7d09da5` | `b0720ee6b6caba91ed84972c2db0c35d3d22e8660576063d4492aea5883140ff` |
| MO2 Research 3.0.0 | `7d09da5` | `0685d1b3b1f2e8e2f9ca3d047142ce572eb2e7c2e4e59918d5ddad10b00910fc` |
| DevBench 1.46.0 | build 14600 | `49cbbac596ba1fda8649397b1049d399a357c99137431c54c5b96c41dc71771e` |

## Setup and scope

Each test used a fresh MO2 profile copy with no saves. Each package came from its own
archive. No test mod or diagnostic DLL supplemented the tested code. The external
Python test client made direct model calls to Bridge and supplied the scenario,
DevBench setup, save/load, exit and virtual input. The shipped in-game actions
and Queue ran as C++. These trials do not qualify a separate end-user controller.

* SE used SKSE64 2.3.1, Address Library 13, SkyUI 6.11 and Realm of Lorkhan 4.2.
  Root Builder 5.1.1 was passive. After the official masters and content,
  Realm loaded before SkyUI. The client entered QASmoke from the main menu.
* VR used SKSEVR 2.0.12, VR Address Library 0.328, VR ESL Support 1.3.2,
  Skyrim VR Tools 2.3 beta, SkyUI VR 1.2.2, VRIK 0.8.8, Crash Logger 1.25
  and Realm of Lorkhan 4.2. Root Builder 5.1.1 copied the root files.
  Realm, VRIK and SkyUI followed the masters in that order. The virtual
  driver came from the tested VR ZIP. The client completed calibration,
  chose New Game and accepted the current character in the stock creator.
* Both used the registered DevBench configuration with `alwaysActive` enabled
  for the trial and a verified original SHA-256. Bridge recorded the SE
  defaults rewrite and the known Skyrim plugin-list header rewrite. The
  original files were restored. Both games registered the Autotest tool.

## Completed runs

| Test | Run ID | Game PIDs | VFS checks | Protected configs | Loads | Exit codes |
| --- | --- | --- | ---: | ---: | ---: | --- |
| SE 1.7.104.0 | `20270102-145657-2af0ab` | 15124 → 24320 | 7/7 | 5 | 2/2 | 0, 0 |
| Virtual VR 1.4.15.0 | `20270102-150618-6fb9c3` | 23904 → 38644 | 16/16 | 23 | 2/2 | 0, 0 |

1. Resolve every Bridge operation by route, operation ID, instance and boot.
   Each run had one preparation, two launches, two checkpoints and one restore.
   The Queue bound each process to the same run and lease using PID, exact
   creation time, image and loader ancestry. Each restart had a new plugin session.
2. Verify the menu, then read `inspect.scene`, `object.pose`, `model.node`,
   `ui.menu` and `inventory.count` from the loaded world. Compare compact
   responses with raw receipts. The agent used the live pose to choose a
   root-node read before the restart and an inventory count afterwards.
3. Request `inventory.add` without permission. Both instances returned
   `writeNotPermitted` with no change. Authorize one agent write and one
   script write. Replay each request and verify the same result with no
   extra item. Save after each increase of item `0x0006F993`.
4. In the running process, load the first save and verify one item. Exit,
   checkpoint, relaunch and load the second save. Verify two items. Both loads
   in each edition rejected requests for the previous generation. The client
   checked lengths and SHA-256 of four ESS/SKSE pairs and submitted receipts
   before Bridge removed the test profiles. The four pre-existing save roots
   in each edition retained their original digests.

## Recovery and rollback

* Initial SE run `20270102-145400-ebb047` stopped at the achievements warning.
  A replacement client verified the original process, lease, boot and exact
  dialog before completing the pending load without another launch or load.
  The game exited with code 0. The manager's exit was observed by identity
  after reconnection. Its exit code was unavailable.
* Initial VR run `20270102-150345-e2c9a8` timed out in the in-game calibration
  menu and exited with code 0. The clean retry used one publisher for virtual
  pose and trigger input. Both game processes progressed to the main menu.
  Menu transitions were observed independently of driver acknowledgements.
  Each cold start had three transient `unrelatedProcess` refusals on bind.
  Only binding was retried. No second launch request was issued for that process.
* All six native tickets closed. The broker exited normally. The original
  Queue 0.6.0 installation matched all 27 files and the ordered history of
  2,299 closed entries. The original Autotest 0.9.0 installations matched
  214 and 237 files. Bridge and Research returned to build `358ecf1` with
  37 matching files per stand. Profile files, INI settings, Overwrite, logs,
  documents, SteamVR and the VR deployment were verified after return.
  The original 101 deployed files, all 110 root files, three shader cache
  files and both Root Builder data files matched.

The private evidence file `live-acceptance.json` next to the tested ZIPs has
SHA-256 `8640022ac94203e6a47bdab3d2410085201eb7baad773818c4060fc3da387500`.
It includes dependency archive hashes, selected content digests, load order,
VFS outcomes, process checks and save hashes. No owner keys, credentials or
game saves are checked into the repository.

## Remaining coverage

Physical VR, older runtimes, RootDNA, File Watchdog, absence of a root
manager, live Vortex and competing manual sessions were outside this run.
The [offline tests](native-preview-acceptance.md) cover injected lost replies
and replacement server boots. Neither fault was forced on a live manager.
The VR controller check establishes startup progress only. A pose and a
node transform do not establish the final mesh shape. Any change to the
archive bytes requires retesting the affected cases.

## RootDNA and File Watchdog, 2027-01-02

Autotest 2365215, Queue 29227a0 and Bridge 7d09da5 used the same candidate archives as the previous run. DevBench 1.46.0 used a separate protected settings mod with alwaysActive enabled and an empty initial Overwrite. No staged resources. Root Builder was physically absent from both test plugin directories throughout gameplay. Only the separate regular VR manager used it to withdraw and restore OCU around the trial.

| Runtime | Run | Game PIDs | VFS | Protected configs | Files sorted per exit |
|---|---|---|---|---|---|
| SE/AE 1.7.104.0 | 20270102-153958-4cd769 | 24212 → 3028 | 7/7 | 6 | 2 + 2 |
| Virtual VR 1.4.15.0 | 20270102-154419-46b660 | 27156 → 42660 | 16/16 | 24 | 5 + 5 |

Use the package install roots root_dna and file_watchdog. The first SE preparation refused noncanonical folder names before launch. RootDNA 1.2 reports 2.0.0. SE used two SKSE hard links. The first VR preparation with 17 hard links failed before launch with "Unsafe input file path". The 14 JSON files in bindings had multiple links while configuration protection requires unique files. The successful RootDNA definition used one directory junction for bindings and three SKSEVR file links. All 17 original files remained present and protection stayed enabled. Individual hard links for those JSON files remain unsupported in this setup.

Both editions verified scene and node observations, inventory changes from zero to one to two, first save load before restart and second after restart, with a live agent choice in each process. All four game exits were zero. Checkpoint evidence reported verified sorting on every exit. All eight ESS and SKSE result files matched their recorded sizes and SHA-256. Original profiles, settings, saves, Overwrite, deployment and Queue 0.6.0 with 2299 historical entries were checked after return. This does not qualify a physical headset or a manager-free deployment.
