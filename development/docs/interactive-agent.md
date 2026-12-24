# Agent input for an owned interactive session

In an MO2 installation, `Autotest.cmd connect --mode assist --agent AGENT_ID
--conversation CHAT_ID` prepares a paired channel. Use a new settings folder
for each binding. Launch a scenario with that configuration and attach to its
live run with `Autotest.cmd attach-interactive --run-directory RUN --check-http`.
Start `Polygon.cmd` in a terminal to chat, or use `Polygon.cmd listen` with the
voice configuration. The agent must be connected to handle the player's messages.
`/quit` closes the chat. `finish-interactive` requests cleanup of the session.

Use this optional route with an already prepared, owned SE or VR session.
Each input can produce one explicit action. Scene observations are available
by default. Movement, owner takeover and original capture are opt-in. The agent
interprets human input and can queue a linked text or speech reply after the
executor observes the result.

Add these fields to the external game configuration. Use the real agent
binding and distinct source IDs for the chosen text and voice inputs.

```json
{
  "interactive_session": {
    "channelConfig": "D:/TestBench/commands/channel.json",
    "maximumSeconds": 600,
    "sourceId": "operator.actions",
    "allowedTools": ["inspect"],
    "manageCommandEndpoint": true,
    "agentInput": {
      "binding": {"provider": "codex", "conversationId": "EXACT-CHAT", "agentId": "EXACT-AGENT"},
      "textSourceId": "player.text",
      "voiceSourceId": "player.voice"
    }
  }
}
```

Initialize the external channel with `python -m skyrim_autotest.command_bus
--config PATH init`, without a session argument. Start an authorized run using
[the local CLI](standalone.md) or the installation's selected orchestrator.
The `interactive-ready` event gives the actual
`agentInput.sessionId`, its fixed agent binding and the separate executor session.
The runner creates the pair once and closes routing when its hold ends.

When the run is ready, read the model binding, player session and source
IDs directly from its run directory.

```text
python run.py attach-interactive --run-directory <runtime/runs/run-id> --check-http
```

Use the returned `channelConfig` with the local MCP client and
`agentInput` for its input session. The command reads this run's open
paired route and expiry. With `--check-http` it also checks the local
authenticated listener used by ASR. Omit that option for a local SQLite
MCP client when no listener is needed.

