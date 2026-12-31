# Ownership, upstream scope and credits

Our code: standalone executor, independent guardian, scenario/order handling,
physical file-frame client/protocol and driver transformation/build recipe.
World-state observation is maintained in this repository under
`development/plugins/world-observer`, including its MIT license, build recipes
and original history. MO2 API Bridge is a separate project by this owner.
MO2, Root Builder, Skyrim VR, SKSEVR, SteamVR/OpenVR, DevBench, VRIK and HIGGS
are independently maintained third-party dependencies/test subjects.

The automation backend is derived at build time from DubiousDuo's Devkit driver
fork of ar-zadeh's original VR Emulator Driver. It is one emulator implementation,
not a second driver called after the original. The Devkit AHK frontend is an
optional external control interface; this executor does not require it.

On 2026-10-04, the Devkit author (DubiousDodo on Nexus; DubiousDuo on GitHub)
explained that a full automation API is outside the project's scope and allowed
maintenance/release of our own credited fork. Therefore this adapter is an owned
automation-backend candidate, not a temporary patch awaiting promised Devkit API
implementation. The historical qualified file protocol is retained in frozen
platforms. Source protocol v2 adds versioned ownership, sequence/command ACKs and
monotonic leases; its native harness passes, with live-game qualification pending.
Current tests assert observed game outcomes; a driver ACK alone cannot prove them.
The author plans installer extraction/version verification changes, rather than
adopting the full requested automation contract. Planned changes are not treated
as available installed behavior.

