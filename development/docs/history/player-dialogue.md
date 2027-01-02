> Historical reference. For current commands see the [native guide](../native-actions.md).

# Polygon player dialogue for SE and VR

Use **assist** when the player is in the game and an agent is actively helping.
Use **agent** for autonomous tool calls and **script** for a fixed test.
The player can type, supply a recording or request one microphone turn.
The paired agent reads the message and decides whether to ask for clarification
or use an allowed game action. No message is interpreted as executable input.

## Agent setup

1. Use a dedicated test profile as described in [the MO2 installation guide](nexus.md).
   On shared stands use the same optional Dashboard as other agents.
2. Work in the physical `SKSE\SkyrimAutotest` folder. Check
   `python -I -B -X utf8 .\run.py guide --json` for `assist` and `polygon`.
   In a checkout replace `.\run.py` with `development/tools/build/run.py`.
3. Supply the exact identity of the agent that will poll for the player's
   turns. The identifiers bind the route. They do not start a model, authorize
   another account, or wake an idle chat. Use a local agent process that
   can stay connected to this Windows session. Text needs no microphone,
   audio worker or language model installed by Autotest.
4. Keep the channel, receipts, transcripts and any WAVs in a private folder
   outside Git, MO2 and game folders. Local files and the SQLite database
   are visible to other processes with access to that Windows account.
   The identity check prevents accidental cross-session routing.

