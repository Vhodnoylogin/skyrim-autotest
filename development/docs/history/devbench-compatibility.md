> Historical reference. For current commands see the [native guide](../native-actions.md).

# DevBench type metadata compatibility

## Current host

The [1.44.0 Skyrim listener](https://github.com/alandtse/devbench/blob/v1.44.0/src/platform/skyrim/GameEvents.cpp)
publishes the SKSE load result in the lifecycle event's `loaded` field.
[The change from 1.43.0](https://github.com/alandtse/devbench/compare/v1.43.0...v1.44.0)
does not change the Skyrim Papyrus metadata implementation. The executor
therefore keeps its PEX declaration path for affected classes. A missing
`files.read` capability stops that request. The crash below was recorded on
1.43.0 and has not been reproduced here on 1.44.0.

## Skyrim SE with official 1.43.0

A New Game test on 2026-12-25 failed twice at the same request, after
`Game` metadata and before the first marker `MoveTo`. In
`20261225-102958-833eb4` the connection closed during
`papyrus describe ObjectReference` with process exit `0xC0000005`.
The original run has no dump. The matching diagnostic reproduction
`20261225-121119-be7a77` captured the second-chance exception on the owned
Skyrim SE process. Its DevBench DLL SHA-256 is
`c0cf1d78a43b8cf511d16de69bc1abd6e1c931b1925235d38f6987b84fc4a2ba`.

The diagnostic stack reaches `ucrtbase!strlen+0x10` from DevBench return
offsets `0x2586f1`, `0x166e3d` and `0x163c2f`. The parameter type in the
description frame ends in `0x39`. The decoder at `devbench+0x2583f0` clears
the bits of 11 for an object array. This produces a pointer ending in
`0x30`. Clearing the array tag alone produces `0x38`. The class name field
at the correct offset points to `MagicEffect`. The shifted field contains
the exact invalid address read by `strlen`. The script declares
`ObjectReference.CreateEnchantment` with a `MagicEffect[]` argument.
The VM walk traverses this declaration even for a caller that only needs
`MoveTo`. Heap alignment explains why the same request sometimes succeeds.
The earlier incident is consistent with this stack. Its exact fault location
cannot be established retrospectively.

Autotest 0.4.0 uses the [PEX declaration path](configuration.md#devbench-inputs)
for the affected stock scripts. The SE ObjectReference file produced the
same 196 method signatures as a successful prior VM description when comparing
name, scope, native flag, parameter types and return type case-insensitively.
The two compiler-generated state helpers are excluded. In diagnostic run
`20261225-122104-31dddc` both reads used the file path, the marker transfer
and subsequent owned save/load completed, and Skyrim exited with code zero.
The debugger helper was closed after the game had ended. No dump is distributed.

This workaround leaves DevBench unchanged. It covers the identified stock
classes in the tested SE and VR SKSE packages. Custom scripts with object
arrays, direct requests from other clients and unrelated exit failures are
outside this evidence. Do not use blind retries to diagnose these problems.

## Historical DevBench VR type metadata compatibility candidate

DevBench 1.25.0 crashed during `papyrus describe ObjectReference` in a minimal
Realm New Game run on 2026-10-06. The collected crash stack passes through
`TypeInfo::TypeAsString` while describing `CreateEnchantment`'s object-array
parameter. Other attempts returned an empty HTTP500 or valid metadata; the
crash log does not establish the cause of every previous HTTP failure.

The pinned CommonLib dependency decodes an object-array class pointer by
clearing the literal enum11. Arrays encode the class pointer with bit0 set;
clearing11 also destroys address bits1 and3. A class allocated at an address
ending in8 therefore decodes eight bytes earlier. Our candidate clears only
bit0 and retains the rest of the host and public API unchanged.

Build outside Git with Git and the Visual Studio C++ tools:

```powershell
python tools/build_devbench_compat.py --build-dir C:/TestBuilds/devbench-v125-typeinfo-fix
```

The builder requires a new external directory, downloads digest-pinned portable
Xmake, checks out DevBench and its exact dependency revisions, verifies the
original source digest, applies the single expression correction, and tests the
actual compiled decoder at four alignments for both object and object-array
types. The unpatched control must fail; the patched library must pass. It also
runs DevBench's existing native tests and records external DLL/PDB hashes.
Source, SDK, programs, logs and resulting binaries are never copied into this
repository or the Python runtime distribution. Preserve upstream GPL licensing
and credits if distributing a derived DevBench binary.

This candidate passed the bounded Papyrus metadata checks in eight isolated
minimal New Game launches on 2026-10-06 (v10 through v17), with restoration.
The earlier TypeAsString crash was not observed in those attempts. This does
not establish acceptance for every metadata function or a combined mod scenario.
Stage the matching
DLL and PDB as ordinary pinned `staged_plugins` in an authorized isolated run;
keep the installed original intact and verify restoration. Require actual
metadata signatures and subsequent gameplay observations. Do not retry a
connection reset, suppress a crash, substitute unavailable metadata, or count
source/build tests as a passing game run.


## Published maintenance forks

The corrected source is available in a GitHub fork of DevBench, branch
[fix/vr-typeinfo-array-v125](https://github.com/Vhodnoylogin/devbench/tree/fix/vr-typeinfo-array-v125),
commit ba6104319b93ca147d7f94e94149402c015954a7. It pins the corrected
CommonLib dependency in the existing fork, branch
[fix/typeinfo-array-pointer-v125](https://github.com/Vhodnoylogin/CommonLibSSE-NG/tree/fix/typeinfo-array-pointer-v125),
commit 9106d402cfc7dcbc5bf7458be6748af19d7fc914.
DevBench retains its upstream license/credits; the fork is not an upstream
release. The source correction and native regression are published there;
generated host dependency locks and test binaries remain external.

## Current Body readiness candidate: 1.26.0

Upstream1.26 keeps the same unfixed CommonLib pin and strict engine-string JSON
serialization. Our branch [fix/vr-readiness-v126](https://github.com/Vhodnoylogin/devbench/tree/fix/vr-readiness-v126),
commit b43bbae6841a6ec725d94af44478a1b17c9c7cd5, merges1.26 while retaining
the pointer fix. It also normalizes malformed tool-result text without guessing
its encoding: unreadable strings become null, and textEncodingDiagnostics
preserves paths/raw hex/byte lengths with explicit bounds. Valid identities,
numeric data and UTF-8 are retained. Text-dependent assertions cannot pass on
null data. REST and MCP use the same registry normalization. Invalid keys,
non-object roots and reserved-field conflicts fail explicitly. Event payloads
are outside this correction's scope.

Rebuild the exact published source with deployment disabled:

```powershell
python tools/build_devbench_fork.py --build-dir C:/TestBuilds/devbench-v126-readiness
```

The recipe reacquires digest-pinned Xmake, checks out the exact DevBench fork
and corrected CommonLib, runs the compiled eight-case decoder regression and
native tests, and builds a DLL/PDB pair outside Git. It does not deploy or start
the game. The original1.25 builder remains a historical reproduction recipe.
The candidate passed215 native cases and the eight actual decoder cases locally.
Our executor passed150 offline tests. Combined Body Pouches qualification is
pending; preserve the pre-subject failure and prepare a new pinned technical
successor, never rewrite the old order or label its zero checks as tested.
