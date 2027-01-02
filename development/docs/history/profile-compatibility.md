> Historical reference. For current commands see the [native guide](../native-actions.md).

# Check saved MO2 profiles through Bridge Research

Use this read-only analysis to review the saved configuration of Skyrim SE or VR.
The running MO2 API Bridge hosts the Research add-on. The analysis reads files
without starting Skyrim, switching profiles or running generators. No source
checkout or separate Python installation is required. Research is optional for
ordinary Autotest sessions.

## Connect to the intended instance

Use the authorized loopback port for this MO2 and its `X-Token` header.
Prefer the matching research token when read-only access is enabled. Never
place a token in a URL, report or chat. Keep the same instance, port and
server session throughout the job.

1. Check `GET /session`. Match `profilesPath` to the intended instance and
   check the edition with `GET /ping`. In particular, a VR instance can keep
   profiles under `ModOrganizer/Skyrim VR`. Check that the manager reports
   `ok: true`, `busyKnown: true` and `busy: null` before starting the scan.
2. Require `capabilities.research.available` and the entry `compatibility`
   in `capabilities.research.modes`. Read `GET /help` on that server for
   available requests. Earlier builds with the same version label can
   support saved profiles without the compatibility mode.
3. If the target Bridge is stopped or the mode is unavailable, report that
   prerequisite. For an authorized MO2 start, follow the existing shared
   Launch Queue procedure. Keep other sessions and installations untouched.

## Use the optional Autotest client

With the target MO2 already open, select its external configuration. The
client uses only the edition, profiles directory, loopback port and token
file. It never starts a game or edits a profile. Use an existing read-only
credential with `--research-token-file` if available. Keep the token out
of command lines and URLs.

```powershell
python -I -B -X utf8 .\run.py --config $config compatibility
python -I -B -X utf8 .\run.py --config $config compatibility --profile 'SkyrimVR-Core' --research-token-file $tokenPath
```

An optional `--saved-id` refers to a retained job on this server. Output
is the original `skyrim-autotest/compatibility/1` report. Exit code 0 means
complete with no error-level findings. Code 1 means a complete read with
errors. Code 2 covers an incomplete read or a blocked request. A blocked
request reports its reason instead of presenting an empty profile list.
Read `risk` and `review` even on exit 0.

For a Python agent, import from the installed Autotest package. Obtain
`token` from a trusted credential file and pass it only in memory.

```python
from skyrim_autotest.research import Client

client = Client(port=port, token=token, profiles_path=profiles, edition="se")
job = client.start()
report = client.wait()
```

For a single call use the helper in the same module.

```python
from skyrim_autotest.research import compatibility

report = compatibility(port=port, token=token, profiles_path=profiles,
                       edition="se", profile=name)
```

Omit `profile` for all saved profiles. Pass `expected_instance`,
`expected_boot_id` and `expected_profile`
to require a previously identified session and active profile.
`client.status()` polls only this job. To stop early call `client.cancel()`
and follow its state until terminal. A command-line interrupt requests
cancellation of the acknowledged job. After a lost response check the
original job on Bridge before making a new request.

## Request a report directly through HTTP

Send JSON to `POST /research/start`. Use one of the following bodies.

| Scope | Request |
| --- | --- |
| All saved profiles of this instance | `{"mode":"compatibility"}` |
| One exact name | `{"mode":"compatibility","profile":"SkyrimVR-Core"}` |
| A profile from a retained saved job | `{"mode":"compatibility","savedId":"<saved-job-id>","profile":"SkyrimVR-Core"}` |

To guard against a different MO2 session answering on the same port,
add `expectedServerBootId` and `expectedInstance` from the session's
`serverBootId` and `instanceId`. Set `expectedProfile` to the **active**
profile from `/ping`. The optional `profile` selects the saved profile
to analyze and can have a different name.

To obtain a saved job, start `{"mode":"saved"}` and wait for completion.
A saved job can also be reused without a profile filter. The requested
profile must belong to that job. Bridge keeps the last three jobs in memory
for the current process and package. If a result expires, or inputs
change, start with a fresh read. Do not submit local paths, archive tools,
a serialized profile export or a token in the request body.