1. Submit text to the agent input session with `kind` set to `text`, the
   configured text source and a durable, unique `sourceEventId`. For speech,
   start [ASRBridge](#asr-input-from-the-run-directory) with the exact input session and configured
   voice source. It forwards final utterances while the agent is busy. Keep
   transcripts, audio and the channel database in private external storage.
   Once the owned input route closes or expires, it refuses new events.
   An identical retry of a previously accepted event still returns its original
   command ID. A refused new utterance does not advance the forwarding cursor.
2. The agent claims the input with `next` and records `delivered` using the
   exact command ID and claim. After interpreting it, use `route-action`
   with `sessionId`, `commandId`, `claimId`, `binding` and the following
   `action` object. An identical retry returns the same executor action ID.

   ```json
   {"schemaVersion": 1, "operation": "tool", "tool": "inspect", "args": {"kind": "scene"}, "timeoutSeconds": 5}
   ```

3. Use `action-status` with `sessionId`, `commandId` and `binding`. The read
   is accepted after the run-owned DevBench process, endpoint and sampled
   world identify a loaded scene within the action and input deadlines. A
   late native reply can remain in the journal while the action is uncertain.
   A completed, observed result allows the agent to report the returned evidence.
4. Use `reply-action` with the original claim, `channel` set to `response`
   or `speech`, and the interpreted `text` reply. An external adapter claims
   the matching outbox item, sends or plays the result, and records delivery.
   Its `outbox-complete` result must have `outboxId`, `commandId`, `binding`
   and `receiptRef` from the actual output provider. SQLite checks the
   association. The output adapter establishes actual chat delivery or playback.
   Complete the original agent input with `complete` after handling it.

For command-line calls, use `python -m skyrim_autotest.command_bus --config PATH
OPERATION --json-file ARGUMENTS.json`. The authenticated loopback and stdio MCP
transports expose the same operations. `action-status` lists queued replies and
their provider receipt references separately from the native observation.

### Local terminal text

Use the run directory to send a text command from an operator terminal.
Give each new command a unique source event ID. An exact retry uses the
same ID and text.

```text
python run.py owner-text submit --run-directory <runtime/runs/run-id> --source-event-id <unique-event-id> --text-file <private/command.txt>
python run.py owner-text receive --run-directory <runtime/runs/run-id> --command-id <returned-command-id> --receipt-directory <private/receipts> --wait-seconds 20
```

For short commands, `--text` accepts text directly instead of a UTF-8
file. The model still claims the command, requests an allowed action
and uses `reply-action` with `channel:"response"` after observing it.
The receive command shows just that linked reply in interactive stderr
and writes machine-readable status to stdout. Keep the terminal open
until delivery completes.

Terminal output escapes control characters and has a create-only
intent and receipt. An uncertain output requires review. Repeating
receive for an already delivered reply returns its receipt reference.
The receipt records a flushed terminal write. Confirm that the player
read the reply during an operator test.

### Check voice input without starting Skyrim

Use the portable directory with the semi-test component or a Python environment
with the wheel installed. Supply a local whisper.cpp CLI with JSON output
support and a matching model. Create a private UTF-8 file outside the install
and any Git checkout, for example `C:/Autotest/voice/asr.json`.

```json
{"cli":"C:/Whisper/whisper-cli.exe","model":"C:/Whisper/ggml-small.bin","language":"en"}
```

Use a PCM16 mono 16000 Hz WAV with the phrase "Check location" followed by
two seconds of silence. Use a new session directory for each replay.

```powershell
python -X utf8 -m skyrim_autotest.voice_listener --asr-config C:/Autotest/voice/asr.json --session C:/Autotest/voice/replay-01 --replay-wav C:/Autotest/voice/check.wav --wake check
```

Expect one accepted record in `heard.jsonl`, one `pause` in `audioEndpoints`
and empty `rejections`. Check the actual transcript. A successful replay
with zero records means no command was accepted.

| Result | What to check |
| --- | --- |
| Empty endpoints | No speech crossed the configured threshold. |
| `capture_interrupted` | Recording ended before the pause. Include more trailing silence (default pause 1.6 seconds). |
| `utterance_limit` | Split the recording into shorter phrases with pauses. |
| `wake_required` | Check recognition of your wake word and the conversation window. |
| `empty_transcript` or `non_speech` | Review the audio, language and transcription. |
| `before_control` | The audio predates the current control period. Give a fresh command. |

Replay does not open a microphone or send the transcript to the game.
Keep audio and logs private. Never forward a replay directory to a live game.

### Live microphone input

With permission, list device names first. The first command below only lists
inputs. The second records audio and transcripts until you stop it with Ctrl+C.
Choose one unique device name fragment. Use the same shared lock path for all
listeners on this PC and a fresh session directory. Never bypass a busy lock.

```powershell
python -X utf8 -m skyrim_autotest.microphone_probe
python -X utf8 -m skyrim_autotest.voice_listener --asr-config C:/Autotest/voice/asr.json --session C:/Autotest/voice/live-01 --device "Your microphone" --listen-lock C:/Autotest/voice/listen.lock --wake check
```

The wake word opens a conversation window. Later utterances can be accepted
without repeating it. Use the live session's `heard.jsonl` below. Keep the
listener health port disabled unless needed. It is separate from the agent
channel and MO2 Bridge. Stop recording when the supervised test ends.

### ASR input from the run directory

The ASR forwarder can use the same run directory directly. Keep the
final utterance stream and cursor explicit. Choose `--after` for a new
cursor after reviewing the source sequence. This example assumes a new,
empty source and cursor.

```text
python run.py asr-bridge --run-directory <runtime/runs/run-id> --source <private/heard.jsonl> --state <private/forwarder.json> --after 0 --serve
```

### External Windows speech output

List the exact SAPI device and voice tokens without playing sound.

```text
python run.py owner-speech devices
```

For one authorized spoken reply, use the active run directory and the
explicit output and voice token IDs.

```text
python run.py owner-speech deliver --run-directory <runtime/runs/run-id> --receipt-directory <private-receipts> --output-token "<output-id>" --voice-token "<voice-id>" --wait-seconds 20
```

The consumer takes the first linked speech reply for an observed action. It
reserves that output before invoking SAPI. A completed playback has an immutable
intent, the terminal provider stream and a receipt whose SHA-256 is named by
`receiptRef`. Keep these files with the private command evidence. Playback
uncertainty blocks the item for review. The receipt covers Windows playback to
the configured endpoint. Confirm audibility with the owner; send text replies
through the separately bound response host.
The explicit `--config`, `--session-id` and `--binding` form remains
available for callers with the exact session parameters.
[Windows SAPI speech interface](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ms723602(v=vs.85))

## Optional SE movement

For an SE profile with the [fenced movement provider](platform.md), add
`"seMoveHold": true` to `interactive_session`, add `platform` to `allowedTools`
and configure the exact `se_motion` DLL pins. The ready event advertises
`agentInput.actions`; only use this action when it contains `se-move-hold`.
Submit it through the same `route-action` operation.

```json
{
  "schemaVersion": 1,
  "operation": "tool",
  "tool": "platform",
  "args": {
    "operation": "input.perform",
    "request": {
      "domain": "se-gameplay",
      "action": "move-hold",
      "direction": "forward",
      "durationSeconds": 2,
      "locomotion": "not-swimming",
      "minimumTravelGameUnits": 10
    }
  },
  "timeoutSeconds": 25
}
```

The executor assigns the movement ID from the original linked command. The
declared timeout must cover the hold plus at least 18 seconds, and the current
session and claims must afford that budget. The executor requires the admitted
native keyboard and locomotion provider, the same ready player and world,
sampled horizontal movement, a generation-bound release, and neutral input.
The result distinguishes the requested mapped control from observed
displacement. Sampled motion does not establish direction in world
coordinates or continuous movement between samples. An uncertain result must
be reviewed before another mutation. Live movement and voice delivery for this
route require separate qualification.

## Optional VR forward input

Configure `interactive_session.vrMoveHold` with `role` (the left or right
wand that controls direct movement in this test profile), `devbenchSha256`,
and `observerSha256` (the loaded `SkyrimWorldObserver.dll`). Add `platform`
to `allowedTools`. Use this scope only with the owned virtual OpenVR file
adapter and the exact direct-wand profile. The executor reads the current
game settings for direct movement and quick teleport. It does not set either
option or bring the application to the foreground. The ready event advertises
`vr-move-hold` on a VR profile configured for this route. When
`allow_background_physical_vr` is enabled, the file driver can deliver a
bounded movement in the background. Read the observed player displacement
and the final neutral controller state before reporting success.

```json
{
  "schemaVersion": 1,
  "operation": "tool",
  "tool": "platform",
  "args": {
    "operation": "input.perform",
    "request": {
      "domain": "vr-gameplay",
      "action": "move-hold",
      "direction": "forward",
      "durationSeconds": 1.5,
      "minimumTravelGameUnits": 10
    }
  },
  "timeoutSeconds": 25
}
```

This requests a Vive north-trackpad pulse on the configured role while leaving
the original HMD and controller poses in place. The sampling interval is
1–2 seconds, with a driver lease of at most 4 seconds. The action timeout
must cover the selected interval plus 16 seconds and is capped at 32 seconds.
The last five seconds of the capped operation are reserved from active input
for cleanup and final observations. The adapter requires the original
driver and game-context OpenVR readings, increasing World Observer samples
for the same player and cell while input is active, and a confirmed neutral
release and settled player afterward. It refuses a failed or uncertain
observation without replaying the pulse.

This path measures sampled horizontal displacement with generated virtual
devices. Actual heading, between-sample continuity and real headset and
controller operation still need dedicated observations. The receipt names the
virtual backend separately from the DevBench transport's OpenVR source label.

## Owner control and original PNG

Add `"ownerScene": {}` to the paired interactive session and add `platform`
to `allowedTools` to admit takeover. Prepare the desired scene with normal
scenario steps before the hold. When the owner asks to take over, route

```json
{"schemaVersion": 1, "operation": "tool", "tool": "platform", "args": {"operation": "control.handoff"}, "timeoutSeconds": 15}
```

The executor verifies ready gameplay and the owned foreground window, then records
the handoff before replying. It keeps the session available for scene reads,
the optional screenshot and `finish-interactive`. By default, automated movement
is refused after handoff for the rest of this hold. The owner's ordinary game input is
independent from the automation queue.

- SE and virtual VR confirm neutral synthetic input before handoff.
- With the [installed SteamVR route](vr-startup.md), handoff reads the active
  SteamVR scene, installed driver, game OpenVR mapping and calibrated headset.
  It requires the original owned game and leaves device input to the player.
  The handoff records scene readiness. Physical controller actions still require
  a live observation of input and its result.

If the executor confirms that another window has foreground while the same owned
scene remains ready, it returns `owner-focus-required` with `executed: false`.
The agent can send a linked reply asking the owner to focus Skyrim. The hold
stays open, and a fresh owner command can request handoff after focus changes.
The executor neither activates the window nor replays the refused request.

For capture, add `capture` to `allowedTools` and set `ownerScene.capture` to an
exact provider policy.

```json
{
  "provider": "openshaders",
  "devbenchSha256": "<actual strict host SHA-256>",
  "module": {
    "basename": "CommunityShaders.dll",
    "sha256": "<actual renderer DLL SHA-256>",
    "descriptorSha256": "<actual capture registry descriptor SHA-256>"
  }
}
```

Use the matching strict capture contract and an admitted provider for the chosen
edition. See the recipes for [SE](photography-se-capture.md) and
[Skyrim VR](vr-original-capture.md).
On the installed VR route the executor checks the same hardware scene before and
after requesting the original frame. After takeover, let the
player arrange the view and request

```json
{"schemaVersion": 1, "operation": "tool", "tool": "capture", "args": {"kind": "original-png"}, "timeoutSeconds": 20}
```

The action preserves the camera and time scale and requires a fresh, verified
PNG from the registered provider with its original `capture.ready` and
`capture.saved` events. The result identifies the owned path, dimensions,
digest and prior handoff. The final evidence manifest includes the original
PNG and receipt. The player can inspect the image for content and composition.
A failed or uncertain capture retains a diagnostic receipt and keeps the
owner's session available for observation or finish within the original
window. Review an uncertain result before requesting further captures.

After the run closes, replay the original PNG with the action ID returned for
that capture.

```text
python run.py verify-owner-capture --run-directory <archived-run> --action-id <capture-action-id>
```

Keep the original `state.json`, `result.json`, `steps.jsonl` and `evidence/`
directory. The verifier matches the handoff, strict DevBench declaration,
provider ready/saved events, collected PNG and original command completion.
It returns exit 2 if the evidence is missing or disagrees. Archives made before
the strict declaration was retained cannot supply the new proof. The verdict
covers capture provenance. Visual quality, physical input and speech
delivery require their own evidence.

The run journal links `interactive-source-bound`, the original `inspect` record
with `interactiveActionId` and `clientRequestId`, and
`interactive-observation-completed`. A routed scene result includes the
transition key and the native event cursors bracketing its sample in
`worldEvidence`. Ordinary cell travel can advance the cursor in the same
world. A save load, a new game, a gap in the event stream, loss of the owned
process, or an expired action deadline prevents a linked observation. An
active probe still follows its own reference validity rules.

The close record retains up to 256 linked
actions with output status and any receipt references already recorded, with an
explicit completeness flag. Let the output adapter record its receipt before
finishing if that receipt is required in the run archive. Private human input
and reply text remain in the command channel. A movement result also links the
original platform and native records under the same interaction ID, and
identifies the complete motion receipt in `seMotionAttempts` or `vrMotionAttempts`
by ID and SHA-256.
See [offline and native acceptance](validation.md) for evidence scope.


### Return control to automation in the same session

For SE with `seMoveHold` or virtual VR with `vrMoveHold`, set
`"ownerScene": {"returnHotkey": "ctrl-shift-f10"}` in `interactive_session`.
Keep the existing `platform` and `inspect` permissions and agent binding.
The setting is optional. Omit it if the chord conflicts with other software.
It does not enable synthetic input on a physical headset.

After takeover, stop player input and release your controls. In the original
game cell, close menus, keep Skyrim in front and wait for any action to finish.
Hold Ctrl+Shift+F10 for about one second, then release all three keys. The
executor samples the local Windows chord while idle. It checks foreground,
owned world, scene and neutral synthetic controls. This is a local input
gesture, not proof of who pressed the keys or physical device inactivity.

Wait for `interactive-owner-returned` in `steps.jsonl` and
`interactiveSession.ownerReturn` in the run state. A refused gesture leaves
the player in control. If focus was lost or the chord was missed, release
all keys and try a fresh gesture. No automatic input is sent by returning.
Send a **new** movement request. Even an action linked later to a player
command already in the queue at return is refused. The cutoff uses the local
queue's receipt order, not audio capture time. Do not forward buffered speech
from the previous control period.

Each hold supports one handoff and one return. Original owner captures must
finish before return. The original handoff remains in the archive. An
uncertain action cannot be cleared by the hotkey. Use `finish-interactive`
to end the session when resumption is unavailable.
