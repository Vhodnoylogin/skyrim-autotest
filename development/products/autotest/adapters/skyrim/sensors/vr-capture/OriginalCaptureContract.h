#pragma once

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <utility>

#include <nlohmann/json.hpp>

namespace autotest::vr_png
{
using Clock = std::chrono::steady_clock;
using Json = nlohmann::json;

inline constexpr auto Provider = "autotest-vr-png";
inline constexpr auto ImageSource = "skyrim-vr-pre-interface-framebuffer";
inline constexpr auto Descriptor = R"json({
    "version": "1.0.0",
    "description": "Original Skyrim VR game framebuffer before interface drawing.",
    "imageSource": "skyrim-vr-pre-interface-framebuffer",
    "formats": ["png"],
    "requiresProviderEvent": true
})json";

struct Request
{
    std::string id;
    std::string pathText;
    std::filesystem::path output;
    Clock::time_point deadline;
    std::uint32_t frame{};
};

inline std::optional<Request> Parse(const Json& args, Clock::time_point now)
{
    if (!args.is_object() || args.value("kind", Json{}) != Provider ||
        args.value("requireProviderEvent", Json{}) != true ||
        args.value("excludeUi", Json{}) != true || args.value("allowNative", Json{}) != false ||
        (args.contains("action") && args["action"] != "capture") ||
        args.contains("crop") || args.contains("region") || args.contains("resize")) {
        return std::nullopt;
    }
    const auto id = args.value("requestId", Json{});
    const auto path = args.value("outputPath", Json{});
    const auto limit = args.value("timeoutMs", Json(8000));
    if (!id.is_string() || !path.is_string() || !limit.is_number_integer() || limit < 1 || limit > 8000) {
        return std::nullopt;
    }
    auto requestId = id.get<std::string>();
    auto pathText = path.get<std::string>();
    if (requestId.empty() || requestId.size() > 128 || requestId.find('\0') != std::string::npos ||
        pathText.empty() || pathText.size() > 4096 || pathText.find('\0') != std::string::npos) {
        return std::nullopt;
    }
    std::filesystem::path output(std::u8string(pathText.begin(), pathText.end()));
    if (!output.is_absolute() || output.extension() != L".png") {
        return std::nullopt;
    }
    return Request{std::move(requestId), std::move(pathText), std::move(output),
                   now + std::chrono::milliseconds(limit.get<int>())};
}

struct FrameBoundary
{
    bool Enter(std::uint32_t thread, std::uint32_t frame) noexcept
    {
        if (!thread || (thread_ && thread_ != thread) || frame <= previous_) {
            return false;
        }
        thread_ = thread;
        previous_ = frame;
        return true;
    }

private:
    std::uint32_t thread_{};
    std::uint32_t previous_{};
};

inline Json Completion(const Request& request, const char* error, std::uint32_t width, std::uint32_t height)
{
    if (error) {
        return {{"requestId", request.id}, {"path", request.pathText}, {"ok", false}, {"error", error}};
    }
    return {{"requestId", request.id}, {"path", request.pathText}, {"ok", true}, {"uiExcluded", true},
            {"renderFrame", request.frame}, {"width", width}, {"height", height}, {"imageSource", ImageSource}};
}
}
