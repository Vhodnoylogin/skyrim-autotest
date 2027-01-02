[
  {
    "id": "product-layout",
    "product": "Repository",
    "goal": "Separate product code and tests from tools and documentation. Remove retired launchers, packagers, patch scripts and Polygon while preserving native modules, driver checks and historical evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "The development tree separates docs, tools and products. The baseline 0.10.0 VR archive and external driver matched their originals. The combined 0.11.0 tree at aadceb4 passed native builds, independent extraction and repeat packaging. Its SE and VR DLLs and the Queue 0.7.0 EXE have new hashes. The in-game record covers the original 4eddb7b packages only. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "cbpc",
    "goal": "Prevent busy message queues from starving physics samples",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-30"
  },
  {
    "id": "skse-vr",
    "goal": "Identify and eliminate the native pre-window startup hang",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "",
    "progress": "Three VR 1.4.15.0 processes reached the game on 2027-01-02. One stalled at in-game calibration after SKSE succeeded. Two completed the restart scenario. This does not rule out the historic pre-window hang."
  },
  {
    "id": "video-vr",
    "goal": "Verify managed recording and timeline markers in the VR mirror",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-30"
  },
  {
    "id": "video-se",
    "goal": "Verify managed recording and timeline markers in SE",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31"
  },
  {
    "id": "riften-se",
    "goal": "Record two clean Riften camera passes with engine frame times in SE",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31"
  },
  {
    "id": "riften-vr",
    "goal": "Obtain continuous VR samples on the Riften route without missing frame IDs",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "20261231-015535-13eca3",
      "20261231-020231-44fba1"
    ]
  },
  {
    "id": "vortex-inspect",
    "goal": "Verify exported Vortex file hashes and explicit load order in offline tests",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31"
  },
  {
    "id": "vortex-handshake",
    "goal": "Verify Vortex launch permission, profile checks and loader identity with offline tests",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "dev/vortex 03f9859",
      "dev/vortex a15df86"
    ]
  },
  {
    "id": "vortex-isolation",
    "goal": "Verify a dedicated Vortex instance with NXM registration disabled",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "Vortex 2.9.1, vxprobe31, associateNXM=false in renderer, unchanged NXM handler, both Skyrim configurations unchanged, queue closed"
    ]
  },
  {
    "id": "vortex-live-launch",
    "goal": "Launch both Skyrim editions through Vortex and verify live world reads and restoration under Launch Queue",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "vxse03 SkyrimSE.exe PID 42752, 154 deployed files, DevBench 1.44.0, Main Menu, exit 0, settings and NXM verified, ticket closed",
      "vxvr01 SkyrimVR.exe PID 13004, 154 deployed files, DevBench 1.44.0, CalibrationOptionMenu, exit 0, settings and NXM verified, ticket closed",
      "vxse06 SkyrimSE.exe PID 24808, 154 deployed files, DevBench 1.44.0, QASmoke twice, exit 0, settings and NXM verified, ticket closed",
      "vxvr02 SkyrimVR.exe PID 40508, 154 deployed files, DevBench 1.44.0, QASmoke twice, exit 0, settings and NXM verified, ticket closed",
      "Vortex 2.9.1 extension API, isolated copies, shared queue 0.6.0, SKSE 2.3.1 / 2.0.12, Address Library v13 / 0.328.0, stock SteamVR null driver, QASmoke 0x00032AE7. External harness handled configuration, ticket, scenario and recovery."
    ]
  },
  {
    "id": "vortex",
    "goal": "Run scenarios through a separate Vortex Bridge when available and verify deployment recovery without MO2",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "originalTargetRelease": "0.9.0",
    "targetRelease": "",
    "completedOn": "",
    "progress": "Live Vortex 2.9.1 API launch through SKSE confirmed on separate SE and VR copies. Both sessions loaded QASmoke via an external test harness using the extension API and the Autotest observer. Managed Vortex scenarios and automatic rollback remain open."
  },
  {
    "id": "assist",
    "goal": "Retire legacy assist with script and agent migration guidance",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "originalTargetRelease": "0.9.0",
    "targetRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "nexus-dp-readiness",
    "goal": "Verify Donation Points eligibility for Skyrim Autotest (Nexus 194830), update the VR archive and opt in once cleared.",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "",
    "completedOn": "2026-12-31",
    "progress": "Verified AI disclosure, credits and licenses. Rebuilt the VR adapter against BSD-3-Clause 0ce091e. Queued VR runs passed 31 and 47 checks. One separate pre-SKSE timeout is tracked under vr-room-startup. Replaced 871634 with 872348 (superseded by VR 0.8.0 file 872616) and confirmed Opt Out and 100% in Nexus Mod Rewards for 194830. See development/docs/ownership.md.",
    "acceptance": [
      "Match Nexus files to release hashes. Record original authorship, commercial license or explicit DP permission for each redistributed component and page asset. Distinguish external prerequisites.",
      "Resolve uncovered rights through documented permission, a licensed revision or replacement. Preserve attribution, notices and applicable source and rebuild access. Retest any changed archives.",
      "Verify eligibility in Mod Rewards and opt in only once all rights are established."
    ],
    "rules": "https://help.nexusmods.com/article/68-donation-points-system-terms-of-service"
  },
  {
    "id": "vr-room-startup",
    "goal": "Avoid unnecessary Room Setup waits during cold virtual VR startup while preventing a later SteamVR scene launch from displacing Skyrim.",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "",
    "completedOn": "",
    "progress": "20261231-040925-49f1cb: vrmonitor launched Room Setup after calibration state 201. PID 38348 called VR_Shutdown 124 ms after connection. No reconnect before the 90 s deadline. SKSE was never dispatched. The earlier VR13b launch lost the game to late Room Setup. 2027-01-02: the two cold virtual starts observed Room Setup before SKSE. The later in-game CalibrationOptionMenu required a controller press in VRPlayroom01. Two menu transitions then passed. This does not establish readiness without Room Setup.",
    "acceptance": [
      "Distinguish a pending calibration scene, a reconnect, a definitively finished scene and an already calibrated runtime. Keep ambiguous cases blocked.",
      "Verify multiple cold starts and process custody through Launch Queue. Do not change owner calibration or physical headset settings."
    ]
  },
  {
    "id": "se-runtime-capabilities",
    "goal": "Load on compatible SE/AE runtimes and gate only the operations requiring specific engine bindings",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE 1.5.x",
      "AE 1.6.x",
      "SE/AE 1.7.x"
    ],
    "originalTargetRelease": "0.9.0",
    "targetRelease": "0.10.0",
    "completedOn": "",
    "progress": "The actual 30efcc5 SE DLL accepted isolated SKSEPlugin_Query inputs for 1.5.97, 1.6.640, 1.6.1170 and 1.7.104 and rejected VR, editor and null inputs. Only 1.7.104 has live game evidence. Older runtimes still need matching game, SKSE and Address Library checks.",
    "product": "Autotest"
  },
  {
    "id": "bridge-environment",
    "goal": "Delegate Root Builder, RootDNA and File Watchdog integration to native MO2 API Bridge. Launch against a verified environment without requiring a root manager.",
    "requestedOn": "2026-12-31",
    "gameVersions": ["SE/AE", "VR"],
    "targetRelease": "",
    "completedOn": "2027-01-02",
    "progress": "Native client 8a3b60de46 with Bridge 3.0.0 e48c353 passed SE and virtual VR. Autotest initiates profile operations through Bridge. Bridge verifies activation, providers, VFS, deployment, original saves and configuration protection. Autotest binds game identities and preserves results. See development/docs/native-bridge-acceptance.md for exact builds and limits.",
    "acceptance": [
      "Bridge owns MO2 profiles, deployment, VFS checks and restoration. Launch Queue owns scheduling. Autotest consumes the readiness receipt for the requested session without inspecting manager internals or duplicating checks.",
      "Identify the running game and runtime. Support current versions and restrict only operations missing required capabilities. Report the reason for each unavailable operation.",
      "Run scripted and agent-driven tests and analyze results. Defer the semi-manual mode until Speech Broker is ready."
    ]
  },
  {
    "id": "bridge-gameplay-cycles",
    "goal": "Verify same-process loading, a real game restart, owned save collection and live agent interaction with the full native Bridge contract in both editions.",
    "requestedOn": "2027-01-02",
    "gameVersions": ["SE/AE 1.7.104.0", "VR 1.4.15"],
    "targetRelease": "",
    "completedOn": "2027-01-02",
    "progress": "Both editions passed the script and agent sessions via Launch Queue 0.6.0 on 8a3b60de46. Four archived loads verified, with two same-process loads and two process replacements. All four sessions restored. Both test installations and the main VR deployment returned to their previous state. See development/docs/native-bridge-acceptance.md.",
    "acceptance": [
      "Run through the shared Launch Queue in disposable test profiles and preserve original saves, profiles and game roots.",
      "Confirm the correct world and inventory after loading each save, prove process replacement on restart and verify the archived ESS and SKSE pairs.",
      "Run the agent over the actual game connection, use observations to choose actions and confirm deduplication and graceful exit.",
      "Keep generated results outside the installed packages and Overwrite."
    ]
  },
  {
    "id": "bethesda-shared-core",
    "goal": "Extract a shared test engine and build separate applications for Bethesda games.",
    "requestedOn": "2026-12-31",
    "gameVersions": ["Skyrim SE/AE", "Skyrim VR", "Other Bethesda games to be selected"],
    "targetRelease": "",
    "completedOn": "",
    "progress": "Isolation starts in 0.10.0 under game-adapter-boundary. A second game remains separate and unselected.",
    "acceptance": [
      "Keep scenario orchestration, agent interaction and reporting independent of game-specific SDKs and mod managers.",
      "Isolate runtime identification, capabilities, commands and observations behind game adapters. Keep SKSE bindings in the Skyrim adapter.",
      "Build and verify separate applications sharing the same core for Skyrim and a second game."
    ]
  },
  {
    "id": "video-package",
    "goal": "Package and qualify the standalone Video recorder on both editions",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.1.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "20261231-122214-2c49da",
      "20261231-122734-143a62"
    ],
    "product": "Video"
  },
  {
    "id": "riften-package",
    "goal": "Qualify the paired Riften archive using the released core on both editions",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.1.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "20261231-123926-1c441d",
      "20261231-123305-ad2160"
    ],
    "product": "Benchmark"
  },
  {
    "id": "stress-package",
    "goal": "Measure bounded chicken and cheese batches in fresh QASmoke worlds",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.1.0",
    "completedOn": "2026-12-31",
    "evidence": [
      "20261231-130313-83febc",
      "20261231-131540-d6959a",
      "20261231-130559-c39b15",
      "20261231-131006-77f5f5"
    ],
    "product": "Benchmark"
  },
  {
    "id": "stress-empty",
    "goal": "Benchmark humanoid dummies and objects on an empty plane and identify a performance threshold",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.4.0",
    "completedOn": "",
    "product": "Benchmark"
  },
  {
    "id": "devbench146-install",
    "product": "Autotest",
    "goal": "Install DevBench 1.46.0 as a separate mod on SE and VR Test. Verify all seven files per installation and enable in both Autotest and Observers profiles.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "archiveSha256": "49cbbac596ba1fda8649397b1049d399a357c99137431c54c5b96c41dc71771e",
    "dllSha256": "cbd5771927c4d3eed3f36788f4575f7b529d55e8377a38e5a3eb753792351e21",
    "evidence": [
      "devbench146se",
      "devbench146vr"
    ]
  },
  {
    "id": "devbench146-compat",
    "progress": "DevBench v1.46.0 (797b52b14e94bd6a39a9efb8cfea410bbed757eb) SDK header and implementation matched 1.44. Both games exposed the registered Autotest tool, health and native actions before and after restart. Bridge verified the registered config and restored both originals, including the SE defaults rewrite. This test does not change minimum requirements.",
    "product": "Autotest",
    "goal": "Compare 1.44 and 1.46 API, extensions, settings writes and health. Qualify on both editions before changing minimum requirements.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "launcher-contract",
    "progress": "Bridge 7d09da5 recovered 18 deliberately lost responses across three isolated lifecycle modes. Live SE and virtual VR each reconciled discarded replies to checkpoint, second launch and restore via GET. Starting a new MO2 process after the lease returned invalidated the old grant. Both tickets required recovery. The previous live test also rejoined an interrupted client on the same boot. Vortex deployment is a separate provider.",
    "product": "Autotest",
    "goal": "Agree on a manager-neutral lifecycle with Bridge. Test discovery, preparation, launch, observation, checkpoint, restoration, boot changes and crash recovery. Isolate MO2 specifics and keep Vortex deployment outside Autotest.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "native-cycle",
    "progress": "The 0.10.0 C++ DLLs ran the same six actions in SE 1.7.104.0 and virtual VR 1.4.15.0. Both modes, compact responses, raw receipts, permission checks, duplicate commands and stale generations passed. The external test client called Bridge for two launches per edition and used DevBench for startup, saves, loads and exit. The packages contain no Python or Autotest EXE. See development/docs/native-live-acceptance.md.",
    "product": "Autotest",
    "goal": "Build an in-game C++ core, game and transport adapters, action catalogue, JSON scenarios, deadlines and receipts. The model uses Bridge directly for preparation, launch, restart, recovery and post-exit operations. No Autotest EXE or mandatory Python in this path.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "paired-bridge",
    "progress": "On 2027-01-02 Autotest 2365215, Queue 29227a0, Bridge + Research 7d09da5 and DevBench 1.46.0 passed SE 20270102-145657-2af0ab and virtual VR 20270102-150618-6fb9c3. Four exits with code 0, four verified loads and checkpoints, eight save files, two restored test stands. The initial SE trial rejoined its own session. Qualification is limited to these packages and Root Builder profiles. Publication remains a separate owner decision.",
    "product": "Autotest",
    "goal": "Jointly qualify exact Autotest SE/VR and Bridge + Research 3.0.0 packages. Verify restart, owned saves, agent, menu, VFS and recovery. Coordinate publication only after owner approval.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "manager-matrix",
    "product": "Autotest",
    "goal": "Verify Bridge readiness with Root Builder, RootDNA, File Watchdog and no root manager where supported. Keep deployment logic in Bridge.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Six live cycles with the same 30efcc5, c999995 and 7d09da5 archives. Verified preinstalled SKSE without any root plugin, Root Builder 5.1.1 separately and RootDNA 1.2 with File Watchdog 4.3.1 separately on both editions. All 12 game exits zero, 12 loads and 24 files verified, 69 VFS checks. See development/docs/native-rc-acceptance.md."
  },
  {
    "id": "rootdna-fw-se",
    "product": "Autotest",
    "goal": "Run the native scenario and agent on SE/AE 1.7.104.0 with RootDNA and File Watchdog together, Root Builder absent from test MO2. Verify actual deployment, VFS, Watchdog routing, save and restart, original settings and queue restoration.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Requalified 30efcc5 with 7d09da5 and c999995 in 20270102-162409-b74c24. Two SKSE64 hard links, 7 VFS checks and 6 protected files. Two Watchdog files sorted after each of two clean exits. Both saves and both modes verified. Original profiles, settings, root files and Overwrite returned.",
    "archivesSha256": {
      "RootDNA 1.2": "8752109e479b7b61cf316e4a38f98d884552d1fb5ae736da41143ab52e1bc914",
      "File Watchdog 4.3.1": "94ab6f459768cf7d62294d663d84a42ecbda4bbb8302347f6e63e46255358535"
    }
  },
  {
    "id": "rootdna-fw-vr",
    "product": "Autotest",
    "goal": "Run the native scenario and agent on VR 1.4.15 with RootDNA and File Watchdog together, Root Builder absent from test MO2. Verify actual deployment, VFS, Watchdog routing, save and restart, original settings and queue restoration.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Requalified 30efcc5 with 7d09da5 and c999995 in 20270102-161605-9399c8. Three hard links plus the bindings directory junction, 16 VFS checks and 24 protected files. Five Watchdog files sorted after each of two clean exits. Both saves and agent observations verified. Original profile, driver, shared deployment and settings returned.",
    "archivesSha256": {
      "RootDNA 1.2": "8752109e479b7b61cf316e4a38f98d884552d1fb5ae736da41143ab52e1bc914",
      "File Watchdog 4.3.1": "94ab6f459768cf7d62294d663d84a42ecbda4bbb8302347f6e63e46255358535"
    }
  },
  {
    "id": "game-menu",
    "product": "Autotest",
    "goal": "List saves, continue, select, load, start new, return to menu and quit with transition evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "Candidate 4eddb7bd88. SE 20270102-210628-934192 and virtual VR 20270102-211612-f60ca1 selected the older save by file number after restart and rejected confirmation of the other save. SE 20270102-211002-26e731 and virtual VR 20270102-211953-524da3 used Continue and loaded the newer one. Proved New, in-game load, two different inventory counts, return to menu, quit and both checkpoints on the same lease. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "intro",
    "product": "Autotest",
    "goal": "Detect vanilla and alternate starts. Skip cart or intro to creator or gameplay and prove quest, scene and input state.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "Candidate 4eddb7bd88. SE 20270102-211002-26e731 and virtual VR 20270102-211953-524da3 reached HelgenKeep01 after the native skip. Autotest restored MQQuickstart to zero in the editor. The MQ101 stage was 1000 with completion still false. SE 20270102-211248-a89db1 and virtual VR 20270102-212246-90af23 used normal New, preserved the Realm of Lorkhan start and verified RealmLorkhan after both loads. Cross-checked four control flags through Papyrus. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "creator",
    "product": "Autotest",
    "goal": "Discover vanilla, RaceMenu and VR editor capabilities. Select sex, race, name, sliders and presets. Compare before and after confirmation.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "Candidate 4eddb7bd88. SE 20270102-211002-26e731 and virtual VR 20270102-211953-524da3 exposed the stock editor with 10 races and 47 sliders. SE 20270102-210628-934192 exposed 194 RaceMenu controls. Verified race, sex, built-in preset, weight, name and appearance fields after confirmation, load and restart. Refused stale and out-of-range edits. The optional VR RaceMenu VR 2 exit fault is tracked separately in interaction-tests.md. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "interfaces",
    "product": "Autotest",
    "goal": "Read and act on dialogs, NPC choices and HUD history. Support Scaleform, SkyUI, MCM and SKSE Menu Framework (Nexus 120352). Verify close and report inaccessible controls.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "Candidate 4eddb7bd88. SE 20270102-210628-934192 and virtual VR 20270102-211612-f60ca1 verified SKSE Menu Framework, HUD history, Papyrus and native messages, SkyUI MCM with 20 options, stale input refusal and a conversation with Hulda through topic selection, a verified pause and resumption of input, and closure. VR also checked the tutorial and a transparent closed panel. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "message-origin",
    "product": "Autotest",
    "goal": "Distinguish initiator, message record, overrides and UI provider. Test vanilla, Papyrus, SKSE and unknown sources with evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "progress": "Candidate 4eddb7bd88. SE 20270102-210628-934192 and virtual VR 20270102-211612-f60ca1 separated the native test callback from its successor and left an uncorrelated caller unknown. SE 20270102-211248-a89db1 and virtual VR 20270102-212246-90af23 resolved the Realm of Lorkhan override of Skyrim.esm 000947D2. A matching form, callback and movie do not prove who initiated the call. The adapter leaves initiator and uiProvider null. See development/docs/acceptance-0.11.0.md.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "control",
    "product": "Autotest",
    "goal": "Unify locomotion, camera, jump, crouch, swim, mounts, combat, spells, fast travel, object use and VR hands including recorded input. Separate simulated input, game API and forced setup.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "navigation",
    "product": "Autotest",
    "goal": "Reach objects, actors and waypoints by actual movement with obstacle, interruption and stuck recovery and arrival checks.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "inventory",
    "product": "Autotest",
    "goal": "Test player, NPC, container and trade flows with pickup, drop, transfer, use, equip and distinct enchanted or improved instances in vanilla, SkyUI and VR.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "skse-cosave-inventory",
    "product": "Autotest",
    "goal": "Provide a standalone read-only SKSE co-save inventory. Group by plugin serialization ID, record type and version. Report counts and payload bytes separately from headers. Reconcile the entire file size, fail explicitly on truncation and emit comparable JSON without interpreting mod-specific payloads.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "coreRelease": "0.11.0",
    "progress": "Save Inspector 0.1.0 for the 0.11.0 cycle includes a standalone C++ CLI and reusable static library SDK. Verified ZIP 1728ba06defaff9a2ab3ffce797f2e1e818ec96bd12d9dd07eac9be8b51c2ddd with 151 CLI tests, independent parsing of 30 SE and 17 VR co-saves and comparison of 23 pairs. The combined build reproduced the ZIP. An independent EXE and a test DLL both used the extracted SDK. No in-game dependency or mod-specific decoding.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "actor-morph-source",
    "product": "Autotest",
    "goal": "Expose repeatable per-actor evidence for stock OBody assignment changes and actual SKEE morph values, including presence, key attribution and provider continuity. Distinguish direct edits and unavailable evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "",
    "progress": "Read-only OBody API v1 and BodyMorph v5 already exist through inspect world_observer. Exercise an A to B to A round trip for player and NPC across transformation and load. Native control of OBody is outside this observation goal.",
    "completedOn": ""
  },
  {
    "id": "spatial-placement",
    "product": "Autotest",
    "goal": "Check reference XYZ, radians, scale, world, cell and identity against expected transforms and tolerances independent of camera, skeleton and rendering. Re-resolve identity after load. Distinguish absent 3D, cell detach, disabled, deletion flag, confirmed removal and unresolved references.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.13.0",
    "completedOn": ""
  },
  {
    "id": "spatial-shape",
    "product": "Autotest",
    "goal": "Move Geometry into core. Measure live shape without screenshots from bones, mesh vertices, normals, triangles, morphs and skinning. Compare distances, bounds, clipping and deformation. Distinguish GPU observation from estimates. Observe loaded shapes and materials per reference, including diffuse texture paths, and report NIF provenance only when observable. Re-resolve subjects after a load and check stability across samples.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.13.0",
    "completedOn": ""
  },
  {
    "id": "telemetry",
    "product": "Autotest",
    "goal": "Offer runtime-selectable essential, basic, standard, detailed and trace across all sessions with clocks, gaps, pre-error ring buffer and overhead measurements.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.13.0",
    "completedOn": ""
  },
  {
    "id": "text-assisted",
    "product": "Autotest",
    "goal": "Implement text-only prompts, readiness, control transfer, pause, cancellation, manual attachment and handback with bounded waits, transcript and duplicate protection. No speech dependency.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "agent-contract",
    "product": "Autotest",
    "goal": "Use one typed catalogue across script, agent, assisted and MCP. Discover capabilities, units and reasons, provide compact responses and linked raw evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "speech-channel",
    "progress": "Deferred. On 2027-01-02 the provider proposed a background C ABI on the already loaded game DLL with per-operation discovery. First-stage ASR and status alone cannot provide dialogue. No speech dependency or device activation in 0.10.0.",
    "product": "Autotest",
    "goal": "Connect optional Speech Broker after readiness and text parity. Follow the voice v1 acceptance contract.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "",
    "completedOn": ""
  },
  {
    "id": "native-complete",
    "product": "Autotest",
    "goal": "Remove remaining Python runtime requirements from the Autotest user distribution including MCP, reports and recovery. Keep optional SDK, developer tests and tools.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.15.0",
    "completedOn": ""
  },
  {
    "id": "stable",
    "product": "Autotest",
    "goal": "Verify clean install, upgrade, feature matrix, hardware and virtual VR, all modules, available launchers, stable public API, manuals and examples.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "1.0.0",
    "completedOn": ""
  },
  {
    "id": "demo",
    "product": "Autotest",
    "goal": "After principal issues are fixed, record installation, setup, execution, report and restoration. Include manager UI separately from game capture.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "1.0.0",
    "completedOn": ""
  },
  {
    "id": "queue-native",
    "progress": "C++ broker, CLI and Dashboard passed the six offline test groups, including mixed manager observations. On 2027-01-02 the shared host migrated from 0.6.0, closed six grants, bound six game processes and rolled back to the original 27 files and 2299 closed entries. MO2 live ownership and permits passed. Vortex remains observation-only and was not run on these stands.",
    "product": "Queue",
    "goal": "Develop C++ Queue 0.7.0 alongside Autotest 0.10.0. One native executable for scheduling, CLI and Dashboard. Observe MO2 and Vortex concurrently, require matching protocol versions, drain tickets and preserve history and recovery.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.7.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "game-adapter-boundary",
    "progress": "76 C++20 portable checks against a non-Skyrim game and 23 DevBench adapter checks ran without a game SDK. On 2027-01-02 real SE and VR adapters handled the shared catalogue, script and agent requests. Native game calls, engine units and thread dispatch stay in the Skyrim adapter. A second game is still tracked under bethesda-shared-core.",
    "product": "Autotest",
    "requestedOn": "2027-01-02",
    "gameVersions": ["Skyrim SE/AE", "Skyrim VR", "Future Bethesda games"],
    "targetRelease": "0.10.0",
    "goal": "All access to game functions from the new core crosses an injected game adapter. Isolate extender, transport and engine types. Build the core without a game SDK and run the same script and agent calls against a substitute game and Skyrim.",
    "completedOn": "2027-01-02",
    "acceptance": [
      "Core has no dependency on SKSE, CommonLib, DevBench, a launcher, Windows or a specific edition.",
      "Game-specific units, capabilities, identity, version restrictions and thread dispatch stay in adapters.",
      "Build tests with a non-Skyrim fixture and no game SDK. Build the real SE/VR libraries separately."
    ]
  },
  {
    "id": "queue-protocol",
    "progress": "On 2027-01-02 isolated tests passed 124 scheduler and 94 manager, dashboard and credential assertions. A private channel and database with 16 clients produced one grant, 8 deduplicated retries and 14 cancellations. Both broker restart and a changed manager boot blocked reuse until recovery. With Bridge model-d39e2555, each of the three runtime contracts passed two stand-in launches and an idle transfer. Reservation, download activity, settling and a changed download sequence blocked transfer.",
    "product": "Queue",
    "requestedOn": "2027-01-02",
    "gameVersions": ["SE/AE", "VR"],
    "targetRelease": "0.7.0",
    "goal": "Exercise native grant, wait, cancellation, recovery, reservation and fail-closed handoff with separate clients and verify no interaction with the live scheduler during development.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "native-preview-archives",
    "product": "Autotest and Queue",
    "requestedOn": "2027-01-02",
    "gameVersions": ["SE/AE", "VR"],
    "targetRelease": "0.10.0",
    "pairedQueueRelease": "0.7.0",
    "goal": "Build separate private test archives. Check versions inside the binaries, shared IPC sources, licenses, example commands and repeatable ZIP output. Exclude developer tools and Python. This is a packaging check only.",
    "progress": "Autotest 2365215 and Queue 29227a0. Two independent packaging runs matched. All 16 SE, 22 VR and 6 Queue files verified. Both games ship one matching command schema, no standalone Autotest EXE and no Python. See development/docs/native-preview-acceptance.md for hashes and limitations.",
    "completedOn": "2027-01-02"
  },
  {
    "id": "queue-admin",
    "product": "Queue",
    "goal": "Keep Queue administrative. Schedule declared resources, delegate a specific ticket to a local Bridge instance, enforce rights and wait for verified return. Bridge owns technical inspection, availability and integrity of the requested deployment.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.8.0",
    "progress": "Implemented local bridge-admission/1. Queue schedules declared conflicts, checks exact peers and records verified returns. Native Queue with isolated Bridge 02cf2a2e passed six game-probe launches and checkpoints across SE and both VR modes, 18 lost POST responses recovered via GET, three verified save-pair transfers to the client and three closed tickets. Rebuilt in the new source layout and repeated with private broker c743d528. Live qualification pending. The shared pool remains on 0.7.0.",
    "completedOn": ""
  },
  {
    "id": "queue-vortex-observer",
    "product": "Queue",
    "goal": "Register Vortex targets, retain archived observations, and require a live Bridge admission before accepting a game or deployment handoff. Delegate process and profile evidence to Bridge.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.8.0",
    "progress": "The current Queue registers Vortex targets and retains archived observations only. Bridge owns new technical evidence. A target is insufficient for live Vortex admission. Historical prototype d9f18f3, before the change to administrative Queue. Added history vortex with PID, creation FILETIME, image, initial parent evidence, matching targets and sample times. A private Windows process pair (atq08sensor01) recorded the parent and child with exact creation times and subsequent absence, with no verified launch or profile. Live Vortex integration remains pending. Offline checks cover child grouping, incomplete samples, PID reuse, concurrent installations, restart, pagination and preservation across rollback. Bridge 3.1.0 has no live profile, reservation or launch API. Treat unverified deployments as blockers and keep credentials and command lines out of observations.",
    "completedOn": ""
  },
  {
    "id": "queue-resources",
    "product": "Queue",
    "goal": "Acquire only resources the requested run needs. Allow a background Skyrim SE/AE test during an unrelated SteamVR game when their resources are disjoint. Report the specific conflicting resource, protect shared roots, manual sessions, input and benchmarks, and check fair scheduling and crash recovery.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.8.0",
    "progress": "The new administrative broker uses declared conflicts, opaque Bridge claims and FIFO among contenders. Technical checks and detecting manual use belong to Bridge. Concurrent headset play remains unverified. Historical prototype d9f18f3, before the change to administrative Queue. C++ Queue 0.8.0 uses operation-specific reservations and physical directory IDs. Verified 7 CTest suites, 110 resource, 106 provider and 124 queue assertions, a real directory junction alias, reversible 0.7 migration and 16 clients. Private Bridge model passed 6 launches and 18 missing responses across SE and two VR modes with a simulated SteamVR session during SE, transfer, lease checks and recovery. In two virtual VR sessions the 0.8.0 library recognized 12 real SteamVR processes each. Background SE filtered only the registered runtime. Both full snapshots retained MO2 and Skyrim as conflicts. The same PIDs and creation times with an unmatched root blocked SE. Foreground and benchmark checks stayed blocked on the isolated runtime rows. No Windows focus guarantee at game startup. Live headset and simultaneous game acceptance pending. Round trip on private copies of the native board preserved 13 tickets, 103 events, 26 permits and 2301 legacy rows. All three originals unchanged. Repeated packaging and independent unpacking verified. Shared 0.7.0 unchanged.",
    "completedOn": ""
  },
  {
    "id": "physics-contract",
    "product": "Physics",
    "goal": "Unify Havok, CBPC and Bullet via SMP observers with typed capabilities and phase evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.8.0",
    "coreRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "physics-spatial",
    "product": "Physics",
    "goal": "Remove duplicate Geometry after core migration and expand contact, penetration and constraint measurements.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.9.0",
    "coreRelease": "0.13.0",
    "completedOn": ""
  },
  {
    "id": "physics-control",
    "product": "Physics",
    "goal": "Test supported solver controls, stepping, impulses, pause and restoration.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "coreRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "physics-gpu",
    "product": "Physics",
    "goal": "Investigate CPU and GPU SMP support, compare results and report unavailable measurements.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "coreRelease": "0.15.0",
    "completedOn": ""
  },
  {
    "id": "physics-stable",
    "product": "Physics",
    "goal": "Stabilize API and qualify supported engines together.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "1.0.0",
    "coreRelease": "1.0.0",
    "completedOn": ""
  },
  {
    "id": "addons-hub",
    "product": "Addons",
    "goal": "Plan separate Nexus hub, per-package license and redistribution review, reciprocal links and upgrade path. No publication without approval.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.1.0",
    "progress": "Nexus 207361 remains unpublished. The cover uses the core artwork and a distinct Plugin Hub label. Save Inspector 0.1.0 is Main Primary (875109), with manual download, the C++ SDK, usage instructions and a changelog. Nexus reported Safe to use for the matching ZIP. Physics 0.7.1 is in Old with a compatibility warning. Its copy on 194830 remains archived. Video, Riften and Stress prototypes stay off Nexus. Publication requires approval.",
    "completedOn": ""
  },
  {
    "id": "addons-api-pairing",
    "product": "Addons",
    "goal": "Qualify each add-on with its pinned native Autotest API. Check required actions, schemas, units, availability and actual results on SE/AE and VR. Reject incompatible combinations with a concrete reason. Keep the standalone save tool independent of installed game components.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.11.0",
    "completedOn": ""
  },
  {
    "id": "video-native",
    "product": "Video",
    "goal": "Build first public recorder directly in C++ using prior Python candidate for parity. Verify HWND, VR mirror, timeline, MP4, limits, long takes, quality and performance overhead.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.1.0",
    "coreRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "video-codecs",
    "product": "Video",
    "goal": "Build reproducible FFmpeg and ffprobe bundle with corresponding sources, notices and license review. Detect software, NVENC, AMF and QSV by encoding a sample. Configure bitrate, quality, size and FPS.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.1.0",
    "coreRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "video-sync",
    "product": "Video",
    "goal": "Optional game audio, telemetry sync, chapters, stills and automatic error clips.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.3.0",
    "coreRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "benchmark-native",
    "product": "Benchmark",
    "goal": "Unify Riften camera and bounded Stress as native tools. Requalify both editions and preserve frame-gap checks.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.1.0",
    "coreRelease": "0.12.0",
    "completedOn": ""
  },
  {
    "id": "city-routes",
    "product": "Benchmark",
    "goal": "Validate three routes each in Riften, Whiterun and Winterhold with real walking and free camera, controlled weather, speed, time and start. Check all 36 edition combinations.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.2.0",
    "coreRelease": "0.13.0",
    "completedOn": ""
  },
  {
    "id": "compare-runs",
    "product": "Benchmark",
    "goal": "Repeat and compare profiles and mod changes, segment times, percentiles, lows, instability, CPU/GPU/memory, graphs and HTML, JSON, CSV export.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.3.0",
    "coreRelease": "0.14.0",
    "completedOn": ""
  },
  {
    "id": "stress-scale",
    "product": "Benchmark",
    "goal": "Keep chicken and cheese tests, add physics workloads and bounded escalation with threshold detection and crash evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.4.0",
    "coreRelease": "0.15.0",
    "completedOn": ""
  },
  {
    "id": "plain-root-se",
    "product": "Autotest",
    "goal": "Verify the preinstalled SKSE launch path with no Root Builder, RootDNA or File Watchdog on the test instance. Exercise both action modes, save, restart, load and return all originals.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Final 30efcc5 run 20270102-162123-832d43 with Queue c999995 and Bridge 7d09da5. Verified two preinstalled SKSE64 files, 7 VFS checks, two save pairs, both loads, both modes, exits 0 and complete return. GET reconciled three discarded replies. Manager replacement required recovery. The previous 6251193 test preceded an installation guide correction."
  },
  {
    "id": "plain-root-vr",
    "product": "Autotest",
    "goal": "Verify the preinstalled SKSE launch path with no Root Builder, RootDNA or File Watchdog on the test instance. Exercise both action modes, save, restart, load and return all originals.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Final 30efcc5 run 20270102-161321-397dc1 with 17 archive-verified SKSEVR files and 16 VFS checks. Both modes, two loads, two exits 0, three recovered responses and manager replacement passed. Restored the driver, profiles, 110 shared root files, three shaders, deployment records and Queue 0.6.0."
  },
  {
    "id": "queue-rc",
    "product": "Queue",
    "goal": "Build from the release branch, test CLI, Dashboard, concurrent clients, recovery and rollback with exact board history, then stage documentation and checksums.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.7.0",
    "completedOn": "2027-01-02",
    "progress": "Native 0.7.0 c999995 ZIP 41f31b52. Passed 6 CTest groups including the hidden Dashboard, 16 concurrent clients, isolated restart recovery, live process binding and two manager-replacement recoveries on the final pair. Verified all 10 closed tickets including preliminary runs and maintenance. Returned the 27 original files and 2299 matching history entries."
  },
  {
    "id": "autotest-rc",
    "product": "Autotest",
    "goal": "Prepare the paired SE/VR release archives from integrated sources with pinned licenses, installation, rollback and live evidence for the same archive bytes. Keep publication separate.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Autotest 30efcc5 SE/AE 63a00c21 and VR 03887018 passed two identical packaging passes, independent extraction, exact version, schema and guide checks. Six live cycles ran both modes with Queue c999995, Bridge 7d09da5 and DevBench 1.46.0. Publication tracked in native-delivery and nexus-delivery. Older SE games and physical VR have separate scope."
  },
  {
    "id": "native-delivery",
    "product": "Autotest",
    "goal": "Publish paired Autotest and Queue on GitHub and install with Bridge 3.0.0 on both test stations. GitHub v0.10.0 assets matched all three SHA256. SE 16/16, VR 23/23. Bridge reported 38/38 each. Queue imported 2301 notices and closed both install tickets.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02"
  },
  {
    "id": "nexus-delivery",
    "product": "Autotest",
    "goal": "Confirm Nexus delivery of both Autotest editions, Launch Queue and the main MO2 API Bridge package.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "0.10.0",
    "completedOn": "2027-01-02",
    "progress": "Owner confirmed all three uploads on Nexus 194830. Public summary, description, three file descriptions and both changelogs verified after reload. Queue notes preserve the historical Autotest 0.7.0 entry. Bridge team confirmed Main Primary 3.0.0 in the editor on 194799. Public visibility of Bridge and the separate Research update were not verified here."
  },
  {
    "id": "vr-driver-calibration",
    "product": "Autotest",
    "goal": "Compare the same save, tracking origin, height, head and hand poses, button transitions and timing on physical VR and virtual driver. Report offsets, jitter and sample loss separately from game actions.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "VR"
    ],
    "targetRelease": "TBD",
    "completedOn": ""
  },
  {
    "id": "vr-racemenu-restart",
    "product": "Autotest",
    "goal": "Recheck unattended VR restart when a different RaceMenu VR 2 build or a verified configuration becomes available. Confirm clean exits in the control without Autotest and the full editor and restart sequence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "TBD",
    "progress": "RaceMenu VR 2 0.1.125 reproduced the exit fault with and without the game plugin. See development/docs/interaction-tests.md. The stock editor passed.",
    "completedOn": ""
  },
  {
    "id": "message-attribution-proof",
    "product": "Autotest",
    "goal": "Correlate optional direct caller evidence and Bridge asset provenance with a live dialog. Verify independently sourced script and movie providers, including ambiguous or unavailable evidence.",
    "requestedOn": "2027-01-02",
    "gameVersions": [
      "SE/AE",
      "VR"
    ],
    "targetRelease": "TBD",
    "progress": "0.11.0 exposes the movie, callback module, editor action and candidate records. It cannot infer the caller or supplier from these fields alone.",
    "completedOn": ""
  }
]
