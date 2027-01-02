# Text Assisted and optional Speech Broker contract

Proposed consumer requirements for 0.14.0 and later. The existing worker is
a historical reference. No device activation or speech dependency in the
base text flow. No speech implementation in Autotest 0.10.0.

Autotest owns runId, turnId, commandId, allowed intents, expiry, control owner
and idempotence. Text is always available. A prompt opens one turn with
choices and an expiry. Only a matching live reply advances that turn. User
control suspends automated inputs. Show a warning before handing control back
to automation, wait for explicit readiness when required, and verify the
game state again. Pause, cancel, timeout or disconnect leave actions suspended.
A screenshot request is a single authorized intent. Free text is conversation.
Persist decisions and timestamps in the run directory, never raw audio by default.

## Optional in-process transport

Agreed with Speech Broker on 2027-01-02. Prefer a versioned C ABI exported
by the already loaded SpeechBrokerModelWhisperRu.dll. Call only on a
background thread. Keep the ABI in a separate adapter. No subprocess, EXE
or Python dependency.

The provider's development source currently exposes only status to the
dialogue client. The x64 C export is
`uint32_t SpeechBrokerVoiceStatusV1(char* output, uint32_t capacity) noexcept`.
Use the loaded module and resolve the export at runtime. Supply a caller-owned
4096-byte buffer. The returned length excludes the terminating NUL. A zero
length, a length outside the buffer, a missing terminator or invalid UTF-8
means unavailable. The payload is the status object itself. No device or
action request follows from this discovery.

For status, require a v1 result with protocol=1, a sessionId string unique
to the lifetime of the DLL, boolean asr, tts, audio and speakListen fields,
string arrays languages, voices, issues and operations, and a model string.
Check the exact operation in operations and its capability before every
turn. The initial provider exposes operations=["status"]. Its gameAsr flag
only indicates in-game recognition. It reports dialogue_unavailable and
false for asr, tts, audio and speakListen.
Keep the exchange in text when a capability is missing or the session changes.

A possible future external channel is reserved as
\\.\pipe\SpeechBroker.v1.<pid>.<creationTimeText> using decimal FILETIME.
It is not part of the first transport. A local caller would require the
current user's server, verified PID, image, process creation time and
sessionId. Use the known game identity and never scan for arbitrary pipes.
Keep Bridge and Queue credentials outside that channel.

## Future dialogue semantics

The following UTF-8 JSON v1 shape is a request for future capabilities.
Use timeoutMs 100..180000. Keep duplicate protection across restarts in the client.
One request and one terminal response per unique id.

~~~json
{"version":1,"id":"turn-17","op":"speakListen","timeoutMs":30000,"args":{"text":"Ready?","voice":"ru_RU-irina-medium","inputId":"selected-in","outputId":"selected-out","maxMs":10000,"echoGuardMs":250}}
~~~

- status, devices, warmup with {} discover ASR, TTS, audio, selected device IDs
  and speakListen. Report unavailable components individually. No implicit
  default device or background listening. Pick the voice from status.voices.
  Share exclusive device ownership with game capture. The earlier worker
  uses a file lock and shares Local\SpeechBroker.Audio.v1 with the game.
  The planned DLL has no CLI lock. Pause game capture explicitly before a turn.
- listen(inputId,maxMs), transcribe(wav), speak(text,voice,outputId),
  synthesize(text,voice,wav). A matching successful speak requires played=true,
  outputId and audioMs. A WAV file or elapsed duration cannot confirm playback.
- speakListen uses one deadline and device reservation. Close output before
  input, wait echoGuardMs (0..3000), then listen once (maxMs 500..120000).
  Before confirmed playback return ok=false and error={code,message} on failure.
  After playback return ok=true and result containing playback and exactly one
  of utterance or listenError={code,message}. No claim of room echo cancellation.
- Require version=1, matching id, final=true, utteranceId=id, nonempty text,
  language, audioMs and ordered segment times inside the audio. Record timing
  for playback, capture, recognition and round trip separately. Output completion
  cannot prove a player heard a warning.
- busy, incomplete, no_speech, ambiguous negation, expired or mismatched reply,
  lost response and process death never dispatch or replay a command. Fall
  back to text. Accept whole expected phrases only. Test «Я готов», «Я готова»,
  «Я не готов», «Я не готова», «Снять», «Снять не надо», «Не снимай», «Отмена»
  and near misses «Готовь», «Топ». Require an independent confirmation for
  consequential actions. ASR may omit negation.

Text alone must pass all handoff cases without the broker installed.
Use loopback for contention, silence, delayed digital copy, mixed echo, negative
phrases, duplicate IDs, late replies, disconnection and partial success. Qualify
real devices separately by explicit opt-in. Report median and p95 latency per
model and machine. A speech update must not change the game action schema.
