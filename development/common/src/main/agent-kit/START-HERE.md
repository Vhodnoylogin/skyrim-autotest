# Skyrim test kit for any AI agent

Give the agent this extracted archive, `PROMPT.txt`, a description of the mod,
and an external configuration appropriate to the actual game. The agent needs
Windows file/process/command access; no particular AI vendor or chat API is used.
Python3.11+ is acquired separately. This kit contains our source and instructions,
not Skyrim, MO2, SKSE, DevBench, drivers, models or private saves.

Read `docs/standalone.md` in the distribution for the configuration and the
complete CLI sequence. In a wheel installation, use
`python -m skyrim_autotest` in the same commands.
Set up [one external Dashboard](docs/launch-dashboard.md) for the entire stand.
Share it across all editions and agents. Include `--requester NAME` on each run.

1. Read `PROMPT.txt` and `docs/operation-notes.md`. Establish the actual requested scope.
2. Choose **SE** (Skyrim Special Edition/AE executable) or **VR** explicitly:

   ```powershell
   python C:/Tools/skyrim-test-kit/run.py init --edition se --directory C:/TestBench/se
   python C:/Tools/skyrim-test-kit/run.py init --edition vr --directory C:/TestBench/vr
   ```

   Fill paths in the created external config. Use different MO2 installations,
   profiles, tokens, Bridge ports and runtime directories for different games.
   SE never builds/installs a VR driver. Both targets use the same exclusive
   session barrier and refuse existing games/VR sessions.
3. Use DevBench 1.39.0 or later and consult `docs/devbench-139.md` for the
   pinned compositions. Choose the DLL that matches the actual Skyrim
   executable and the requested native capabilities. Bind its actual SHA-256.
   MO2 API Bridge must advertise guarded launch targets and retained operation
   evidence. See `dependencies.json` for the separate acquisition references
   and `docs/executor-qualification.md` for the native acceptance status.
   Where the configuration requires DevBench `alwaysActive:true`, stage a copy
   of the effective settings with the other settings preserved and verify
   actual native readback.
   If VR uses Root Builder, read `docs/root-builder.md`: opt into the audited
   cold-owned lifecycle with exact source bundle/cache pins. A loader missing
   before autobuild is different from a missing source bundle. Never deploy it
   manually as a workaround. For a managed installation, leave reservations
   to its scheduler.
4. Describe relevant mod behavior in `test-plan.example.json`, save the edited
   plan externally, then run:

   ```powershell
   python C:/Tools/skyrim-test-kit/run.py review-plan --plan C:/TestBench/plan.json --output C:/TestBench/plan-review.json
   ```

   Exit2 means invalid/incomplete planning, not a game crash. Review weighting,
   behavior omissions and oracles; the script cannot judge the mod's design.
5. Prepare an assertion-bearing scenario using `docs/scenarios.md`. The generated
   SE QASmoke example proves only basic tool/world access, not the tested mod.
   Supply subject actions and actual game-observed outcomes. SE New Game UI is
   unqualified; choose a declared cell or authorized hash-pinned ESS/SKSE pair.
   For mod-owned native bindings, read `docs/test-extension-abi.md`. Add the mod's
   pinned manifest and approved binding policy to the external configuration,
   then run `config-check --scenario PATH` on the exact scenario.
6. Run config-check/preflight, then one authorized local `run --json` as shown
   in the standalone guide. Parse the result from stdout and read the returned
   run directory for game observations and restoration status. Choose the VR
   route and its providers for the requested test.
7. Follow the local operator's scheduler if they use one. For a Polygon-managed
   installation, see the separate Dashboard contract.

Full command reference, supported boundaries and recovery are in README and docs.
Source/offline tests do not establish live acceptance of a new game/provider build.

For an authorized interactive hold, follow `docs/interactive-agent.md` to bind an
agent and separate player text and final-ASR sources, request a scene observation
and confirm a reply through the selected output adapter.

For a qualified producer's already collected native14 diagnostics, use
`validate-native14 --snapshot FILE --expected-pid PID --max-age-micros AGE`.
Read docs/native14.md before selecting measurements or haptic intervals. Offline
validation never supplies gameplay readiness, producer identity or launch authority.