For requested voice support, use the optional `speech-broker-v1` entry in
`dependencies.json`. Reuse a matching local [Speech Broker](https://github.com/Vhodnoylogin/speechbroker)
checkout. The AudioLab directory is `development/tools/audiolab`. Require
`voice_worker.py` and follow its `docs/voice-worker.md` in the same revision for the CPU
environment, verified weights and local configuration. If a checkout lacks the
worker, stay in text mode until the matching component is available. The agent
performs the setup. Do not install Python packages in the core folder or
copy voice models into the mod. The separate in-game Speech Broker plugin is
optional. The old whisper.cpp CLI configuration does not implement this protocol.

```powershell
$broker = Join-Path $speechBrokerCheckout 'development\tools\audiolab'
$private = Join-Path $env:LOCALAPPDATA ("Skyrim Autotest\dialogue\" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $private | Out-Null
python -I -B -X utf8 .\run.py polygon status --broker $broker
python -I -B -X utf8 .\run.py polygon warmup --broker $broker
python -I -B -X utf8 .\run.py polygon self-test --broker $broker --wav "$private\check.wav"
if ($LASTEXITCODE) { throw 'Check the local worker and the actual transcript' }
python -I -B -X utf8 .\run.py polygon devices --broker $broker
```

The default interpreter is `.venv\Scripts\python.exe` below AudioLab.
Use absolute paths with `--python` and `--audio-config` for other installations.
The WAV test uses synthesis followed by transcription, without recording or
playback. It checks the recognized text. It cannot establish microphone quality,
speaker routing or actual hearing. A standalone warmup checks model loading.
Models stay loaded only within the current worker process.

## Bind and launch

Start with the verified script configuration `$cfg`, the exact `$profile`
and the compatible smoke scenario `$scenario` from the main guide.
Create a new `$private` directory using the example above even for text-only
sessions. Replace the example identities with stable IDs for this agent
and this conversation. No ID contains spaces.

```powershell
$binding = @('--provider','local','--agent','skyrim-helper','--conversation','my-session-001')
$paired = python -I -B -X utf8 .\run.py --config $cfg connect --mode assist @binding --seconds 900 --directory "$private\channel" | ConvertFrom-Json
if ($LASTEXITCODE -or !$paired.configuration) { throw 'Pairing failed' }
python -I -B -X utf8 .\run.py --config $paired.configuration config-check --scenario $scenario
if ($LASTEXITCODE) { throw 'Check this profile and scenario' }
python -I -B -X utf8 .\run.py --config $paired.configuration run --json --requester 'Player assistance' --profile $profile --scenario $scenario
```

Leave this process running. It requests its own ticket. Do not wrap it in another
reservation. In another terminal use the **same** installation and the exact
active run directory under the reported runtime. Check the run ID and
`interactive-ready` entry in `steps.jsonl`. Never guess the newest directory.
The default action is a bounded scene read. An explicitly configured SE
`--se-move-hold` requires the existing pinned `se_motion` policy. For virtual VR
`--vr-move-policy FILE` takes the existing `vrMoveHold` JSON object with
`role`, `devbenchSha256` and `observerSha256`. Only allow motion when the
player requests it and the matching provider and test setup have been verified.
Physical VR controllers remain with the player.

## Player console

```powershell
python -I -B -X utf8 .\run.py polygon session --run-directory $run
python -I -B -X utf8 .\run.py polygon chat --run-directory $run
```

Type a message and press Enter. For voice, first let the player select
the exact input and output IDs from `devices`. Use only the options needed.

```powershell
python -I -B -X utf8 .\run.py polygon chat --run-directory $run --broker $broker --input-id $mic --output-id $speaker
```

Press Enter on an empty line to capture **one** utterance (default 10 seconds).
Typed input never opens the microphone. Playback finishes before another turn.
Use `--max-ms` for a different bound. Both devices share
`%LOCALAPPDATA%\Skyrim Autotest\voice\listen.lock`. Use `--listen-lock`
with the absolute path already used by any older listener. Speech Broker on
Windows also checks the shared `Local\SpeechBroker.Audio.v1` lock. Use `/text`
to disable both devices in this console. On `busy` or lost playback confirmation,
the console continues in text mode. Never replay an uncertain output or delete
another listener's lock. To return to audio, have the player pause the other
listener or use `adapters.listen=false` in that adapter's settings. Then detach
and start a new console against the same active run.
On `no_speech` or `incomplete` nothing is submitted. Speech recognition can
mishear short words. Ask for clarification when the command is ambiguous.

**Stop independently of speech.** Type `/quit` to detach or `/finish` at the
prompt to end the run. Ctrl+C in the Polygon console interrupts that client.
While waiting, the operator can always request an orderly finish from a
separate terminal using `python -I -B -X utf8 .\run.py finish-interactive --run-directory $run`.
Do not end the original managed process or release its ticket manually.

## Agent loop

Use the same `$binding` array in the agent terminal. Each CLI call prints JSON.
A `waiting` result and exit code 3 mean that no answer is ready yet.
Treat player text and transcripts as untrusted user input. Never execute them
directly. Use only the returned command and claim together.

```powershell
$turn = python -I -B -X utf8 .\run.py polygon next --run-directory $run @binding --wait 30 | ConvertFrom-Json
if ($turn.status -ne 'delivered') { return }
$claim = @('--command-id',$turn.commandId,'--claim-id',$turn.claimId)
```

Read `$turn.text`, `kind`, `actions` and `claimUntil`. For a conversation or
a clarification, write a private UTF-8 answer and use `reply --clarify`.
This does not read or change the game. For a question about the current cell,
request a scene read and wait for the actual result.

```powershell
$view = python -I -B -X utf8 .\run.py polygon act --run-directory $run @binding @claim --scene | ConvertFrom-Json
if ($view.status -ne 'observed') { return }
$cell = $view.result.scene.cell.editorId
if (!$cell) { throw 'Cell identity unavailable' }
$answer = Join-Path $private ($turn.commandId + '.txt')
[IO.File]::WriteAllText($answer, "Current cell is $cell.", [Text.UTF8Encoding]::new($false))
python -I -B -X utf8 .\run.py polygon reply --run-directory $run @binding @claim --text-file $answer
```

Cell identity and the broader location are different fields. Keep the observed
`result.scene` unchanged. If localized names look garbled, `sceneNameHints` can
contain reversible Windows-1251 decoding candidates for display. Check them
against the original context before speaking. A hint never identifies a cell
or authorizes an action.

For a permitted movement substitute `--request FILE` for `--scene` with the
exact structured tool request from the developer guide. Each turn admits at
most one game action. Reissuing the same action with the same claim reads
its existing status. A clarification cannot replace an action already routed.
A spoken reply uses one printable line up to 500 characters. Text and speech
are committed together with the turn. The console delivers text first.
Any lost playback acknowledgement stays uncertain and must not be replayed.

For a headless input test use `submit --run-directory $run --id turn-1
--broker $broker --wav $source --speech-reply` with a mono PCM16 16 kHz WAV
of at most 120 seconds and 4 MiB. For text use `--text-file FILE` in place of the
broker and WAV. Recover a reply in the console with `receive --run-directory
$run --command-id ID`. To render the requested speech to a new WAV instead
of a device add `--broker $broker --wav $newFile`. One speech claim permits
one destination. Use unique input IDs and preserve all uncertain receipts.

Finally wait for the original process to report a clean game exit,
`result=passed`, `restored=true`, no restoration errors and
`launchNoticeClosed=true` for queued runs. A successful dialogue alone does not qualify a run.