Source: [author reply](https://www.nexusmods.com/skyrimspecialedition/mods/191452?tab=posts#comment-176787264).

Credits and provenance:
- [DubiousDuo / DubiousDodo](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit): Devkit driver fork and setup/frontend work.
- [ar-zadeh](https://github.com/ar-zadeh/VR-Emulator-Driver): original virtual HMD/controller emulator.
- [Valve](https://github.com/ValveSoftware/openvr): OpenVR SDK/sample ancestry and SteamVR runtime interfaces.
- [alandtse and DevBench contributors](https://github.com/alandtse/devbench): in-game automation transport and tools.

The MO2 VR core ships the compiled x64 adapter, its driver manifest and the
settings for the virtual headset. The archive preserves the Valve OpenVR
license in `licenses/virtual-vr/Valve-OpenVR.txt` and the credits in
`dependencies.json`. Keep the notices with the binary. The standalone source
kit keeps external build inputs in the configured runtime directory.

## Nexus Donation Points review, 2026-12-31

[Current downloads](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=files)
matched the Nexus VirusTotal SHA-256 links and passed ZIP CRC checks.

- 871632 Skyrim-Autotest-SE-AE-0.7.0.zip `0978299209118cfbc22cf184716086cecd023afaf1a8b8f1afe534e2257decf3`
- 871634 Skyrim-Autotest-VR-0.7.0.zip `fb34eca764d9597f64d2023c7dc8abbe00c70ff118d152200fb93e1d32e33de7`
- 871636 Skyrim-Autotest-Physics-0.7.0.zip `41de5db528feca98437e8e68c7d5ee8e337444aee115d9f399a77230adcccc13`
- 871637 Skyrim-Launch-Queue-0.6.0.zip `cd84906daec90fd0e9fcad9e3fd9b9d649766a7c418a31e61f6baceb1b3c7117`

Scope: published v0.7.0 and Queue 0.6.0 only. See the [Nexus rules](https://help.nexusmods.com/article/68-donation-points-system-terms-of-service).

- Queue and original Python, protocols and utilities: MIT. No Python runtime included.
- Both cores: MIT world reader, DevBench 1.44.0 API sources and LGPL-3.0-or-later texts. DevBench itself, SKSE, Address Library, MO2, Bridge, Root Builder, external speech tools and models are separate.
- World reader notices cover CommonLib, fmt, rapidcsv, spdlog, nlohmann/json and edition-specific hde64, OpenVR, DirectXTK/Math, Xbyak, SimpleIni and OBody API. Retain the MIT, BSD and other upstream notices as shipped.
- SE wait helper and Physics (CBPC, FSMP, Geometry, Havok): preserve CommonLib and FSMP GPL terms and exceptions, DevBench API terms, Bullet notice and CLAW attribution. The engines themselves are external. Keep [source and build instructions](https://github.com/Vhodnoylogin/skyrim-autotest/blob/v0.7.0/development/docs/native-dependencies.md) and [SDK pins](https://github.com/Vhodnoylogin/skyrim-autotest/blob/v0.7.0/development/tools/native/sdk-lock.json) accessible alongside binaries. GPL exceptions do not waive corresponding source obligations.
- Page: AI-Generated Content and AI Media. Codex contribution and promotional illustration disclosed. Dividers reference the same author's Body Pouches VR page (194796).

**Original 0.7.0 VR file (871634), superseded assessment.** The VR adapter uses GitHub Devkit dedb8ab33fc46b25ecee191f882951c064422505 and two files from that revision's null driver.zip. The Nexus AHK frontend is absent. The [Devkit Nexus permissions](https://www.nexusmods.com/skyrimspecialedition/mods/191452) disallow DP for its assets. The author reply above authorizes a credited fork but does not mention DP. The [later BSD tree](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/tree/0ce091e25dc908c62867c9f27f12d623a9485f4b) adds LICENSE.txt and changes three compiled C++ files and the driver ZIP. Do not assume identical coverage or treat Nexus terms as overriding an independent license. Confirm commercial or DP rights for the exact inputs, or replace them with verified licensed inputs and requalify the package before enrollment.

### VR 0.7.0 revision 2, 2026-12-31

[Adapter source and build guide](https://github.com/Vhodnoylogin/skyrim-autotest/blob/a9b1a2304caa93cb9c3501dfaebb5d7231c004da/development/docs/native-dependencies.md).
Only the VR core changes. The original SE/AE, Physics and Queue checksums and license review above still apply.

- [Devkit 0ce091e](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/tree/0ce091e25dc908c62867c9f27f12d623a9485f4b#license) declares BSD-3-Clause for the repository except its AHK frontend. The adapter uses the C++ driver and two settings files from that Git revision. Neither the Nexus frontend nor the upstream binary is distributed. The basis for commercial use is the GitHub license, independent of the Nexus fork reply.
- Retain Devkit-BSD-3-Clause.txt (exact LICENSE.txt) and Valve-OpenVR.txt in licenses/virtual-vr, including copyright, conditions and disclaimer. No endorsement is implied. The builder rejects a changed license file. Credits include DubiousDuo, ar-zadeh and Valve.
- Two offline builds produced driver_null.dll `111b19e74d370f23945316fc650b06f1e60d77252001b0a084b2e3bf7d0d6201`. Neither transformed frame handler calls the desktop input update loop. Runtime protocol v2 and both settings files are unchanged.
- VR ZIP SHA-256 `98fc342816daa4cefbfcb3bed21e7f9147cc6dd024f8ce6a0d359267953c6a7a`. Seven entries added or changed relative to 871634. World reader, API sources and other third-party notices are byte-identical.
- Nexus 872348 replaces archived 871634. VR 1.4.15 with DevBench 1.44.0 and Launch Queue 0.6.0 passed 31 checks in 20261231-040546-ee5c2f and 47 in 20261231-041358-e251c9. Both game exits were normal. Between these runs 20261231-040925-49f1cb was blocked before SKSE when SteamVR Room Setup disconnected without a recorded reconnect. All three restored with unchanged saves. Nexus Mod Rewards showed Opt Out and 100% for mod 194830 after enrollment.

- Nexus 872616 supersedes 872348. The VR core and manifest now report 0.8.0. ZIP SHA-256 08c67e3a4607e07d9ca2133d45aa54b16696cab3239841bc8f8954d74b7d188f matched the Nexus scan. Launch Queue 0.6.0 runs 20261231-111541-81fea3 and 20261231-111758-0330ca passed 31 and 47 checks before upload, both normal exits with unchanged saves and closed tickets.
