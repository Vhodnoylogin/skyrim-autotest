# Autotest Stress 0.1.0

Extract outside MO2. Generate a fresh scenario with Python 3.11 or newer.

    python stress.py --edition se --kind cheese --batch 4 --rounds 3

Use vr for a virtual headset and actors for chicken NPCs. Run one scenario per disposable session with Autotest 0.9.0 in script mode. VR starts in Realm of Lorkhan and travels to QASmoke. Use an isolated profile without other spawners or render hooks. Never use a personal save.

Each round adds the requested number of actors or wheels to the previous population. The default measures 0, 4, 8 and 12 additions in separate five-second windows. Start small. A maximum of 128 additions and 10 rounds bounds the workload. Results describe this room and hardware only. This is not a crash threshold.

After a clean exit, run python analyze.py RUN_DIRECTORY. The report rejects missing references, partial samples and interrupted measurement windows. The engine rate uses the change in DevBench frame numbers divided by the time between the midpoints of the two state requests. This approximates engine cadence. Present FPS is omitted when hooks have been replaced. Keep the raw run directory for troubleshooting.
