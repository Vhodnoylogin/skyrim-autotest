// Run in an empty test directory. With one argument, probe an existing
// read-only SKSE directory instead. Never loads a game or a plugin.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <Windows.h>
#include <nlohmann/json.hpp>
#include <iostream>

namespace autotest::observation { using Json = nlohmann::json; }
namespace autotest::plugin::config { constexpr char id[] = "autotest.geometry"; }
#include "InstalledCore.h"

namespace fs = std::filesystem;
using autotest::plugin::InstalledCore;
using autotest::observation::Json;

#define CHECK(c) do { if (!(c)) { std::cerr << "line " << __LINE__ << ": " #c "\n"; return 1; } } while(false)

int wmain(int argc, wchar_t** argv)
{
    if (argc == 2) {
        const fs::path skse(argv[1]);
        std::cout << "se=" << InstalledCore(skse, false) << " vr=" << InstalledCore(skse, true) << '\n';
        return 0;
    }
    CHECK(argc == 1 && fs::is_empty(fs::current_path()));
    for (const bool vr : {false, true}) {
        const auto edition = vr ? "vr" : "se";
        const auto skse = fs::path(edition) / "SKSE";
        const auto root = skse / "SkyrimAutotest";
        const auto package = root / "skyrim_autotest";
        fs::create_directories(package);
        fs::create_directories(skse / "AutotestPlugins");
        auto write = [](const fs::path& file, const std::string& data = "test") {
            std::ofstream stream(file, std::ios::binary);
            stream.exceptions(std::ios::badbit | std::ios::failbit);
            stream << data;
        };
        const auto marker = root / "component-selection.json";
        Json selection = {{"contract", "skyrim-autotest-component-selection/1"},
                          {"roles", Json::array({edition})}, {"componentManifestSha256", std::string(64, 'a')}};
        write(marker, selection.dump());
        for (const auto name : {"component_selection.py", "command_bus_mcp.py", "runner.py",
                                vr ? "vr_controller.py" : "se_gameplay.py"})
            write(package / name);
        write(root / "run.py");
        CHECK(!InstalledCore(skse, vr));
        write(root / "Autotest.cmd");
        CHECK(InstalledCore(skse, vr));
        write(package / "agent_api.py");
        CHECK(!InstalledCore(skse, vr));
        fs::remove(root / "Autotest.cmd");
        write(package / "queue_client.py");
        CHECK(InstalledCore(skse, vr));
        CHECK(!InstalledCore(skse, !vr));
        const auto opposite = skse / "AutotestPlugins" / (vr ? "autotest.geometry.se.json" : "autotest.geometry.vr.json");
        write(opposite);
        CHECK(!InstalledCore(skse, vr));
        fs::remove(opposite);
        for (const auto& part : {package / "agent_api.py", package / "queue_client.py",
                                root / "run.py", package / "command_bus_mcp.py", package / "runner.py",
                                package / "component_selection.py", package / (vr ? "vr_controller.py" : "se_gameplay.py")}) {
            fs::remove(part);
            CHECK(!InstalledCore(skse, vr));
            write(part);
        }
        CHECK(InstalledCore(skse, vr));
        selection["componentManifestSha256"] = std::string(64, 'G');
        write(marker, selection.dump());
        CHECK(!InstalledCore(skse, vr));
        write(marker, "{");
        CHECK(!InstalledCore(skse, vr));
    }
    std::cout << "SE and VR core discovery tests passed\n";
    return 0;
}
