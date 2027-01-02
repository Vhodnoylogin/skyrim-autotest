# Text Assisted and optional Speech Broker contract

Proposed consumer requirements for 0.14.0 and later. The existing voice branch
uses worker v1. No device activation or speech dependency in the base text flow.

Autotest owns runId, turnId, commandId, allowed intents, expiry, control owner
and idempotence. Text is always available. A prompt opens one turn with
choices and an expiry. Only a matching live reply advances that turn. User
control suspends automated inputs. Show a warning before handing control back
to automation, wait for explicit readiness when required, and verify the
game state again. Pause, cancel, timeout or disconnect leave actions suspended.
A screenshot request is a single authorized intent. Free text is conversation.
Persist decisions and timestamps in the run directory, never raw audio by default.

## Worker v1

Local subprocess, UTF-8 JSON lines over stdin/stdout. Diagnostics on stderr.
Use timeoutMs 100..180000. Keep duplicate protection across worker restarts in the client.
One request and one terminal response per unique id. Example:

~~~json
{"version":1,"id":"turn-17","op":"speakListen","timeoutMs":30000,"args":{"text":"Ready?","voice":"ru_RU-irina-medium","inputId":"selected-in","outputId":"selected-out","maxMs":10000,"echoGuardMs":250}}
~~~

- status, devices, warmup with {} discover ASR, TTS, audio, selected device IDs
  and speakListen. Report unavailable components individually. No implicit
  default device or background listening. Pick the voice from status.voices.
  Share one absolute --listen-lock across live workers. The game DLL and worker
  coordinate through the named Windows event Local\SpeechBroker.Audio.v1.
  Pause game capture explicitly before a turn. The DLL does not read the CLI lock.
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

Acceptance: text alone passes all handoff cases without the worker installed.
Use loopback for contention, silence, delayed digital copy, mixed echo, negative
phrases, duplicate IDs, late replies, disconnection and partial success. Qualify
real devices separately by explicit opt-in. Report median and p95 latency per
model and machine. A worker update must not change the game action schema.
