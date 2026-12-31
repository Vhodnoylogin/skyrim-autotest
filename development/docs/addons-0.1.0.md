# Standalone add-ons for Skyrim Autotest 0.9.0

## Video 0.1.0

Record a managed SE/AE game window or the VR desktop mirror and mark scenario checkpoints in the recording timeline. The recorder captures no desktop, sound or microphone input. Extract separately. Supply FFmpeg with gfxcapture and ffprobe. Follow the bundled README to generate the local configuration.

## Riften 0.1.0

Run a repeatable 30-second free-camera pass from the north gate to Mistveil Keep. The player stays at the gate. The report checks frame continuity and returns median, p95 and p99 engine intervals. Compare runs on the same edition and configuration. Extract outside MO2 and the game, select the edition with configure.py, then follow the README. VR requires Realm of Lorkhan and support for its plugin format.

## Qualification on December 31, 2026

Managed sessions used the released 0.9.0 cores, Physics 0.7.1, DevBench 1.44.0 and Launch Queue 0.6.0. The hardware targets were SE 1.7.104 and VR 1.4.15 with the virtual driver. All four games exited with code 0, restored the profile, preserved original saves and released the ticket.

| Add-on | SE | VR |
|---|---|---|
| Video | 20261231-122214-2c49da, 93 frames | 20261231-122734-143a62, 122 frames |
| Riften | 20261231-123926-1c441d, 1793 intervals | 20261231-123305-ad2160, 1020 intervals |

Both H.264 samples decoded completely with one checkpoint each. No missing IDs in either benchmark clock. The separate diagnostic VR probe missed 159 frames and was excluded from the timing sample.

| ZIP | SHA-256 |
|---|---|
| Skyrim-Autotest-Video-0.1.0.zip | 5810b2899449a0a9411d0877058f8635d1f5f7fa20156d6ea00daf765a8c058f |
| Skyrim-Autotest-Riften-0.1.0.zip | 0f352f0d77c2826377457f5c098f453b9ada731cef33a4dac1a1b096a8fb462c |
