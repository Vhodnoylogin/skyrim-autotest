# Development backlog

## Remove the legacy `assist` mode in the first version after 0.7.0

Keep `assist` available throughout 0.7.0. In the next version, remove it from
the CLI, API, configuration, examples and guides. Give callers using the old
mode a clear migration message. Document when to choose `script` for prepared
steps or `agent` for an interactive run. Preserve shared code those modes need.

Verify that both editions reject `assist` before reserving a launch slot,
that existing `script` and `agent` sessions still work, and that the separate
voice control work does not reintroduce the retired mode.

## Run test scenarios through Vortex

**Planned. No release date assigned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182821875).

A mod author who uses Vortex should be able to run an Autotest scenario through
the same local API without installing MO2. Downloading the ZIP through the
Vortex button is already possible. Running a scenario currently requires MO2.

1. Check which supported Vortex interfaces can identify the selected game,
   active profile, deployment, conflicts, downloads and running processes.
   Verify whether a test deployment and its saves can be isolated and restored
   without disturbing a playthrough. Document any gaps before implementing a launch.
2. Isolate manager-specific discovery, deployment, file checks, launch and
   restoration behind an adapter. Keep one scenario format, one DevBench
   client, the same evidence checks and the existing optional Launch Queue.
3. Exercise the adapter first on disposable installations. Verify the
   effective files and load order before SKSE starts. On ambiguous ownership
   or an outstanding deployment, leave the user's processes and files alone
   and report what prevented the run.

Acceptance requires repeatable SE/AE and VR runs, failed and interrupted run
recovery, and before/after checks on the original profile, deployment, saves
and active downloads. Check the existing MO2 workflow for regressions.

## Benchmark scenarios as a separate plugin

**Planned. No release date assigned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182822481).

Use the test plugin SDK and the existing agent API to offer repeatable
measurement scenarios. Keep benchmark content and measurement overhead
out of ordinary Autotest runs.

- Start with a fixed route through Riften and capture frame times along the route.
- Add separate stress scenarios that increase actor or object counts in batches.
  Record the actual counts and stop if a batch cannot be verified.
- Keep edition, load order, save, weather, camera path, settings, warm-up
  and sampling windows with the results. Compare repeated runs on the same
  setup. Report interrupted runs separately.
- Demonstrate setup, a run and interpretation of the results.

Verify cleanup and unchanged original saves after success, failure and
interruption before qualifying a preset.

## Optional recording plugin for a managed run

**Proposal.** Reuse the single-window capture checks in `assisted_capture`
and the Earn Your Shape 0.3.0 video trial
to record a demonstration without a second launch ticket.

- Explore `capture.video.start`, `capture.video.mark` and `capture.video.stop`.
  Keep the folder, duration and size limits, frame rate, resolution, codec and
  local FFmpeg pin in the run settings. Capture only the verified game window.
  Exclude cursor, audio, borders and all other windows.
- Record timestamps and frame PTS alongside run, step and checkpoint IDs.
  Keep camera control independent. Preserve synchronized PNG checks for
  renderer assertions. A recording's frame rate cannot establish game FPS.
- Stop if the process, window or recording changes unexpectedly. Never fall
  back to desktop capture. Finalize only the recorder owned by this run and
  check duration, dimensions and frame counts with ffprobe. Flag black or
  repeated frames for review. Test interrupted capture and software encoding.
