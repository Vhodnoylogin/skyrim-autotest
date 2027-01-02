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
