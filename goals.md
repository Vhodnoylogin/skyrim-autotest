[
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
    "completedOn": ""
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
    "goal": "Run scenarios via isolated Vortex deployment and verify recovery",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.9.0",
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
    "targetRelease": "0.9.0",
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
    "progress": "20261231-040925-49f1cb: vrmonitor launched Room Setup after calibration state 201. PID 38348 called VR_Shutdown 124 ms after connection. No reconnect before the 90 s deadline. SKSE was never dispatched. The earlier VR13b launch lost the game to late Room Setup.",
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
    "targetRelease": "0.9.0",
    "completedOn": "",
    "progress": "Discovery matrix includes 1.5.97, 1.6.640, 1.6.1170, 1.6.1179, 1.7.99 and 1.7.104. Earlier runtimes still require live validation with matching SKSE and Address Library."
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
    "acceptance": [
      "Keep scenario orchestration, agent interaction and reporting independent of game-specific SDKs and mod managers.",
      "Isolate runtime identification, capabilities, commands and observations behind game adapters. Keep SKSE bindings in the Skyrim adapter.",
      "Build and verify separate applications sharing the same core for Skyrim and a second game."
    ]
  }
]
