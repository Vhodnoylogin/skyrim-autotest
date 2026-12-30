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
    "id": "vortex",
    "goal": "Run scenarios via isolated Vortex deployment and verify recovery",
    "requestedOn": "2026-12-30",
    "gameVersions": [
      "SE/AE 1.7.104.0",
      "VR 1.4.15"
    ],
    "targetRelease": "0.8.0",
    "completedOn": "",
    "progress": "Interactive SKSE loader, queue and DevBench checks implemented on dev/vortex. Mock tests only. Live launch and recovery still open."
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
  }
]
