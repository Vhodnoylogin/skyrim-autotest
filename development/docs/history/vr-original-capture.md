> Historical reference. For current commands see the [native guide](../native-actions.md).

# Original PNG capture in Skyrim VR

Autotest's optional SKSE add-on `AutotestVROriginalCapture.dll` registers
`autotest-vr-png` with DevBench. The add-on targets Skyrim VR 1.4.15 and
SKSEVR 2.0.12. Use it with a DevBench 1.44.0+ host whose `capture` tool
advertises `requireProviderEvent` and whose `capture` extension registry
returns the add-on descriptor. Basic game and controller scenarios continue
to use the ordinary VR executor and its configured input provider.

The add-on copies the game's whole RGBA/BGRA 8-bit framebuffer at the first
eligible render callback before interface drawing. A later graphics
callback reads the original copy, and a background worker publishes a closed
PNG to the path assigned by DevBench. The capture records
`skyrim-vr-pre-interface-framebuffer` and its graphics frame number.
This source is the game framebuffer, separate from the headset eye images.
The provider accepts one request at a time. Invalid formats, missed deadlines,
and existing output paths return an unavailable capture. It leaves installation
and compatibility with Open Shaders or Community Shaders to a separately
selected capture provider. If either DLL is loaded, this add-on declines its
own render hook.

## Configure a supervised session

Stage the renderer DLL and matching DevBench DLL in the copied VR profile.
Set `interactive_session.ownerScene.capture` as in the
[supervised-session guide](interactive-agent.md#owner-control-and-original-png),
using provider `autotest-vr-png` and module basename `AutotestVROriginalCapture.dll`.
Pin the SHA-256 of each DLL and the canonical SHA-256 of the registered
renderer descriptor. The descriptor comes from `capture {"kind":"extensions"}`
and corresponds to `Descriptor` in
[`OriginalCaptureContract.h`](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/autotest-vr/src/main/native/vr-capture/OriginalCaptureContract.h).
Use `skyrim_autotest.restart_budget.digest` on the descriptor object to obtain
the canonical hash. The source condition and exact output path are checked
along with the capture response and event. The screenshot action uses the
existing owner camera after control handoff.

## Build the add-on on Windows

Use MSVC x64 with the dynamic C runtime (`/MD`), Windows SDK and Xmake 3.1.1+.
Prepare a clean build directory with these inputs:

| Destination | Input |
| --- | --- |
| `xmake.lua` | `tools/native/vr_original_capture.xmake.lua` |
| `xmake-requires.lock` | `tools/native/vr_original_capture.lock` |
| `src/` | Headers and sources in `native/vr-capture/` |
| `sdk/` | `native/observation/DevBenchHost.h` from Autotest plus `DevBenchAPI.h`, `DevBenchAPI.cpp` plus `COPYING` and `COPYING.LESSER` from the pinned DevBench SDK |

Point the `AUTOTEST_CAPTURE_*` variables listed in the build recipe to the
local headers and matching static libraries. The build uses DevBench SDK
`6d8be08e49bfa2c515b90d069594499952a6fa68`, CommonLib
`abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7` with SE, AE and VR layout support,
and Detours 4.0.1 at `9764cebcb1a75940e68fa83d6730ffaf0f669401`. Use the
matching OpenVR, DirectXMath, DirectXTK, spdlog, SimpleIni, Xbyak, rapidcsv and
nlohmann JSON headers against that CommonLib build. The libraries stay outside
the Autotest package. See [the SDK recipe](owned-snapshot-example.md#acquire-the-sdk-and-build)
for acquiring these inputs.

```text
xmake f -p windows -a x64 -m releasedbg --toolchain=msvc
xmake build AutotestVROriginalCapture
```

The offline native checks exercise the request and render-frame rules, D3D11
copy/readback using WARP and exact WIC PNG pixels. The remaining game check
must exercise the actual renderer with visible interface before capture and
inspect the resulting pixels at their original dimensions after player
handoff. Check each published runtime and rendering setup separately.
