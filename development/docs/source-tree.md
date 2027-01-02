# Source map

[Actions](native-actions.md) · [Rebuilds](native-dependencies.md) ·
[Release plan](release-roadmap.md) · [Concepts](../../concepts.md)

The first level under `development` separates shipped code and its tests
from developer tools and documentation. Build trees and generated packages
belong outside the checkout.

| Location | What belongs here |
| --- | --- |
| [products/autotest/core](../products/autotest/core) | C++ actions, measurements, execution and portable tests. Implement the game interface to target another game. |
| [products/autotest/adapters/skyrim](../products/autotest/adapters/skyrim) | SKSE plugin, Skyrim reads and input, SE and VR targets, provider contracts and version resources. |
| [products/autotest/adapters/devbench](../products/autotest/adapters/devbench) | Tool dispatch, events and DevBench host interaction. |
| [products/autotest/adapters/launch](../products/autotest/adapters/launch) | Verify the authority for this game process and action. |
| [products/autotest/adapters/vr](../products/autotest/adapters/vr) | Driver protocol, upstream source catalogue and driver lease tests. |
| [products/queue](../products/queue) | Standalone C++ broker, CLI, dashboard, target example and private process fixtures. |
| [products/plugins](../products/plugins) | Independently versioned diagnostic and optional module sources. Check each package against the [roadmap](release-roadmap.md). |
| [products/shared/launch](../products/shared/launch) | IPC implementation built into both the game client and Queue. It contains no game or scheduler policy. |
| [tools](../tools) | Developer recipes for compiling, packaging, inspecting logs and checking artifacts. |
| [docs](.) | Guides, versioned contracts, test reports and explicitly [historical material](history/README.md). |

The world observer supplies the in-game core entry point. It is part of the
Skyrim adapter, even though its binary still uses the name
`SkyrimWorldObserver.dll`. Its [protocol](skyrim/contract.md) and
[examples](skyrim/examples) are separate from the compiled source.
The optional modules under `plugins` have their own scope and version.
The native broker and dashboard share a single executable.

## Retired tools

Polygon, the previous Python dashboard, Python game launcher and per-edition
runners, old DevBench patch generators, portable installers and Python-only
benchmark and video tools were removed. Refer to [history](history/README.md)
for earlier releases. Their absence does not grant any new native capability.

The [adapter sensors](../products/autotest/adapters/skyrim/sensors) and
[plugin prototypes](../products/plugins) retain reusable C++ implementations
and test cases. They are outside the current game package unless explicitly
built by the edition's CMake target. A retained sensor is not proof of a
working public action. Consult the action catalogue and provider status.
