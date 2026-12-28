# Inspect saved MO2 profiles

Use this developer tool for a static review of a portable Skyrim SE or VR instance. It reads the saved lists, the Bridge file projection and candidate files. It does not start MO2, a generator or the game. Nothing is installed or repaired. All output goes to the terminal. Do not redirect the report to disk unless the owner requests it.

## Run with the installed Bridge Research add-on

Use the checker in the Skyrim Autotest repository and the matching MO2 API Bridge and **Bridge Research 2.6.5** packages installed in the target MO2. Each of the four portable instances in the example has its own add-on. No Bridge source checkout, running MO2, API token or Launch Queue ticket is needed for these disk reads. Research is optional for ordinary game tests.

Point `--instance` at the directory containing `ModOrganizer.ini`. Point `--bridge` at that installation's **`plugins\mo2aibridge\research`** directory. It contains `manifest.json`, `Research.cmd` and the `mo2aibridge_research` package. Select only a trusted installation because the checker imports Python code from it. The directory holding the profiles can be elsewhere, including under `ModOrganizer\Skyrim VR` on VR.

For one instance, run the following in PowerShell. The command checks all saved profiles by default. Leave the instance idle when possible. A full scan may take several minutes.

```powershell
$root = 'D:\Skyrim Modding'
$py = "$root\Tools\Skyrim Autotest\python\python.exe"
$check = "$root\Repositories\skyrim-autotest\development\tools\compatibility\check.py"
$instance = "$root\Mo2\mo2 se"
$bridge = Join-Path $instance 'plugins\mo2aibridge\research'
& $py -B -I -X utf8 $check --instance $instance --bridge $bridge
$LASTEXITCODE
```

For all four instances, reuse `$root`, `$py` and `$check` from above. Each invocation starts a separate interpreter and selects the corresponding Research installation. Keep each exit code, even if a later check succeeds.

```powershell
$results = [ordered]@{}
foreach ($name in 'mo2 se', 'mo2 vr', 'mo2 se test', 'mo2 vr test') {
    $target = Join-Path "$root\Mo2" $name
    $research = Join-Path $target 'plugins\mo2aibridge\research'
    & $py -B -I -X utf8 $check --instance $target --bridge $research
    $results[$name] = $LASTEXITCODE
}
$results
```

To limit a scan, use the exact saved profile name. Repeat `--profile` for additional profiles. Use `--json` for machine-readable details on stdout.

```powershell
$instance = "$root\Mo2\mo2 vr"
$bridge = Join-Path $instance 'plugins\mo2aibridge\research'
& $py -B -I -X utf8 $check --instance $instance --bridge $bridge --profile 'SkyrimVR-Core' --json
```

### Which Autotest package to use

Leave `--autotest` unset to use the full library next to the checker in `development/common/src/main`. The optional override takes the parent of a full `skyrim_autotest` package with `pex.py`, such as `<Autotest mod>\SKSE\SkyrimAutotest`. The Research add-on includes 15 support modules from Autotest 0.5.0 for its own CLI. Those modules do not include the PEX reader. Passing the Research directory as `--autotest` fails with code 2. The checker itself is a developer tool in the Autotest repository.

### Isolate an incomplete read

Use the installed add-on directly against the same instance and exact profile. These commands print JSON to stdout. Keep `--output` unset.

```powershell
$instance = "$root\Mo2\mo2 vr test"
$bridge = Join-Path $instance 'plugins\mo2aibridge\research'
$profileName = 'Skyrim Autotest VR'
& "$bridge\Research.cmd" saved --instance $instance --profile $profileName
& "$bridge\Research.cmd" project --instance $instance --profile $profileName --path 'Data/Skyrim.esm'
& "$bridge\Research.cmd" generators --instance $instance --profile $profileName
```

1. In `saved`, check `complete` and the states in `profiles[].plugins`. Successful document reads can still leave a master's activation `unknown`. Autotest reports `unknown_state` for the profile and `unknown_master_state` for each affected dependency. These gaps keep the read incomplete. An explicitly disabled or absent master still produces `inactive_master`.
2. In `project` and `generators`, check `complete` and `issues`. Research 2.6.5 inventories inactive providers, so a `redirected` directory in a disabled mod can leave both reads incomplete. Also inspect `readComplete`, `alternativesComplete` and `alternativeIssues` in the generator result.
3. In Autotest, inspect `projectionIssues` and `profiles[].generators.issues`. The compact report prints up to six projection issues once per instance. Keep an incomplete result until a new scan has complete evidence. Never follow or remove a junction just to obtain a passing report.
4. If the checker returns `Physical layer changed`, discard that pass. Wait for the other session to finish restoring the instance and repeat the read. A disposable profile may appear or disappear between scans.

