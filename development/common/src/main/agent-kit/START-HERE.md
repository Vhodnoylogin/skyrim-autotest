# Skyrim test kit for any AI agent

## First connection

Give your coding agent access to the extracted kit and paste `PROMPT.txt`.
You can describe a task later in your own words. Use Windows and an external
Python 3.11+ installation.

Resolve all paths from the directory containing `run.py` and `docs`.
If reading this file in the `agent-kit` subfolder, go up one level first.
For a wheel, resolve the guides from the installed `skyrim_autotest` package.

1. Read the MCP setup in `docs/nexus.md`. For an existing host configuration,
   put `--config` and its path before `api`. Use the configured test profile
   and work folder. Never paste a Bridge or DevBench token into chat.
2. Discover the input schemas with `tools/list` and call `autotest_guide`.
   A standalone kit may only describe the selected edition and agent profile.
   Leave missing installation details unverified.
3. Create missing `tmp`, `logs`, `dumps` and `screenshots` folders in the private
   work directory and `runs` in the runtime. With the default runtime the results
   go under `runtime/runs` in the work directory. Keep the folders outside MO2,
   the game and Git. Report the paths, then stop. This takes no game launch,
   queue reservation, scenario or code change.

## When the developer asks for a test

Read `docs/agent-testing.md` for planning, observations, recovery and reporting.
For a live run you supply the game, MO2, SKSE, DevBench, the appropriate drivers
and any private test assets.

Read `docs/standalone.md` in the distribution for the configuration and the
complete CLI sequence. In a wheel installation, use
`python -m skyrim_autotest` in the same commands.
On shared stands set up one external Dashboard using `docs/launch-queue-install.md`.
Share it across all editions and agents. Include `--requester NAME` on each run.
If `run --help` lists `--queue-timeout`, set it in positive seconds for a busy
queue, for example `--queue-timeout 5400`. The default is 1800. A response
with `code=queue_wait_expired` has no launch attempts. If withdrawal is
unconfirmed, check the displayed ticket ID on the same board before retrying.

1. Read `docs/operation-notes.md`. Establish the actual requested scope.
2. Choose **SE** (Skyrim Special Edition/AE executable) or **VR** explicitly:

   ```powershell
   python C:/Tools/skyrim-test-kit/run.py init --edition se --directory C:/TestBench/se
   python C:/Tools/skyrim-test-kit/run.py init --edition vr --directory C:/TestBench/vr
   ```

   Fill paths in the created external config. Use different MO2 installations,
   profiles, tokens, Bridge ports and runtime directories for different games.
   SE never installs a VR driver. Wait for the previous game to exit and its
   profile to be restored. With Queue 0.6.0, reuse an open MO2 or VR runtime
   only when granted for that target. See `docs/launch-queue-install.md`.
3. Use DevBench 1.44.0 or later. See `docs/configuration.md` under DevBench
   inputs. Choose the DLL that matches the actual Skyrim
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
   For an extra native observation, see `docs/plugin-api.md`. Keep the plugin
   in the mod repository. The full developer kit includes `plugin-sdk/plugin.py`.
   For mod-owned native bindings, read `docs/test-extension-abi.md`. Add the mod's
   pinned manifest and approved binding policy to the external configuration,
   then run `config-check --scenario PATH` on the exact scenario.
6. Run config-check/preflight, then one authorized local `run --json` as shown
   in the standalone guide. Parse the result from stdout and read the returned
   run directory for game observations and restoration status. Choose the VR
   route and its providers for the requested test.
7. Confirm `restored` is true. For a queued run also check `launchNoticeClosed`. Resolve an open
   ticket through the shared Launch Queue before the next launch. See
   `docs/launch-dashboard.md`. The managed runner acquires its own ticket.

8. Clean up after every attempt, including failure. Follow the
   [cleanup checklist](docs/nexus.md#clean-up-after-every-attempt). Use the
   assigned drive, preserve unresolved recovery inputs and check
   `skseLogCleanup` in `result.json` for preserved logs. Never sweep the
   SKSE directory. Remove your own completed run files and report freed space.

Full command reference, supported boundaries and recovery are in README and docs.
Source/offline tests do not establish live acceptance of a new game/provider build.

For an autonomous agent, see “Live agent” in `docs/nexus.md` and
“Read the plugin from a live agent” in `docs/plugin-api.md`.
For a player and an agent sharing a session, read docs/player-dialogue.md.
Use connect --mode assist with an exact agent binding and the Polygon commands.
Speech Broker is optional. Test offline WAV I/O before selecting audio devices.

For a qualified producer's already collected native14 diagnostics, use the
private VRIK test runner from vrik/tests/autotest with
`validate-native14 --snapshot FILE --expected-pid PID --max-age-micros AGE`.
Read native14.md in that adapter before selecting measurements or haptic intervals. Offline
validation never supplies gameplay readiness, producer identity or launch authority.
