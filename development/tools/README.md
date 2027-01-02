# Developer tools

Follow the [build guide](../docs/native-dependencies.md) from the repository
root. Keep cache directories, recordings, reports and packages outside this
checkout. These tools do not install or run a mod manager.

| Folder | Scope |
| --- | --- |
| [build](build) | Queue builder, package writers, independent archive checks and SDK pins |
| [native](native) | Acquire and check the pinned DevBench API and notices |
| [skyrim](skyrim) | Compile the SE and VR adapters and inspect an explicitly selected observer endpoint |
| [vr](vr) | Build the pinned virtual driver from checked inputs and verify its receipt |
| [physics-evidence](physics-evidence) | Read copies of CBPC and FSMP logs without a game session |
| [fsmp](fsmp) | Prepare an isolated diagnostic build from a pinned FSMP tree, outside the shipped product |

To inspect a directory containing copies of `CBPC-Collision.log` and
`hdtsmp64.log`, use the following from the repository root.

```text
python -I -B development/tools/physics-evidence/src/main/physics_log_evidence.py <copied-log-directory>
```

A missing log is unavailable. A parser match supplies partial log evidence.
Do not infer an absent collision or a stable actor identity from it.
