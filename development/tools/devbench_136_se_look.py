"""Exact DevBench 1.36 seams for one owned SE relative mouse input pulse."""

HEADER = 'SEGameplayLook.h'

KEYBOARD_EDITS = (
    (b'#include "MouseInput.h"\n',
     b'#include "MouseInput.h"\n#include "SEGameplayLook.h"\n'),
    (b'RunAtInputPoll(std::function<json()> a_fn)\n',
     b'RunAtInputPoll(std::function<json()> a_fn,\n'
     b'\t\t\tstd::optional<steady_clock::time_point> a_deadline = std::nullopt)\n'),
    (b'const auto deadline = steady_clock::now() + seconds(5);\n',
     b'const auto deadline = a_deadline.value_or(steady_clock::now() + seconds(5));\n'),
    (b'if (abandoned)\n\t\t\t\tthrow MainThread::TaskTimeout(false, "keyboard input polling did not start within 5000ms. Queued input abandoned");',
     b'if (abandoned)\n\t\t\t\tthrow MainThread::TaskTimeout(false, a_deadline ?\n'
     b'\t\t\t\t\t"relative look input poll deadline expired. Queued input abandoned" :\n'
     b'\t\t\t\t\t"keyboard input polling did not start within 5000ms. Queued input abandoned");'),
    (b'\t\ta_registry.Register(std::move(input), &HandleInput);\n',
     b'\t\ta_registry.Register(std::move(input), &HandleInput);\n'
     b'\t\tSEGameplayLook::Register(a_registry, g_inputReady, &RunAtInputPoll, &DeviceUserEvent);\n'),
)

MAIN_EDITS = (
    (b'#include "KeyboardInput.h"\n',
     b'#include "KeyboardInput.h"\n#include "SEGameplayLook.h"\n'),
    (b'\t\t\tdvb::FreeCamera::EndLoad();\n',
     b'\t\t\tdvb::FreeCamera::EndLoad();\n'
     b'\t\tdvb::SEGameplayLook::Lifecycle(a_msg->type);\n'),
)
