# Portable Autotest action core

This C++20 static library has one third-party dependency, nlohmann JSON.
Build it on its own without a game SDK, an extender or an installed Queue.

```text
cmake -S development/products/autotest/core -B <outside-build> -DAUTOTEST_JSON_INCLUDE=<json-3.11.3-include>
cmake --build <outside-build> --config Release
ctest --test-dir <outside-build> -C Release --output-on-failure
```

The optional Windows target enabled by `-DAUTOTEST_PROCESS_TESTS=ON` is a
developer fixture for the isolated Bridge host. The test binaries do not
belong in either game archive. `autotest_core_tests --schema` emits the
same action input schema registered with the game transport. Consult the
[caller contract](../../../docs/native-actions.md) for end-to-end usage.

## Porting to another game

* Keep action names, types, argument bounds, units, result checks, deadlines,
  run IDs, receipts and assertion semantics in this library. Add an action
  once to the registry and extend the result contract and tests together.
* Implement [Game](src/main/include/autotest/Game.h) in the target adapter.
  Return a process session and world generation, an identity with native
  distance units, availability reasons per action and side-effect-free
  identifier checks. Never invent a unit or a result for a missing operation.
* Schedule `perform` on the appropriate game thread. Resolve references
  there, recheck epoch and deadline before modification, remeasure the result
  and return owned JSON. Mark an unconfirmed modification uncertain. Avoid
  retaining engine pointers across tasks, loads or world transitions.
* Implement the separate `Authority` interface for launch proof and writes.
  The current [Queue adapter](../adapters/launch/QueueAuthority.h) uses local
  Windows IPC. It has no dependency on any game SDK. Never send an owner key
  or manager credential to the game.
* Supply the transport at the edge of the target plugin. The shared
  [DevBench adapter](../adapters/devbench/DevBenchEndpoint.h) handles tool
  registration, C callbacks and one reply per call. It builds against a
  substitute host without any extender headers. In Skyrim,
  [ActionTool.cpp](../adapters/skyrim/src/ActionTool.cpp) connects it
  to the host, and
  [SkyrimGame.cpp](../adapters/skyrim/src/SkyrimGame.cpp) owns game
  calls. The model handles manager requests outside the process.

The substitute game in `src/test/ExecutionTests.cpp` uses its own IDs and
tile units and has no skeleton. This exercises feature-specific refusal,
late and lost results, exact-once dispatch within the process, and common
script and agent semantics. A second real game still needs its own adapter
and in-game tests.