The checker consumes `saved/1` and `generators/1` through the installed `saved_profiles`, `profile_layers` and `generator_inputs` modules. It checks the physical projection and can inspect BSA contents. The standalone `generators` command uses physical files only. Neither command establishes a running MO2 view.

### Unknown VR primary masters

With installed Research 2.6.5, an explicit unstarred base master in
`plugins.txt` can produce `unknown` even when `loadorder.txt` contains it.
The compact report lists the two line numbers in that order. In JSON,
the `unstarredPrimaries` field of an `unknown_state` finding pairs each name with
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
endings and `loadorder.txt`. Verify the byte differences, rerun `saved`,
`project` and the checker, and clean up before releasing the ticket.
See the [eight-profile verification](validation.md#2026-12-28-vr-primary-masters).

### Starred plugin missing from a test profile

For `active_file_missing`, compare the exact starred name and saved order
with `Research.cmd project --path 'Data/Example.esp'` in both
`--view physical` and `--view vfs`. Inspect `pluginBindings` in the
`Research.cmd generators` result for the winning source. A disabled or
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

Repeat `project --path` for the descriptors, model files and checksum lists.
Check which mod supplies each file in enabled profiles and that disabled
providers stay out of the projection. Rerun `generators` and the full checker.
See the [VR test results](validation.md#2026-12-28-vr-test-model-directories).

### Optional installer evidence

The default scan uses the standard library to inspect linked ZIPs up to 16 MiB. Only unconditional FOMOD `requiredInstallFiles` entries and selected game file extensions are covered. An absent path can indicate a split installation. Optional install choices, nested installers and larger packages require separate review.

To compare names, lengths and CRC32 values with the table of a local 7z package, explicitly supply both a trusted executable and the exact `installationFile` name from an active mod's `meta.ini`. Adjust both values for your instance. Repeat `--package` for additional filenames.

```powershell
$instance = "$root\Mo2\mo2 vr"
$bridge = Join-Path $instance 'plugins\mo2aibridge\research'
$sevenZip = "$root\Tools\SSE-AT\res\7-zip\7z.exe"
$archiveName = 'Papyrus Extender 22854 6.4.3 2026-07-20T04-04Z OyYrPubih.7z'
& $py -B -I -X utf8 $check --bridge $bridge --instance $instance `
    --profile 'SkyrimVR-Core' --seven-zip $sevenZip --package $archiveName --json
```

Only this option runs an additional program. The command is restricted to listing the specified linked archives. It reads no passwords, extracts no files and runs no installers. A CRC match is a candidate match, insufficient to identify a variant when several members share it.

## Interpret the Autotest result

The following exit codes apply to `check.py`. The standalone `Research.cmd` can return 1 when its own read is incomplete.

The compact report shows the largest example of each rule with a recommended check. JSON contains all findings with counts and selected examples per group. Edition-specific diagnostics are derived from the inputs, not from a list of known bad mods.

| Exit | Interpretation |
| --- | --- |
| 0 | The requested reads completed and no checked hard error was found. Review risks before drawing conclusions. |
| 1 | At least one hard inconsistency, such as a local light-plugin ID beyond 0xFFF, was found. |
| 2 | Inputs changed, a document or record could not be read, or the projection is incomplete. This takes precedence over 1. |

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
- Bridge rechecks the file projection and registered inputs. Autotest rechecks the profile and game archive settings. Reading a changed input invalidates the result. These observations do not form an atomic filesystem snapshot. `generators.readComplete`, `generators.complete` and `alternativesComplete` distinguish access failures, incomplete generation evidence and problems with inactive alternatives. Check each section's coverage and limits even when the top-level read completed.

Review the named providers and applicable mod documentation before editing a profile. Do not change plugin flags, compact records or regenerate outputs solely on this report.
