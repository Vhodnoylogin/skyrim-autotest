#pragma once
// Query the Data view of this game process. No searches of other MO2 instances.
#include <array>
#include <filesystem>
#include <fstream>

namespace autotest::plugin {
inline bool InstalledCore(const std::filesystem::path& skse, bool vr) noexcept
{
    try {
        namespace fs = std::filesystem;
        const auto root = skse / "SkyrimAutotest";
        std::ifstream in(root / "component-selection.json", std::ios::binary);
        std::array<char,4097> bytes;
        in.read(bytes.data(), bytes.size());
        if (!in.eof() || in.bad() || !in.gcount()) return false;
        using Json = observation::Json;
        const auto entry = Json::parse(bytes.data(), bytes.data() + in.gcount(), nullptr, false);
        const auto edition = vr ? "vr" : "se";
        if (!entry.is_object() || entry.size()!=3 ||
            entry.at("contract")!="skyrim-autotest-component-selection/1" ||
            entry.at("roles")!=Json::array({edition})) return false;
        const auto& hash = entry.at("componentManifestSha256").get_ref<const std::string&>();
        if (hash.size()!=64 || hash.find_first_not_of("0123456789abcdef")!=std::string::npos) return false;
        // A developer may stage one DLL with an external manifest. An installed
        // archive for the other edition is never a substitute for this one.
        const auto opposite = std::string(config::id) + (vr ? ".se.json" : ".vr.json");
        const auto package = root / "skyrim_autotest";
        // Both API modules arrived together in 0.6.1. Only the older layout
        // used a command wrapper. Do not accept a partial upgrade as legacy.
        const auto api = package / "agent_api.py";
        const auto queue = package / "queue_client.py";
        const bool entryPoint = fs::exists(api) || fs::exists(queue)
            ? fs::is_regular_file(api) && fs::is_regular_file(queue)
            : fs::is_regular_file(root / "Autotest.cmd");
        return !fs::exists(skse / "AutotestPlugins" / opposite)
            && entryPoint
            && fs::is_regular_file(root / "run.py")
            && fs::is_regular_file(package / "component_selection.py")
            && fs::is_regular_file(package / "command_bus_mcp.py")
            && fs::is_regular_file(package / "runner.py")
            && fs::is_regular_file(package / (vr ? "vr_controller.py" : "se_gameplay.py"));
    } catch (...) {
        return false;
    }
}

inline bool EnabledForGame(bool vr)
{
    std::wstring exe(32768, L'\0');
    const auto size = GetModuleFileNameW(nullptr, exe.data(), static_cast<DWORD>(exe.size()));
    if (!size || size >= exe.size()) return false;
    exe.resize(size);
    return InstalledCore(std::filesystem::path(exe).parent_path() / "Data" / "SKSE", vr);
}
}