Use the returned `id`. Poll the existing job at a modest interval.

```http
GET /research/status?id=<id>&select=summary
```

Wait for `terminal: true`. Check `state` before consuming the result.

- `done` with `select=summary` returns `summary.readComplete`, `summary.profiles` with names and
  finding counts in array order, and `summary.counts.projectionIssues`.
  `complete` corresponds to the report's `readComplete`. Both may be true
  when there are errors in a profile.
- For `failed`, `timedOut` or `cancelled`, report the state and any `error`.
  Discard partial results. Query status with the original ID before
  repeating a request whose reply was lost.
- To cancel your own job, send `{"id":"<id>"}` to `POST /research/cancel`
  and check its terminal state. Never cancel another client's work.

A bad, expired or busy request can return HTTP 400. Check the response
and the active job. For HTTP 403 check the token and the permissions
listed in `capabilities.researchRoutes`.
For long scans check `capabilities.research.compatibilityTimeoutSec` or
the job's `timeoutSec`. The current compatibility budget is 1,800 seconds,
including the final verification. Other modes can have a shorter budget.

## Read the evidence

For a large report, use the profile index from the summary. The following
requests all refer to the **same compatibility job**. Replace `0` with the
chosen index and encode query parameters in the client.

```http
GET /research/status?id=<id>&select=/profiles/0/profile
GET /research/status?id=<id>&select=/profiles/0/counts
GET /research/status?id=<id>&select=/profiles/0/observed
GET /research/status?id=<id>&select=/profiles/0/findings&offset=0&limit=50
GET /research/status?id=<id>&select=/projectionIssues
GET /research/status?id=<id>&select=/recommendations
```

A JSON Pointer returns the selected value in `result`. For an array page,
advance `offset` by the number of entries returned until it reaches `total`.
A missing page or an empty page before the end leaves the read incomplete.
For one large finding use a deeper pointer such as `/profiles/0/findings/12`.
Look up its `rule` in `recommendations`. Omit `select` to receive the full
`skyrim-autotest/compatibility/1` document in `result`. Keep reports in memory
unless the owner requests an export.

The worker accepts up to 16 MiB per message (header or one profile) and
64 MiB total for a compatibility job. An oversized result fails before
HTTP paging. Request one profile when the total is too large. Paging cannot
recover an oversized individual profile.

For multiple installations, repeat these steps against each instance's
own endpoint. Record the profile names, read completeness, counts and
remaining errors separately. Never reuse a job ID across instances.

### Isolate an incomplete read

1. Inspect `projectionIssues` and `profiles[i].generators.issues`. For
   related checks start `saved`, `project` or `generators` through the same
   API. Choose the exact profile. Successful document reads can leave a
   master's activation unknown.
2. Distinguish active input failures from missing evidence for inactive
   alternatives. Check `readComplete`, `complete`, `alternativesComplete`
   and `alternativeIssues` on the generator result. Never follow or remove
   a redirected directory just to obtain a passing report.
3. If a physical layer changes during analysis, discard that pass and
   repeat after the other session has restored the instance. A disposable
   profile can appear or disappear between scans.

The compatibility pass uses the physical projection and can inspect BSA
contents. A `generators` job alone cannot establish archive winners.
Only observations from the running game can confirm live loading.

### Unknown VR primary masters

With installed Research 2.6.5, an explicit unstarred base master in
`plugins.txt` can produce `unknown` even when `loadorder.txt` contains it.
The `unstarredPrimaries` field of an `unknown_state` finding pairs each name with
`pluginsLine` and `loadOrderLine`. A missing line in either document
prevents that pairing. The state and every dependent MAST link stay
unverified. A `missing_primary_order` gap means the active order is
unproven even when the file exists.

For a confirmed MO2 VR setup with forced core files, check the installed
game plugin and a known working profile. In the verified layout,
`loadorder.txt` starts with Skyrim, Update, Dawnguard, HearthFires,
Dragonborn and SkyrimVR (all `.esm`). The six names are absent from
`plugins.txt`. Research reports them as `implicit` when the documents are
complete. Preserve that layout when preparing new profiles.

