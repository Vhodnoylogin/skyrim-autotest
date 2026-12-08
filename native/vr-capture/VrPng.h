#pragma once

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <span>

namespace autotest::vr_png
{
    [[nodiscard]] bool WritePng(
        const std::filesystem::path& output,
        std::uint32_t width,
        std::uint32_t height,
        std::span<const std::uint8_t> rgba,
        std::chrono::steady_clock::time_point deadline) noexcept;
}
