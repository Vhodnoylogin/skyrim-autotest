# Autotest 0.11.0 interaction checks

Use an isolated test profile, local saves and the [native action guide](native-actions.md).
All gameplay changes below belong to that disposable run. Request a fresh
Queue permit for each write. After each load obtain the new session and
generation from the catalogue. A command receipt proves only what the
action measured. Check its effect separately in the game.

## Main menu and character

1. Read the open layers and the enabled entries. Enter New Game, then
   observe the selected row and confirmation. For an alternate start verify
   the provider and use regular confirmation. For a vanilla start request
   the quick start and check that the editor appears. Restore the previous
   selector while the editor remains open. Record MQ101 stage and movement,
   looking and activation after the character enters the world. Stage 1000
   alone does not prove quest completion.
2. In each available editor, enumerate races and controls. Refresh the list
   and verify that the old observation can no longer change the race.
   Change race, sex, built-in head preset and weight. Check the character
   state twice after each edit. Validate the out-of-range refusal. Read the
   finish prompt, verify stale response refusal, confirm and name the
   character. Match name, race, sex, weight and recorded appearance data
   after closing the editor and after each load. Final mesh geometry and images require separate measurements.
3. Create two new ESS and SKSE pairs through the controller. Put a different
   inventory marker in each. In the running world load the older save by
   name. Check the changed generation, marker and rejection of an action
   from the previous generation. Return to the menu and quit. Require exit
   code zero and a confirmed Bridge checkpoint for both pairs.
4. Restart under a new operation in the same lease. Verify a new game
   process, creation time and plugin session. In separate trials test
   Continue and the load browser. For the browser choose the older save,
   attempt to confirm the other one and require refusal. Confirm the
   selected file. Compare actual inventory after loading. Two similar or
   truncated labels must never decide the result. Checkpoint once more and
   verify both pairs outside the managed profile before restoring it.

## Menus and attribution

* Use one known game message and a controlled Papyrus notification and
  message box. Check text, labels, callback module and candidate record
  independently. An unknown script must stay unknown.
* When installed, open the SKSE Menu Framework main window. Reject a
  second request based on the stale closed state and close the same window.
  Inspect SkyUI through the journal, select a mod and a page, refuse a
  heading, then highlight a toggle without activating it. Compare all
  option values before and after the selection. Close the panel and journal.
  For a first-run journal tutorial, verify its movie and top layer, reject
  a stale dismissal and confirm the current tutorial has gone. The VR
  fader can be visible over a transparent panel. Confirm that the closed
  panel refuses a second close and its cached rows cannot be acted on.
  Wait for the selected page to finish repopulating after each transition.
* Test the conversation list with an identified actor in the same loaded
  cell. Select a non-transactional topic, observe progression and end the
  conversation. Do not infer success just from the selected index.

### Optional native message fixture

Build the explicit `ATMessageSource` target from the configured world
observer build for the intended edition. Package only its DLL under
`SKSE/Plugins` in a separate test mod. Record its hash and verify the VFS
provider. From settled gameplay call the player's `Form.SendModEvent` with
`"ATMessageSource_Show", "", 0.0` once. This avoids firing a callback from
an intermediate journal close when Skyrim VR first shows its tutorial.
The prompt `AT fixture prompt` has one button, `Record`. The callback
belongs to `ATMessageSource.dll`. A successful answer produces a second
message, `AT fixture acknowledged`, without the original callback.
It must not inherit the first message's attribution. The fixture does
not link to Autotest, provide a dependency or ship in either player ZIP.
Repeat the ordinary profile runs without it.

Keep raw observations and save pairs in the private run directory. Verify
the selected profile, original saves, mod configuration, deployment, VR
settings and queue release after the test, including failed attempts.

## RaceMenu VR 2 exit diagnostic

This optional configuration has a reproducible exit failure on the tested
virtual headset. The base package was RaceMenu SE 0.4.20.0. RaceMenu VR 2
0.1.125 supplied `SKSE/Plugins/skee64.dll` (SHA-256
`b70b7d6272b04322ff546ece9d73abea27e9b7250ba6945de45499141bc8a350`).
The older `skeevr.dll` and an overriding loose VR editor movie were absent.
Menu Mouse Fix 1.7.1 was present. No files in those packages were modified.

In development run `20270102-204030-e1d6bf`, the editor exposed 10 races
and 194 controls. Race, sex, preset, weight and name matched after closing
and after loading the earlier save. Framework, notification, prompt and
MCM checks succeeded. The process then failed on desktop exit. Windows
reported `0xC0000005` at `skee64.dll+0x5D5455` (PID 46516), also observed
in two earlier trials (31604 and 37216).

Control run `20270102-204648-d84a91` excluded the Autotest game plugin,
the prompt fixture and SKSE Menu Framework. Bridge verified the absence
of `SkyrimWorldObserver.dll` and the hash above. DevBench had no Autotest
tool. The same exit fault occurred in PID 32772 after selecting Quit at
the initial main menu without starting a game. The external virtual
driver and other VR dependencies were still in use. This isolates the
failure from the need to run Autotest actions. It does not identify a
specific source defect. Neither trial qualifies this add-on for unattended
restart. Keep the stock editor and the optional configuration separate
when reporting results.
