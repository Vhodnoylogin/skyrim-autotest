# Development backlog

## Retired control modes

The Python runtime, Polygon and the former Dashboard are no longer built.
The native catalogue covers scripted and agent requests. Use the same action
schema in both modes. Future text assistance must keep the user in control.

## Run test scenarios through Vortex

**Planned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182821875).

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

**Planned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182822481).

Follow the [paired release plan](release-roadmap.md). Use native actions to offer repeatable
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
