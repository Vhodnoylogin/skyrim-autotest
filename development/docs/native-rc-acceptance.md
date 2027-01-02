# Native candidate acceptance, 2027-01-02

Six cycles on the shared Windows test machine passed. Both editions used
the same Queue, Bridge and DevBench builds. This record qualifies the
following files for the configurations below. Release publication and
permanent installation still require the owner's decision.

| Archive | Source | Files in ZIP | SHA-256 |
| --- | --- | ---: | --- |
| Skyrim-Autotest-SE-AE-0.10.0.zip | `30efcc5` | 16 | `63a00c210b4f2ac2d1dbe7fe7488999af3c14c281a98e5b65a12a9e0649eae51` |
| Skyrim-Autotest-VR-0.10.0.zip | `30efcc5` | 23 | `038870182764e20cabd45f16645c055a676793fa18ab2564ea6a08034fc0a029` |
| Skyrim-Launch-Queue-0.7.0.zip | `c999995` | 6 | `41f31b527957473e3794ea32ac821825123ee8e49c3170f45bf96f0fa61040df` |

Companion inputs were MO2 API Bridge and Research 3.0.0 from `7d09da5`
and DevBench 1.46.0 build 14600. Their archive SHA-256 values, in order,
are `b0720ee6b6caba91ed84972c2db0c35d3d22e8660576063d4492aea5883140ff`,
`0685d1b3b1f2e8e2f9ca3d047142ce572eb2e7c2e4e59918d5ddad10b00910fc`
and `49cbbac596ba1fda8649397b1049d399a357c99137431c54c5b96c41dc71771e`.
The private acceptance.json digest is
`7ecb67a12d5ae8f058f125c7a6cb01520ada087930d1748b3daa9f00e9e4e259`.
It retains the file selections, mod priorities, plugin order, VFS evidence,
process identities, checkpoints and save digests. Do not distribute private
run data with the ZIPs.

## Real games

| Game | Root setup | Run | Game PIDs | VFS | Protected configs | Sorted per exit |
| --- | --- | --- | --- | ---: | ---: | --- |
| SE 1.7.104.0 | Preinstalled SKSE64 | `20270102-162123-832d43` | 44952 → 30692 | 7 | 6 | — |
| VR 1.4.15.0 | Preinstalled SKSEVR | `20270102-161321-397dc1` | 41812 → 44288 | 16 | 10 | — |
| SE | Root Builder passive | `20270102-162644-514089` | 36768 → 43148 | 7 | 6 | — |
| VR | Root Builder copy | `20270102-161831-101a84` | 26104 → 42356 | 16 | 24 | — |
| SE | RootDNA + File Watchdog | `20270102-162409-b74c24` | 35136 → 31796 | 7 | 6 | 2, 2 |
| VR | RootDNA + File Watchdog | `20270102-161605-9399c8` | 40912 → 26492 | 16 | 24 | 5, 5 |

* The two preinstalled runs had no Root Builder, RootDNA or File Watchdog
  in the test manager. SE used two existing SKSE64 files. VR used 17 files
  from the SKSEVR archive on a temporary, verified stock OpenVR base. The
  regular VR manager serviced its own deployment before and after this series
  under separate tickets. No games ran from that manager.
* The Root Builder 5.1.1 checks used the existing plugin with all 114
  distribution files matched to the original archive. For RootDNA 1.2
  (declared version 2.0.0) and File Watchdog 4.3.1, Root Builder was
  physically absent. RootDNA used two links on SE, three file links and a
  bindings directory junction on VR. Each Watchdog return was verified.
* The [test dependencies and load order](native-live-acceptance.md#setup-and-scope)
  were retained. Each run used an empty save directory in a clean profile
  copy, an empty isolated Overwrite and a separate protected DevBench
  configuration with `alwaysActive`. The test configuration added no game code.
  SE entered QASmoke from the main menu. Virtual VR used the shipped driver,
  calibration, New Game, the stock character creator with the current selection,
  and Realm of Lorkhan. A developer-side Python harness represented the
  external model client for Queue, Bridge, DevBench and virtual input.
  Neither game ZIP contains an executable launcher or Python files.

## What the checks established

1. All 12 games bound to the correct process, manager boot, profile, lease
   and launch operation. Each restart had a fresh session. The six actions
   ran across script and agent mode in each cycle. The agent used a fresh
   player pose to select a skeleton read, then verified inventory on restart.
   Compact and raw receipts matched. VR reported advancing frames. SE reported
   a monotonic sample time with a null frame number.
2. A write without permission failed in every cycle. Replaying each permitted
   command did not add another item. Counts changed from zero to one to two.
   The first save reloaded with one item and the second with two after restart.
   Stale generations were rejected. All 12 exits returned zero. All 24 files
   from 12 ESS/SKSE pairs matched recorded sizes and SHA-256 before return.
3. In each preinstalled run the client discarded responses for the first
   checkpoint, second launch and final return. All six results were recovered
   by GET with no repeated POST. After the lease returned, a new manager
   process caused `managerReplaced` and the prior heartbeat was refused.
   Explicit recovery was possible after full return. No game was crashed.
4. The first VR binding briefly returned `unrelatedProcess` during SteamVR
   startup in each VR cycle. The client waited and retried only the binding
   to that same launch. No extra game started and no other window was closed.
5. The shared Queue migrated once with no competing scheduler. Its journal
   contains ten closed tickets including two service operations and two
   preliminary trials. The previous files, 2,299 history rows and their
   digest matched after rollback to 0.6.0. The previous game mods, Bridge,
   profiles, saves, Overwrite, settings and logs matched both snapshots.
   SteamVR settings and driver files returned. The 110 shared VR files,
   three cache files and both Root Builder records matched.

## Independent checks and boundaries

The [build procedure](native-preview-acceptance.md#build) passed 14 native
CTest groups, 9 build/trace tests and 11 SDK tests. The hidden Dashboard,
16 concurrent clients, FIFO, crash recovery, cutover and rollback passed.
Three isolated Bridge modes recovered 18 discarded replies and detected
replacement of the test host. Another 48 offline reference-client checks
covered environment, capture protection, controller settings and calibration.
Those tests do not qualify live screenshot capture or imported saves.

A preliminary pair from `6251193` passed gameplay but contained incorrectly
encoded guide placeholders. Strict UTF-8 checks now cover both packaging
and extraction. Repackaging the final sources twice produced identical
ZIPs. Only the guides and their manifest entries changed between game
builds. Every cycle in the table used the corrected bytes.

The actual DLLs passed 40 isolated SKSE query cases. The SE DLL accepted
1.5.97, 1.6.640, 1.6.1170 and 1.7.104. Query acceptance alone says nothing
about address resolution, load or gameplay on the earlier versions. Physical
VR, older game installations, Vortex deployment and arbitrary root plugin
combinations remain outside this matrix. See the [migration notes](release-0.10.0.md).
