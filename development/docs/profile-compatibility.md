# Inspect saved MO2 profiles

Use this developer tool for a static review of a portable Skyrim SE or VR instance. It reads the saved lists, the Bridge file projection and candidate files. It does not start MO2, a generator or the game. Nothing is installed or repaired. All output goes to the terminal. Do not redirect the report to disk unless the owner requests it.

## Run from a checkout

Use the Python interpreter supplied with Skyrim Autotest and the MO2 API Bridge source checkout containing `saved_profiles.py` and `profile_layers.py` (saved/1). The following PowerShell example assumes sibling checkouts. Supply the absolute instance path. Omit `--profile` to inspect all profiles. Repeat it to inspect selected names only.

```powershell
$root = 'D:\Skyrim Modding'
$py = "$root\Tools\Skyrim Autotest\python\python.exe"
$check = "$root\Repositories\skyrim-autotest\development\tools\compatibility\check.py"
$bridge = "$root\Repositories\mo2-api-bridge\development\tools"
& $py -B -I -X utf8 $check --bridge $bridge --instance "$root\Mo2\mo2 se"
& $py -B -I -X utf8 $check --bridge $bridge --instance "$root\Mo2\mo2 vr" --profile SkyrimVR-Core --json
```

An optional `--autotest` selects a separate Autotest `development/common/src/main` directory. The program imports code from these trusted checkouts. No network API or access token is required.

## Interpret the result

The compact report shows the largest example of each rule with a recommended check. JSON contains all findings with counts and selected examples per group. Edition-specific diagnostics are derived from the inputs, not from a list of known bad mods.

| Exit | Interpretation |
| --- | --- |
| 0 | The requested reads completed and no checked hard error was found. Review risks before drawing conclusions. |
| 1 | At least one hard inconsistency, such as a local light-plugin ID beyond 0xFFF, was found. |
| 2 | Inputs changed, a document or record could not be read, or the projection is incomplete. This takes precedence over 1. |

`readComplete` describes only the requested reads. `liveVerified` is always false. The report has four levels. An `error` is a direct inconsistency, a `gap` is missing evidence, a `risk` requires confirmation, and `review` includes optional or inherited conditions. A clean static result cannot certify a game session.

- The Bridge index provides loose winners, lower providers, inactive layers and Root Builder candidates. A disabled layer never satisfies a required master. A projected plugin may still be unstarred. Implicit base masters are checked in the saved order without requiring stars. Missing or contradictory documents prevent a complete result.
- The TES4 reader checks required masters and their order, resolves identities in each plugin's local master space and checks a light plugin's own IDs separately from overrides. Only selected record classes are decoded for direct VMAD bindings. Fragment scripts, aliases and script behavior are outside this check.
- Armor links are followed from the winning ARMO to the winning ARMA and exact mesh path. A path already present on the same base-game addon is shown separately. An unresolved model path remains a candidate for investigation, especially with generated outfits and weight variants.
- `archiveCandidates` distinguishes INI lists, active plugin stems and the VR-specific `Skyrim_VR - Main.bsa` hint from `archives.txt` with an active VR master. A saved archive list alone does not establish runtime mounting. Only archive member names and bounds are inspected. Loose PEX declarations are parsed separately. A little-endian payload-only object size is reported only after full offline parsing. Live PEX admission stays strict.
- DLL companion findings require a specific disabled-plugin diagnostic string. This does not prove execution of that code path. Only active SPID assignment targets are grouped. Exclusions, filters and comments cannot establish required dependencies. A missing target may be optional.
- Generator candidates and winning behavior paths help locate conflicting output. Mod names cannot prove that a tool ran or that its output is current. Root candidates do not prove deployment in the game directory.
- Profile documents and the projection are rechecked through Bridge. Game and profile archive settings, including missing files, are rechecked separately. Changes invalidate the result. The reads do not constitute an atomic filesystem snapshot.

Inspect the named winning files and applicable mod documentation before editing a profile. Do not change a plugin's flags or compact its records on the strength of this report.
