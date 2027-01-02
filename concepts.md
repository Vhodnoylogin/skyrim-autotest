# Skyrim Autotest concepts

Autotest lets a person or a model answer a question about a running game with reproducible evidence. A command being accepted proves delivery. A fresh observation of its effect establishes the result.

These are enduring responsibilities and acceptance questions. They describe the intended product, including capabilities still being built. See [goals](goals.md) for delivery status and [live evidence](development/docs/native-live-acceptance.md) for tested scope. A module is a responsibility and need not be a separate binary.

## Who controls a session?

The user or model chooses a test, source profile and restart policy. It reserves the shared resources through Launch Queue and asks the manager through Bridge to prepare a disposable copy, launch and restore. The in-game plugin lives only as long as that game process. After a restart the controller obtains a fresh binding and verifies the world again.

| Module | Purpose | How to judge it |
|---|---|---|
| Launch Queue | Give one requester exclusive use of conflicting resources across managers and games. | A second requester waits through preparation, restarts and recovery. An unowned game, download or uncertain manager state prevents handoff. |
| Manager adapter and Bridge | Translate preparation, launch, status, checkpoint and return into manager operations. Bridge verifies providers, order, deployment and restoration. | The same scenario can use different supported deployment tools without their names or paths in game actions. A lost response is reconciled by operation ID. Unknown ownership preserves the environment for recovery. |
| Session binding | Limit control to the game actually launched for this test. | An unrelated process, stale launch or reused PID cannot consume a grant. The game never needs manager credentials. |
| Result storage | Preserve evidence and test saves independently of disposable profiles. | A verified save pair remains readable after restoration. An incomplete pair cannot authorize cleanup. Results live outside product files and shared Overwrite. |

Manager independence requires an adapter for each supported manager. MO2 owns VFS and deployment details through its Bridge. Vortex needs its own equivalent provider. A successful MO2 run says nothing about Vortex readiness.

## In-game core

| Module | Purpose | How to judge it |
|---|---|---|
| Game adapters | Isolate engine APIs, SKSE, DevBench, UI variants and runtime differences behind typed actions. | A missing engine feature disables only dependent actions and explains why. Shared scenarios contain no engine addresses. |
| Main menu | Continue, load a specific save or start a new game. | Verify the resulting world and a distinguishing marker of the requested save. Selecting a button alone is insufficient. |
| Vanilla introduction | Reach a playable vanilla start without waiting for the opening sequence. | Check quest stage, available controls and expected scene. A visit to a test cell or alternate start does not qualify. |
| Character creation | Use the available editor to select name, race, sex and appearance. | Compare the preview, accepted actor and reloaded character. A default confirmation proves only that the editor closed. |
| Character control | Move, orient, interact and release inputs predictably. The open VR driver supplies virtual head and hand poses and buttons. | Measure displacement or interaction in the world, detect obstruction and return to neutral even on cancellation. Separate virtual and physical headset evidence. |
| Spatial observation | Answer where a reference is and what shape its loaded model currently has. | Apply the two independent tests below to a player, another actor or a placed object, subject to available geometry. |
| Inventory | Inspect, transfer, equip and use items. | Compare identities, counts and equipped slots before and after. A repeated request must not duplicate a mutation. |
| Windows and notifications | Understand menus, dialogues and transient messages, including vanilla, SkyUI, MCM and supported custom interfaces. | Capture visible text, choices and enabled states. Distinguish the UI provider from the triggering plugin. Report unknown origin when evidence is insufficient. Never dismiss an unknown prompt blindly. |
| Scenario engine | Run an ordered, model-authored sequence with prerequisites, deadlines and checks. | Identify the first unmet expectation, retain observations and stop dependent writes. A restart invalidates earlier scene handles. |
| Agent interface | Expose available actions and decisions in a compact, machine-readable form. | Script and agent use identical arguments, units, permissions and outcomes. Each compact result can be traced to detailed evidence. |
| Assisted interaction | Let a person take control, clarify a choice and resume in text. Speech Broker can supply an optional voice channel. | Text works without audio. Expired replies cannot act. Recheck the scene after handoff and confirm consequential actions independently. |
| Telemetry | Make every run explainable at selectable detail levels. | Correlate events by run, process, frame or timestamp. Show sample gaps and overhead. Missing measurements never count as zeros. |

### Two spatial questions

1. **Is it in place?** Compare reference position and rotation in a named cell or worldspace against a target with explicit units and tolerances. Keep the camera, first-person skeleton and rendered root separate from the reference.
2. **What shape does it have now?** Capture bones and mesh vertices in a named coordinate system at a known animation or physics phase. Compare landmarks, distances and deformation against a baseline. State whether vertices are rest, skinned or final deformed data. If GPU deformation is inaccessible, leave final shape unknown. Geometry alone cannot establish lighting or material appearance.

## Optional extensions

| Module | Purpose | How to judge it |
|---|---|---|
| Physics | Inspect and selectively control Havok, CBPC and SMP with its Bullet backend. | Identify the actual CPU or GPU path and sample phase. Compare motion with controlled inputs and restore changed settings. Basic geometry remains available without Physics. |
| Video | Correlate gameplay footage with observed events. | Check the intended game window or VR mirror, decoded duration, timestamps and dropped frames. Probe FFmpeg, FFprobe and encoder availability. Missing recording support leaves ordinary scenarios usable. |
| Route benchmark | Compare repeatable journeys in Riften, Whiterun and Winterhold. | Verify route checkpoints, weather, warmup and frame times. Separate camera flights from actual walking. Reject incomplete routes from comparisons. |
| Stress benchmark | Find the load at which responsiveness or stability deteriorates. | Increase a measured workload in bounded steps, record failure thresholds and remove owned fixtures. An empty scene cannot pass as a stress test. |

## Reviewing a change

Start with the question the user needs answered. Record the initial state, requested action, independent observation and return to baseline. Distinguish passed, failed, unavailable and inconclusive results. A successful game exit alone cannot prove the scenario or the restoration.
