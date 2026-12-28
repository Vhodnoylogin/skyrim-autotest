# Inspect saved MO2 profiles

Use this developer tool for a static review of a portable Skyrim SE or VR instance. It reads the saved lists, the Bridge file projection and candidate files. It does not start MO2, a generator or the game. Nothing is installed or repaired. All output goes to the terminal. Do not redirect the report to disk unless the owner requests it.

## Run from a checkout

Use the Python interpreter supplied with Skyrim Autotest. Point `--bridge` at the **parent** of the `mo2aibridge_research` package in a trusted MO2 API Bridge checkout. The checker imports `saved_profiles`, `profile_layers` and `generator_inputs` from that package. It requires saved/1 and generators/1 with `file_sources`, `readComplete` and `alternativeIssues`. A directory of standalone scripts or the package directory itself will fail with exit code 2.

The following PowerShell example assumes sibling checkouts. Supply the absolute instance path. Omit `--profile` to inspect all profiles. Repeat it to inspect selected names only.

```powershell
$root = 'D:\Skyrim Modding'
$py = "$root\Tools\Skyrim Autotest\python\python.exe"
$check = "$root\Repositories\skyrim-autotest\development\tools\compatibility\check.py"
$bridge = "$root\Repositories\mo2-api-bridge\development\src\main"
& $py -B -I -X utf8 $check --bridge $bridge --instance "$root\Mo2\mo2 se"
& $py -B -I -X utf8 $check --bridge $bridge --instance "$root\Mo2\mo2 vr" --profile SkyrimVR-Core --json
```

The checker uses its own full Autotest sources by default. To select another trusted checkout, pass its `development/common/src/main` directory as `--autotest`. The smaller set of Autotest modules bundled with the standalone Bridge tool lacks the PEX reader required for compatibility analysis. Start a fresh Python process when switching checkouts.

To inspect just the saved inputs with Bridge, run its package directly.

```powershell
$autotest = "$root\Repositories\skyrim-autotest\development\common\src\main"
& $py -B -I -X utf8 "$bridge\mo2aibridge_research" saved --autotest $autotest --instance "$root\Mo2\mo2 se"
```

Both commands work offline without an access token. The checker leaves Bridge's live observer unloaded. Leave the instance idle for a repeatable result. On a large installation, reading the projected meshes, archives and generator checksums can take several minutes.

### Optional installer evidence

The default scan uses the standard library to inspect linked ZIPs up to 16 MiB. Only unconditional FOMOD `requiredInstallFiles` entries and selected game file extensions are covered. An absent path can indicate a split installation. Optional install choices, nested installers and larger packages require separate review.

To compare names, lengths and CRC32 values with the table of a local 7z package, explicitly supply both a trusted executable and a linked filename from an active mod's `meta.ini`. Repeat `--package` for additional filenames.

```powershell
& $py -B -I -X utf8 $check --bridge $bridge --instance "$root\Mo2\mo2 vr" `
    --profile 'Example' --seven-zip 'D:\Tools\7-Zip\7z.exe' --package 'Example.7z' --json
```

Only this option runs an additional program. The command is restricted to listing the specified linked archives. It reads no passwords, extracts no files and runs no installers. A CRC match is a candidate match, insufficient to identify a variant when several members share it.

## Interpret the result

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
