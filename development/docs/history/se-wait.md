> Historical reference. For current commands see the [native guide](../native-actions.md).

# Native game wait on Skyrim SE 1.7.104.0

## Using the SE mod

The SE core supplies AutotestSEWait.dll under SKSE/SkyrimAutotest/skyrim_autotest.
Leave it there. It is a private part of this executor. It never needs to be
enabled as an independent MO2 mod. Use the usual platform input.perform with
wait_game_hours and a unique actionId. Keep the desired whole number of
hours, explicit toleranceGameHours and step deadline. Use config-check with
the exact scenario to inspect the VFS plan and obtain runInputPins.

On this runtime a scenario with a wait stages SKSE/Plugins/AutotestSEWait.dll
for the owned run and checks it through the same MO2 VFS, mapped image and
restoration paths used for other pinned inputs. A matching explicit staging
row or positive VFS pin is also supported. A different digest, an absence
pin or an unverified module blocks the operation. Scenarios without a wait,
other SE versions and VR do not request the module. Only the tested runtime
is accepted by the DLL itself.

## What happens during one request

Ordinary animation and the hourly update of actors can use the same Skyrim
job list when DevBench starts a native wait during normal gameplay. If the
game thread stops progressing, a later DevBench poll may expire after the
wait has already started. Repeating that request could advance time twice.

Before dispatch the executor verifies the game, cell, menus and both clock
fields. It records the intent. A private page is identified by PID and
process creation time. Each operation needs the next sequence. The plugin
handles the request on the thread that owns the single visible game window.
It rejects paused, busy, free-camera and already frozen states. It sets
Main::freezeTime at the frame boundary so the normal asynchronous animation
pass cannot race the native hourly pass. The DevBench request still goes
through CanSleepWait and StartWaiting. Skyrim advances the calendar and
updates actors. The executor neither writes a date nor changes the camera,
worker count, native wait duration or DevBench timeout.

The scope observes TESWaitStartEvent and TESWaitStopEvent on the window
thread. An interrupted stop blocks success even if the calendar is within
tolerance. After the player leaves the wait the scope clears its flag and
acknowledges completion. A refusal before any start can cancel an unused
scope. A lost caller cannot release a running native wait prematurely.
A missing acknowledgement, invalid thread, timeout or inconsistent receipt
fails the operation. Never replay an uncertain request. The original
deadline includes the handshakes and final verification.

Check gameWaitCapability.seWait for the loaded image and owner thread.
Each gameWaitAttempts entry includes the native receipt, scope evidence,
world identity, before/after calendar and the two elapsed-time checks.
Measure mod-specific effects separately. Background animation during a
guarded wait cannot be used as a proxy for real-time physics.

## Building from a developer checkout

Use an x64 MSVC Developer Command Prompt, an external release dependency
prefix and a fresh output directory. The tested toolchain is MSVC
14.51.36231 with Windows SDK 10.0.26100.0. Use version 9.1.0 of
[CommonLibSSE-NG](https://github.com/alandtse/CommonLibSSE-NG/tree/a898f469851c464d05137bb74b069dd234897643),
the headers for its dependencies and x64 /MD static spdlog 1.17.0,
fmt 12.2.0 and DirectXTK libraries. The prefix has include/ and lib/.
In the portable tree omit development/ from the following command.

    python -I -B development/tools/native/build_se_wait.py --commonlib D:/SDK/CommonLibSSE-NG --prefix D:/SDK/prefix --output D:/TestBench/se-wait

The recipe builds and runs the standalone state machine tests first.
It compiles the required CommonLib sources locally. It does not fetch
dependencies or install into an existing game or mod. Compare the output
digest with SHA256 in skyrim_autotest/se_wait.py. A new compiler or changed
inputs may produce a different build. Qualify that build before updating the
release pin. For checkout runs use a matching staged_plugins row, or place
the pinned DLL alongside se_wait.py under development/common/src/main/skyrim_autotest.
For a local MO2 package pass the output directory to build_nexus.py with
--se-wait-dir. Keep the runtime and build outputs outside version control.

## Native component notices

The native component statically links CommonLibSSE-NG 9.1.0. Its GPL
3.0-or-later and Modding Exception texts accompany this component under
licenses/CommonLibSSE-NG. The native source is in development/autotest/src/main/native/wait,
the shared window check in development/common/src/main/native/observation/SEGameWindow.h,
and the build recipe in development/tools/native/build_se_wait.py.
Keep the corresponding source and dependency versions with a release.

The following MIT notices accompany the root MIT license text.

* spdlog, copyright (c) 2015-present, Gabi Melman & spdlog contributors
* fmt, copyright (c) 2012-present, Victor Zverovich and {fmt} contributors
* DirectX Tool Kit, copyright (c) Microsoft Corporation
