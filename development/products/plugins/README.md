# Optional modules

See the [release plan](../../docs/release-roadmap.md) for the target core
version and [source credits](NOTICE.md) for third-party dependencies.
A module needs its own build and compatibility checks before distribution.

| Source | Purpose |
| --- | --- |
| [Save Inspector](save-inspector/START-HERE.md) | Standalone read-only .skse inventory and comparison tool with a reusable [C++ library](save-inspector/SDK.md). |
| [cbpc](cbpc) | Collect bounded CBPC event windows and identify actors. |
| [fsmp](fsmp) | Read solver and constraint observations. A constraint alone cannot prove contact. |
| [havok](havok) | Read in-game Havok state for the selected subject. |
| [geometry](geometry) | Read mesh and scene data for shape analysis. Moving basic measurements into the core is planned. |
| [higgs](higgs) | Observe interaction events in VR. |
| [riften](riften) | Record camera route samples and preserve reference measurements. |
| [sdk](sdk) | Native interfaces, example code and dependency reference for porting existing modules. |

The older Python launcher, packaging helpers and benchmark scripts have been
retired. The native source above does not by itself provide compatible add-on
downloads. Use a release with explicitly matched contracts. The in-game
[Skyrim adapter](../autotest/adapters/skyrim) belongs to the core.
