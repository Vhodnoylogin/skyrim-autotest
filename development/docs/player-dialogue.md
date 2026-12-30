# Player dialogue for SE and VR

Use the [voice API](#speak-with-a-player) for hands-free conversation with
the agent during a manual session. Use [Polygon](#agent-setup) when a
managed run also needs a paired text or audio inbox.

## Speak with a player

Autotest gives the active agent one final transcript at a time. The agent
can warn the player before a measurement and say when it is safe to move.
The optional [Speech Broker](https://github.com/Vhodnoylogin/speechbroker)
worker handles the audio devices, local speech recognition and synthesis.
An agent must stay connected and request a turn. Idle chats cannot hear
the player. The microphone opens only for the requested listening window.

1. Follow the [worker setup](#agent-setup) below. Test a WAV first. Ask the
   player which input and output to use. Copy their exact IDs from `polygon devices`.
   For a combined question and reply use a worker advertising `speakListen`.
2. Create a private UTF-8 JSON file outside the game, MO2 and repositories.
   The example assumes AudioLab's default interpreter and `audio.json`.
   Optional `python` and `audioConfig` select absolute local files. Share the
   same absolute `listenLock` with the game adapter and all other audio clients.

```json
{
  "broker": "D:/Tools/SpeechBroker/audiolab",
  "listenLock": "D:/Tests/audio/listen.lock",
  "inputId": "replace-with-the-selected-microphone-id",
  "outputId": "replace-with-the-selected-headphones-id",
  "voice": "ru_RU-irina-medium",
  "echoGuardMs": 250
}
```

3. Have the agent host start Autotest over MCP stdio with a fresh work folder.
   The following example is for an already running manual play session. It
   takes no ownership of the game, MO2 or the launch ticket. Keep the normal
   external ticket for the full manual run on shared stands.

```powershell
python -I -B -X utf8 .\run.py api --mode voice --work D:/Tests/visit01 --voice-config D:/Tests/audio/voice.json
```

The same `--voice-config` enables speech on a normal `api --profile …` host.
The host controls the devices and the manual game binding. Tool arguments
cannot supply a command line, a file, a PID or an audio device.

| MCP tool | Example arguments | Expected result |
| --- | --- | --- |
| `autotest_voice_status` | `{"warmup":true}` | Check `inputReady`, `outputReady` and model warmup before putting on the headset. |
| `autotest_listen` | `{"event":"pose.1","prompt":"Приготовьтесь. Скажите, когда будете готовы.","maxMs":12000}` | Wait for playback, then listen once. Read `heard`, `utterance.text` and `intent`. |
| `autotest_speak` | `{"event":"pose.2","text":"Сейчас сделаю замер. Замрите на три секунды."}` | Require `playback.played` before beginning an already authorized measurement. |
| `autotest_speak` | `{"event":"pose.3","text":"Замер завершён. Можно двигаться."}` | Say this only after the action has actually finished. |

Use a fresh event ID for each request. IDs accept 1–96 ASCII letters,
digits and `._:-`. Autotest reserves them in `work/voice` before speaking
or listening. Reopening the same folder cannot replay a turn. The local
markers contain no audio or transcript. The transcript goes to the agent
and may appear in the agent's own history.

A prompt and reply use one `speakListen` reservation. Output drains before
the microphone opens. The guard is configurable from 0 to 3000 ms. It
cannot remove all room echo. For a plain microphone turn omit `prompt`.
Use `maxMs` from 500 to 30000, default 10000. On an older worker with
`speakListen=false`, use separate `autotest_speak` and `autotest_listen`
calls. They do not reserve both devices across the gap.

Prefer a complete reply. Short words are harder to distinguish by ear.

| Player says | Agent receives | What to do |
| --- | --- | --- |
| `Я готов`, `Я готова` | `ready` | Announce the next measurement before starting it. |
| `Я не готов`, `Я не готова`, `Подожди` | `wait` | Pause and wait for fresh confirmation. |
| `Отмена`, `Не снимай`, `Снять не надо` | `stop` | Drop the pending step. |
| `Сделай скриншот`, `Снять` | `screenshot` | Check `capturePending` and use that reply's ID for one shot. |

The agent receives the whole transcript, timed segments, language, duration
and utterance ID. Only complete phrases match. Leave unclear words such as
`Готовь` or `Топ` as ordinary `speech` and ask the player to clarify.
A transcription may miss a negation. A readiness hint only applies to the
current low-risk step and never authorizes a consequential action. On a
negative, unclear or missing reply, pause. `heard=false` and `listenError`
after a prompt still carry the playback receipt. On errors, timeout or lost
acknowledgement, use text to clarify. Never automatically retry.

### Take one screenshot on request

Manual `--mode voice` can also offer `autotest_voice_capture`. For each new
game, put its actual `pid`, process creation FILETIME (`birth`), absolute
executable path and DevBench port in `capture` in the private settings.
Get the exact identity with `skyrim_autotest.native.identity(pid)` using
the current local game process. These are example values only.

```json
{
  "capture": {
    "game": {"pid": 1234, "birth": 134430000000000000, "path": "D:/Games/SkyrimVR/SkyrimVR.exe"},
    "port": 8080,
    "provider": "autotest-vr-png"
  }
}
```

Choose a registered renderer. The example requires the optional VR original
PNG provider. If there is only one eligible registered renderer, omit
`provider` to select it. An alternative for a game without a renderer is
to replace `provider` with `window`. This uses a separately installed
[FFmpeg](https://ffmpeg.org/download.html) with the Windows `gfxcapture`
filter. Use `ffmpeg -h filter=gfxcapture` to check `hwnd` support. Pin
`ffmpeg.exe` with `Get-FileHash -Algorithm SHA256`. Choose one visible
game window from `native.focus_owned(identity)['ownedWindows']`.

```json
{
  "window": {
    "hwnd": 5678,
    "ffmpeg": "D:/Tools/ffmpeg/bin/ffmpeg.exe",
    "sha256": "replace-with-the-lowercase-sha256-of-that-executable"
  }
}
```

When the player says `Снять` or `Сделай скриншот` during a listening turn,
look for `capturePending=true`. Pass just the latest `utterance.utteranceId`
as `{"utteranceId":"…"}` to `autotest_voice_capture` within 30 seconds.
The next turn invalidates it. The agent announces a countdown and the tool
checks the current game and DevBench 1.44.0+ again before taking one frame.
It confirms completion only after checking the saved PNG and its SHA-256.
If completion audio fails, keep the verified result and report it in text.

Window capture records the game's mirror window with its visible interface.
It never falls back to a desktop or a stock game screenshot. Both paths
save to `work/voice/screenshots`. File verification does not establish what
the player saw in the headset or that the content passes a visual test.
For strict managed capture use the existing paired owner action and pinned
provider instead.

## Polygon dialogue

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