Before a separately authorized repair, check the MO2 setting
`force_enable_core_files`, provider paths in both projections, actual
master files, and the order of dependent plugins. Stop on duplicates,
ambiguous settings or inconsistent inputs. For a matching legacy profile
under a maintenance slot, remove only the confirmed unstarred primary
lines from `plugins.txt`. Preserve all stars, other plugins, encoding, line
endings and `loadorder.txt`. Verify the byte differences, repeat the `saved`,
`project` and `compatibility` jobs, and clean up before releasing the ticket.
See the [eight-profile verification](validation.md#2026-12-28-vr-primary-masters).

### Starred plugin missing from a test profile

For `active_file_missing`, compare the exact starred name and saved order
with a `project` job using `"paths":["Data/Example.esp"]` and each of the
`physical` and `vfs` views. Inspect `pluginBindings` in the same profile's
`generators` result for the winning source. A disabled or
unlisted mod can contain an identical file without supplying it.

Older test recipes sometimes staged ESPs in Overwrite for a single run.
Restoring Overwrite then left a saved profile with no active provider.
Check the original scenario, file hashes, master order and required forms
before deciding whether a plugin is still needed. If the profile needs
the plugin between runs, a dedicated test mod can supply the verified
files just to that profile. Keep shared Overwrite clean and retain the
checks on the selected files. See the [QASmoke A/B verification](validation.md#2026-12-28-vr-qasmoke-ab).

### Resolving a redirected model directory

Keep the checker read-only. Use the installed descriptors and a trusted
package manifest to identify the required files and their relative paths.
For an authorized repair, reserve the shared Launch Queue for maintenance
and check that MO2 and the game are closed. Install the required files in
ordinary directories inside the mod. Keep shared originals intact. Hard
links share writes with the originals and are unsuitable for independent
updates. Verify the inventory, file identities and hashes against the trusted
package before retiring the old links. Remove temporary material and release
the ticket after verification.

Repeat the `project` job with the descriptors, model files and checksum lists in `paths`.
Check which mod supplies each file in enabled profiles and that disabled
providers stay out of the projection. Repeat the `generators` and `compatibility` jobs.
See the [VR test results](validation.md#2026-12-28-vr-test-model-directories).

### Optional installer evidence

The worker checks linked ZIPs up to 16 MiB. It covers unconditional
FOMOD `requiredInstallFiles` entries with selected game file extensions.
An absent path can indicate a split installation. Optional choices,
nested installers and larger packages need separate review.

The API never runs 7-Zip or accepts a program path. A 7z package alone
does not provide installer-member evidence for this scan. The library's
optional in-memory comparison of trusted listings is outside the HTTP
contract. It checks the linked archive's SHA-256 and compares names,
lengths and CRC32 values. A matching CRC alone cannot identify a variant.

## Where the checks run

Bridge Research owns the analyzer and its tests. Its worker checks the
instance, the selected profiles and the saved inputs before reading providers.
It rechecks the file index and archive settings before returning a report.
Changed inputs invalidate that result. A stable but incomplete read retains its
diagnostics. Both products use the same physical MO2, VFS and PEX readers.

The Autotest client checks the instance and boot, the active profile, the
package manifest, the job identity, the requested profile and the final
summary. It returns the original report without reinterpreting any findings.

## Interpret the Research result

`readComplete` describes only the requested reads. `liveVerified` is always false. The report has four levels. An `error` is a direct inconsistency, a `gap` is missing evidence, a `risk` requires confirmation, and `review` includes optional or inherited conditions. A clean static result cannot certify a game session.

- The Bridge index provides loose winners, lower providers, inactive layers and Root Builder candidates. A disabled layer never satisfies a required master. A projected plugin may still be unstarred. Implicit base masters are checked in the saved order without requiring stars. Missing or contradictory documents prevent a complete result.
- TES4 checks cover required masters and their order, local FormIDs, the light range for a plugin's own records and deleted winning forms. The engine creates the player reference separately. Invalid master indices remain visible as raw IDs. Reversed sound master sequences are a review item only when both providers and the patch override common sound records.
- `missing_script` counts direct links on winning mod records. `base_script_unresolved` reports links supplied by original game masters separately. The reader includes INFO and REFR, quest aliases and supported INFO, QUST, PACK, PERK and SCEN fragments. Do not add aliases, fragment references and missing functions to direct-link totals. Unsupported tails leave the direct attachments visible with an explicit limitation.
- PEX checks inspect inherited declarations, scalar and array categories, property targets and static calls. A missing ancestor prevents a definitive undeclared-property finding. A static reference may belong to an optional feature. The offline reader accepts a nonstandard object length only after a complete structural parse. The live admission rules are unchanged. Metadata and DLL string checks are evidence about installed files, without proof of code execution.
- `ambiguous_player_reference` is a review for scalar `PlayerRef`, alias -1 and raw `00000014` in a masterless file with no local target. Deleted forms, other property names, aliases and other indices retain ordinary reference checks.
- `npc_override` includes race, voice and trait-inheritance context. `returned` identifies fields that return to their first observed value after an intermediate change. Templates can still affect the final actor. VMAD changes include comparisons between adjacent versions and a flag for the last override.
- `inferredArchiveOrder` starts with configured INI candidates, the VR primary archive when supported by saved evidence, then the active plugins and texture companions in saved order. Each archive appears once. The last candidate supplies a member when there is no loose winner. No checksum influences the choice. This models mounting and cannot establish the real VFS. The saved archive list is corroborating evidence only.
- The BSA reader validates tables and sizes and decodes bounded zlib and LZ4 members. Unsupported inputs are reported. This parser does not authenticate an archive or verify every optional frame checksum. A broken winner does not silently fall back to another file.
- `missing_model` follows ARMO to ARMA and the exact mesh. Previously present base paths, unlinked addons, ground models, animation objects and static models have separate findings. Disabled sources and BodySlide projects are alternatives. For missing models, `oppositeWeight` and `withNifExtension` identify visible alternatives. Neither a project, another weight nor an appended suffix satisfies the literal path in the counts.
- `generators.layers[].packageVersion` and `overriddenByVersions` identify the MO2 `meta.ini` labels of active packages and the winners over fully covered layers. A missing label is null. These labels cannot attest to the version of individual files.
- `missing_texture` describes explicit BSShaderTextureSet slots in loose and plugin-archive NIF winners. Supported streams are 83 and 100. Baseline-only archive meshes and unparsed inputs are counted separately. `partial` counts readable NIF tables with a rejected slot or block. `invalid_texture_slot` records the zero-based block and slot of an unsafe reference. Other slots remain eligible. `invalid_texture_block` excludes the whole malformed block, then resumes at the next proven block boundary. A broken table invalidates the file. No absolute target is opened. `referencedPaths` have at least one mesh referenced by a checked winning record. `inventoryOnly` lacks this direct evidence. Neither group establishes on-screen use. The report distinguishes local alternatives from active winners.
- Configuration checks cover active OAR branches and variants, distribution targets, wind forms, translation encoding heuristics, selected XML documents and layered seasonal and preset settings. Disabled branches and negative SPID filters are not mandatory dependencies. An unresolved prerequisite may be optional. Runtime predicates, physics behavior and dialogue delivery remain unverified.
- `generators.behaviorFiles` counts loose behavior HKX under `meshes/actors`. Other mesh folders and internal tool templates have distinct counts. The Bridge data includes assigned targets, inactive or empty layers, unstarred plugins with resources, module selection, scene labels and conflicting project choices. An available output need not be current.
- `generators.pg` compares originals without the generated layer, patched files in that layer and final winners separately. `archiveStatus` distinguishes a single candidate, an inferred winner, an absent input and a failed read. `multipleArchives` includes CRC32 values of lower candidates. A matching alternative qualifies how an original may have changed. It never changes the selected winner.
- Bridge rechecks the file projection, registered inputs and archive settings for the profile and game. Reading a changed input invalidates the result. These observations do not form an atomic filesystem snapshot. `generators.readComplete`, `generators.complete` and `alternativesComplete` distinguish access failures, incomplete generation evidence and problems with inactive alternatives. Check each section's coverage and limits even when the top-level read completed.

Review the named providers and applicable mod documentation before editing a profile. Do not change plugin flags, compact records or regenerate outputs solely on this report.
