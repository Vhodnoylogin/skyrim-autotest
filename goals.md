[
  {
    "id": "cbpc",
    "goal": "Prevent busy message queues from starving physics samples",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.8.0",
    "completedOn": "2026-12-30"
  },
  {
    "id": "skse-vr",
    "goal": "Identify and eliminate the native pre-window startup hang",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.8.0",
    "completedOn": ""
  },
  {
    "id": "video-vr",
    "goal": "Verify managed recording and timeline markers in the VR mirror",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.8.0",
    "completedOn": "2026-12-30"
  },
  {
    "id": "video-se",
    "goal": "Verify managed recording and timeline markers in SE",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.8.0",
    "completedOn": "2026-12-31"
  },
  {
    "id": "riften-se",
    "goal": "Record two clean Riften camera passes with engine frame times in SE",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0"
    ],
    "targetRelease": "0.8.0",
    "completedOn": "2026-12-31"
  },
  {
    "id": "riften-vr",
    "goal": "Obtain continuous VR samples on the Riften route without missing frame IDs",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "VR 1.4.15"
    ],
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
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
    "targetRelease": "0.8.0",
    "completedOn": ""
  },
  {
    "id": "nexus-dp-readiness",
    "goal": "Prepare Skyrim Autotest (Nexus 194830) for Donation Points opt-in without enrolling the account.",
    "requestedOn": "2026-12-31",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "",
    "completedOn": "",
    "progress": "Reviewed local 0.7.0 SE/AE, VR, Physics and Queue 0.6.0 packages. VR includes the Valve notice. Devkit dedb8ab33fc46b25ecee191f882951c064422505 predates the root BSD license file. Later BSD revision 0ce091e25dc908c62867c9f27f12d623a9485f4b changes driver sources. Confirm coverage of shipped code and settings before relying on the later license. See development/docs/ownership.md.",
    "acceptance": [
      "Match Nexus files to release hashes. Record original authorship, commercial license or explicit DP permission for each redistributed component and page asset. Distinguish external prerequisites.",
      "Resolve uncovered rights through documented permission, a licensed revision or replacement. Preserve attribution, notices and applicable source and rebuild access. Retest any changed archives.",
      "Verify page credits and permissions against the evidence and review eligibility in Mod Rewards. Leave enrollment to the owner."
    ],
    "rules": "https://help.nexusmods.com/article/68-donation-points-system-terms-of-service"
  }
]
