#pragma once

#include "SELookGeometry.h"

#include <RE/Skyrim.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace autotest::observation::se_camera {
using autotest::look::Basis;
using autotest::look::Vector;

inline constexpr std::size_t cameraTreeLimit = 128;

inline Vector Point(const RE::NiPoint3& point)
{
    return {point.x, point.y, point.z};
}

inline bool BlockingMenu(RE::UI& ui)
{
    return ui.IsModalMenuOpen() || ui.IsItemMenuOpen() || ui.IsApplicationMenuOpen() ||
           ui.IsMenuOpen(RE::MainMenu::MENU_NAME) || ui.IsMenuOpen(RE::LoadingMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::RaceSexMenu::MENU_NAME) || ui.IsMenuOpen(RE::MessageBoxMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::FaderMenu::MENU_NAME) || ui.IsMenuOpen(RE::DialogueMenu::MENU_NAME);
}

inline RE::NiCamera* PrimaryCamera(RE::NiAVObject& root)
{
    std::array<RE::NiAVObject*, cameraTreeLimit> discovered{&root};
    std::size_t size = 1;
    RE::NiCamera* result = nullptr;
    for (std::size_t index = 0; index < size; ++index) {
        auto* current = discovered[index];
        if (auto* camera = netimmerse_cast<RE::NiCamera*>(current)) {
            if (result) {
                return nullptr;
            }
            result = camera;
        }
        if (auto* node = current->AsNode()) {
            const auto& children = node->GetChildren();
            if (children.size() > cameraTreeLimit) {
                return nullptr;
            }
            for (const auto& child : children) {
                const auto end = discovered.begin() + size;
                if (!child || std::find(discovered.begin(), end, child.get()) != end) {
                    continue;
                }
                if (size == cameraTreeLimit) {
                    return nullptr;
                }
                discovered[size++] = child.get();
            }
        }
    }
    return result;
}

inline std::optional<Basis> CameraBasis(RE::NiCamera& camera, const Vector& origin)
{
    const auto projection = camera.GetRuntimeData();
    const auto view = camera.GetRuntimeData2();
    const auto [left, right, top, bottom] = std::bit_cast<std::array<float, 4>>(view.port);
    const auto& lens = view.viewFrustum;
    for (float value : {left, right, top, bottom, lens.fNear, lens.fFar}) {
        if (!std::isfinite(value)) {
            return std::nullopt;
        }
    }
    const auto width = right - left;
    const auto height = top - bottom;
    if (left < 0.f || right > 1.f || bottom < 0.f || top > 1.f ||
        width <= 1e-4f || height <= 1e-4f || lens.bOrtho ||
        lens.fNear <= 0 || lens.fFar <= lens.fNear || !std::isfinite(camera.world.scale) || camera.world.scale <= 0) {
        return std::nullopt;
    }
    for (const auto& row : projection.worldToCam) {
        for (float value : row) {
            if (!std::isfinite(value)) {
                return std::nullopt;
            }
        }
    }
    const auto minDistance = (std::max)(1.f, lens.fNear * 1.5f);
    const auto maxDistance = (std::min)(10000.f, lens.fFar * .8f);
    if (minDistance > maxDistance) {
        return std::nullopt;
    }
    // WindowPointToRay consumes x/width and 1-y/height. A normalized sampling
    // grid gives viewport-centre coordinates without depending on desktop size.
    constexpr auto grid = 65536.f;
    const auto x = static_cast<std::int32_t>(std::lround((left + right) * .5f * grid));
    const auto y = static_cast<std::int32_t>(std::lround((1.f - (bottom + top) * .5f) * grid));
    RE::NiPoint3 rayOrigin, rayDirection;
    if (!camera.WindowPointToRay(x, y, rayOrigin, rayDirection, grid, grid)) {
        return std::nullopt;
    }
    const auto delta = autotest::look::Offset(Point(rayOrigin), origin, -1.f);
    if (!autotest::look::Finite(delta) || autotest::look::Dot(delta, delta) > .001f) {
        return std::nullopt;
    }
    std::array<Vector, 3> axes;
    for (std::size_t col = 0; col < axes.size(); ++col) {
        for (std::size_t row = 0; row < axes[col].size(); ++row) {
            axes[col][row] = camera.world.rotate.entry[row][col];
        }
    }
    return autotest::look::IdentifyBasis(origin, Point(rayDirection), axes, std::clamp(64.f, minDistance, maxDistance),
        [&](const Vector& value) -> std::optional<autotest::look::Projected> {
            float x = 0, y = 0, depth = 0;
            if (!RE::NiCamera::WorldPtToScreenPt3(projection.worldToCam, view.port,
                    RE::NiPoint3{value[0], value[1], value[2]}, x, y, depth, 1e-5f)) {
                return std::nullopt;
            }
            return autotest::look::Projected{(x - left) / width, (y - bottom) / height, depth};
        });
}

}  // namespace autotest::observation::se_camera
