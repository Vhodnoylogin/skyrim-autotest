# Skyrim Autotest

## Launch Queue 0.8.0 development

This branch contains the [administrative broker](development/products/queue)
and its [Bridge admission contract](development/docs/queue-target.md).
Use isolated private fixtures. The installed 0.7.0 client and the released
Bridge 3.0.0 do not implement this protocol together. For a Queue-only build,
see the [build instructions](development/docs/native-dependencies.md#queue-only).

## Released Autotest 0.10.0 and Launch Queue 0.7.0

[Install and run actions](development/docs/native-actions.md) |
[Migration and release notes](development/docs/release-0.10.0.md) |
[Game adapters](development/products/autotest/core/README.md) | [Concepts](concepts.md) | [Goals](goals.md)

The Windows x64 core runs in Skyrim through SKSE and DevBench.
A controller uses MO2 API Bridge 3.0.0 and Launch Queue 0.7.0 to manage
the session. The game, scheduler and Dashboard need no Python installation.
Use the matching packages together. See [test coverage](development/docs/native-rc-acceptance.md)
for the exact builds checked. Only download a release once it is published.

## Source layout

| Directory | Purpose |
| --- | --- |
| [Autotest](development/products/autotest) | Portable C++ action library, Skyrim and DevBench adapters, VR driver protocol |
| [Launch Queue](development/products/queue) | Windows broker, CLI, dashboard and private test fixtures |
| [Plugins](development/products/plugins) | Optional modules, SDK and diagnostic sources |
| [Shared](development/products/shared) | Local channel used by the game and Queue |
| [Tools](development/tools) | Developer builds, packaging, validation and offline diagnostics |
| [Documentation](development/docs) | Contracts, build recipes, tests, historical evidence and plans |

Start with the [source map](development/docs/source-tree.md) and
[rebuild instructions](development/docs/native-dependencies.md). Consult
the [roadmap](development/docs/release-roadmap.md) for target versions.
A source directory alone does not indicate that an add-on is available.

[Released downloads](https://github.com/Vhodnoylogin/Skyrim-Autotest/releases)
· [Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830)
· [Credits](development/docs/ownership.md)
· [Historical sources](development/docs/history/README.md)
