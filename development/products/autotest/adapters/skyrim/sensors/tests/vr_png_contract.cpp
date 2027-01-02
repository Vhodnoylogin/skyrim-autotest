#include "OriginalCaptureContract.h"

#include <cstdlib>
#include <iostream>
#include <limits>

namespace
{
void Require(bool condition, const char* message)
{
    if (!condition) {
        std::cerr << message << '\n';
        std::exit(EXIT_FAILURE);
    }
}
}

int main()
{
    using namespace autotest::vr_png;
    const auto now = Clock::time_point{};
    const Json args = {{"kind", Provider}, {"requestId", "p1#17#6"}, {"outputPath", "C:/run/shot.png"},
                       {"requireProviderEvent", true}, {"excludeUi", true}, {"allowNative", false},
                       {"timeoutMs", 700}};
    auto request = Parse(args, now);
    Require(request && request->id == "p1#17#6" && request->pathText == "C:/run/shot.png" &&
            request->output.is_absolute() && request->deadline - now == std::chrono::milliseconds(700),
            "strict owner request rejected or written outside its deadline");
    for (const auto& invalid : {
             Json{{"kind", "another-provider"}}, Json{{"requireProviderEvent", false}},
             Json{{"excludeUi", 1}}, Json{{"allowNative", true}}, Json{{"action", "record"}},
             Json{{"outputPath", "elsewhere/shot.png"}}, Json{{"outputPath", "C:/run/shot.dds"}},
             Json{{"timeoutMs", 0}}, Json{{"timeoutMs", 8001}}, Json{{"timeoutMs", 2.5}},
             Json{{"timeoutMs", std::numeric_limits<std::uint64_t>::max()}},
             Json{{"requestId", ""}}, Json{{"region", Json::object()}}, Json{{"resize", Json::object()}}}) {
        auto candidate = args;
        candidate.update(invalid);
        Require(!Parse(candidate, now), "invalid request accepted");
    }
    FrameBoundary frames;
    Require(!frames.Enter(1, 0) && !frames.Enter(0, 10), "invalid frame or thread opened boundary");
    Require(frames.Enter(1, 1) && !frames.Enter(1, 1) && !frames.Enter(2, 500) &&
            frames.Enter(1, 4) && !frames.Enter(1, 3) && frames.Enter(1, 5),
            "frame or render-thread ordering lost");
    request->frame = 4;
    auto ready = Completion(*request, nullptr, 1920, 1080);
    Require(ready["requestId"] == request->id && ready["path"] == request->pathText &&
            ready["ok"] == true && ready["imageSource"] == ImageSource &&
            ready["uiExcluded"] == true && ready["renderFrame"] == 4 &&
            ready["width"] == 1920 && ready["height"] == 1080, "incomplete ready event");
    auto failed = Completion(*request, "timeout", 1920, 1080);
    Require(failed["requestId"] == request->id && failed["ok"] == false &&
            failed["error"] == "timeout" && !failed.contains("uiExcluded") && !failed.contains("imageSource"),
            "failed capture was labelled as an original");
    std::cout << "VR PNG request, render boundary and event checks passed\n";
}
