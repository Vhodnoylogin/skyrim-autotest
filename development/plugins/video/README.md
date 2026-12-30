# Autotest Video 0.1.0

Record a demonstration of one managed Skyrim SE/AE or VR session. Capture uses
[Windows Graphics Capture through FFmpeg](https://ffmpeg.org/ffmpeg-filters.html#gfxcapture).
In VR the source is the game's desktop mirror. The recorder has no desktop,
audio, mouse cursor or microphone input. It does not control the camera.
The image is centered without cropping. Choose a square output such as
1080×1080 for a square VR mirror to fill the frame. Keep the window at the
same size throughout a take. Resizing interrupts recording.

## Set up once

1. Use a core whose `guide --section platform --json` includes `optionalVideo`.
   The original 0.7.0 core predates this extension. Install the Video ZIP
   separately and locate its physical `SKSE/AutotestVideo` folder. Extracting
   the same folder outside a mod manager works too.
2. Install a trusted Windows x64 build of [FFmpeg](https://ffmpeg.org/download.html#build-windows)
   with `ffprobe`, `gfxcapture` by HWND and `libx264` or `h264_nvenc`.
   Neither application ships here. Use the same x64 Python as the executor.
3. Run the following command from the recorder's folder. Review the paths
   and add the printed `video_capture` object to the host's base configuration.
   Rerun it after changing any of the three files. An agent cannot set tool
   paths, select a different window or issue arbitrary FFmpeg options in a step.

```powershell
python -IB -X utf8 .\AutotestVideo.py configure --ffmpeg C:\Tools\ffmpeg\bin\ffmpeg.exe --ffprobe C:\Tools\ffmpeg\bin\ffprobe.exe --fps 60 --width 1920 --height 1080 --seconds 180 --mib 512 --codec libx264
```

Use even dimensions from 160×90 to 3840×2160, 1–120 fps, a 2–600 s duration
limit and 1–4096 MiB per take. Leave space for finalization. These are safety
limits, not a request to wait for the limit. Stop explicitly before either
one. For hardware encoding choose `h264_nvenc` on a supported NVIDIA device.
The software encoder uses up to four threads. Encoding competes with the game
for resources. Record performance baselines with capture disabled.

## Record in a scenario

Insert these steps around a real action. Give every take a new name.
In live agent mode the same tool names and arguments are available when
the operator enables the plugin. A custom interactive allowlist must enable
both start and stop. Autotest uses the existing session and queue ticket.

```json
[
  {"name":"Start take","tool":"capture.video.start","args":{"name":"route01"},"assert":[{"path":"status","equals":"recording"}]},
  {"name":"Enter market","tool":"capture.video.mark","args":{"label":"Market","checkpointId":"gate"},"observe":true},
  {"name":"Finish take","tool":"capture.video.stop","args":{},"timeout":60,"assert":[{"path":"status","equals":"stopped"},{"path":"quality","equals":"ok"}]}
]
```

Allow several seconds of movement between start and stop. `video/take-route01/`
in the run directory contains `recording.mp4` and `timeline.json`.
The timeline includes the run, window, process creation time, step, optional
checkpoint, file digest, actual encoded frame timestamps in nanoseconds and
markers on the system's monotonic clock. `frameIndex` is zero-based and follows
the most recent input frame observed by the marker. Markers before the first
observation use frame zero with `beforeFirstObservation`. `ptsRangeNs` bounds
the estimated location relative to the first capture. The presentation
timestamps describe the movie. Use engine telemetry to measure game speed
and frame-synchronized PNGs to check individual rendered frames.

The worker decodes a small two-per-second preview after validating the stream.
`quality` can be `ok`, `tooShort`, `static` or `black`. Short freezes between
samples can escape this check. Inspect `blackFrames`, `repeatedPairs` and the
movie itself before distributing a clip. A final unencoded input during stop
is reported separately. A changed PID, a missing or minimized game window,
a worker failure, cancellation or an exceeded limit interrupts recording.
Treat partial files and takes without a successful stop receipt as incomplete.

To build from source run `python -IB development/plugins/video/build.py --output <folder>`
outside the checkout's output tree. The archive contains only the script,
its guide and the project's license.
