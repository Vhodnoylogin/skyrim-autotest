// Read a single run-owned nonce through the Skyrim VR process's MO2 save alias.
#include "DevBenchAPI.h"

#include <Windows.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>

namespace {
using Json = nlohmann::json;
namespace fs = std::filesystem;

// The legacy SKSEVR packet and the SkyrimVR.exe version use different revisions.
constexpr REL::Version supportedSkseRuntime{1, 4, 15, 1};
constexpr auto supportedGameRuntime = SKSE::RUNTIME_VR_1_4_15;
constexpr auto kind = "autotest_vr_save_mapping";
constexpr auto alias = "__MO_Saves";
constexpr std::size_t nonceBytes = 32;
constexpr auto descriptor = R"json({
    "version": "1.0.0",
    "description": "Verify a run-owned nonce through the Skyrim VR MO2 save alias.",
    "readOnly": true,
    "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["kind", "action"],
        "properties": {
            "kind": {"const": "autotest_vr_save_mapping"},
            "action": {"enum": ["capabilities", "mapping_probe"]},
            "marker": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
            "nonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
        }
    }
})json";

bool SupportsSkseRuntime(const SKSE::QueryInterface* skse)
{
    return skse && !skse->IsEditor() && skse->RuntimeVersion() == supportedSkseRuntime;
}

template <typename InspectGame>
bool SupportsLoadRuntime(const SKSE::LoadInterface* load, InspectGame inspectGame)
{
    return SupportsSkseRuntime(load) && inspectGame() == supportedGameRuntime;
}

std::optional<REL::Version> CurrentVRGameVersion()
{
    if (!REL::Module::IsVR()) {
        return std::nullopt;
    }
    return REL::Module::get().version();
}

bool ValidToken(const std::string& value)
{
    return value.size() == nonceBytes && value.find_first_not_of("0123456789abcdef") == std::string::npos;
}

std::uint64_t ProcessBirth()
{
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user)) {
        return 0;
    }
    return (static_cast<std::uint64_t>(created.dwHighDateTime) << 32) | created.dwLowDateTime;
}

Json Failure(const char* reason)
{
    return {{"ok", false}, {"reason", reason}};
}

class MappingObserver {
public:
    MappingObserver(fs::path gameDirectory, DWORD pid, std::uint64_t created) :
        directory_(std::move(gameDirectory) / alias), pid_(pid), created_(created) {}

    Json HandleRequest(std::string_view input) const
    {
        if (input.size() > 512) {
            return Failure("request_too_large");
        }
        const auto args = Json::parse(input, nullptr, false);
        if (!args.is_object() || args.value("kind", Json{}) != kind) {
            return Failure("invalid_request_kind");
        }
        const auto action = args.value("action", Json{});
        if (action == "capabilities") {
            return args.size() == 2 ? Success("capabilities") : Failure("unexpected_capabilities_fields");
        }
        if (action != "mapping_probe" || args.size() != 4 ||
            !args.contains("marker") || !args["marker"].is_string() ||
            !args.contains("nonce") || !args["nonce"].is_string()) {
            return Failure("invalid_mapping_probe_fields");
        }
        const auto& marker = args["marker"].get_ref<const std::string&>();
        const auto& nonce = args["nonce"].get_ref<const std::string&>();
        if (!ValidToken(marker) || !ValidToken(nonce)) {
            return Failure("invalid_mapping_probe_token");
        }
        return ReadProbe(marker, nonce);
    }

    static void Handle(void* context, const char* input, void* sink, DevBenchAPI::WriteFn write)
    {
        std::string response;
        try {
            const auto& observer = *static_cast<const MappingObserver*>(context);
            response = observer.HandleRequest(input ? input : "").dump();
        } catch (...) {
            write(sink, R"({"ok":false,"reason":"provider_internal_error"})");
            return;
        }
        write(sink, response.c_str());
    }

private:
    Json Success(const char* action) const
    {
        return {{"protocol", "autotest-vr-save-mapping/1"}, {"action", action}, {"edition", "vr"},
                {"alias", alias}, {"ok", true}, {"readOnly", true}, {"exactBytes", nonceBytes},
                {"pid", pid_}, {"createdFileTime100ns", created_}};
    }

    Json ReadProbe(const std::string& marker, const std::string& nonce) const
    {
        const auto path = directory_ / ("Autotest_Map_" + marker + ".probe");
        const auto raw = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                     FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        if (raw == INVALID_HANDLE_VALUE) {
            const auto error = GetLastError();
            return Failure(error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ?
                           "mapping_probe_missing" : "mapping_probe_open_failed");
        }
        const std::unique_ptr<void, decltype(&CloseHandle)> file(raw, CloseHandle);
        FILE_ATTRIBUTE_TAG_INFO attributes{};
        if (GetFileType(file.get()) != FILE_TYPE_DISK ||
            !GetFileInformationByHandleEx(file.get(), FileAttributeTagInfo, &attributes, sizeof(attributes)) ||
            (attributes.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
            return Failure("mapping_probe_not_regular_file");
        }

        std::array<char, nonceBytes + 1> observed{};
        DWORD read = 0;
        if (!ReadFile(file.get(), observed.data(), static_cast<DWORD>(observed.size()), &read, nullptr)) {
            return Failure("mapping_probe_read_failed");
        }
        if (read != nonceBytes) {
            return Failure("mapping_probe_wrong_length");
        }
        if (!std::equal(nonce.begin(), nonce.end(), observed.begin())) {
            return Failure("mapping_probe_wrong_nonce");
        }

        auto reply = Success("mapping_probe");
        reply["marker"] = marker;
        reply["nonce"] = nonce;
        const auto utf8 = directory_.u8string();
        reply["nativeDirectory"] = std::string(utf8.begin(), utf8.end());
        return reply;
    }

    const fs::path directory_;
    const DWORD pid_;
    const std::uint64_t created_;
};

std::optional<MappingObserver> observer;

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    static bool attempted = false;
    if (!observer || attempted || !message || message->type != SKSE::MessagingInterface::kDataLoaded) {
        return;
    }
    attempted = true;
    try {
        auto* host = DevBenchAPI::GetDevBenchInterface001();
        if (!host || host->GetBuildNumber() < 10500 ||
            !host->RegisterToolExtension("inspect", kind, descriptor, MappingObserver::Handle, &*observer)) {
            OutputDebugStringA("AutotestVRSaveMapping: DevBench inspect registration unavailable.");
        }
    } catch (...) {
        OutputDebugStringA("AutotestVRSaveMapping: DevBench inspect registration failed.");
    }
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestVRSaveMapping",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = {supportedGameRuntime}
});

SKSEPluginQuery(const SKSE::QueryInterface* skse, SKSE::PluginInfo* pluginInfo)
{
    if (!pluginInfo || !SupportsSkseRuntime(skse)) {
        return false;
    }
    pluginInfo->infoVersion = SKSE::PluginInfo::kVersion;
    pluginInfo->name = SKSEPlugin_Version.GetName().data();
    pluginInfo->version = SKSEPlugin_Version.GetVersion().pack();
    return true;
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    try {
        if (!SupportsLoadRuntime(load, CurrentVRGameVersion)) {
            return false;
        }
        SKSE::Init(load);
        const auto logDirectory = SKSE::log::log_directory();
        const auto created = ProcessBirth();
        const auto* messaging = SKSE::GetMessagingInterface();
        if (!logDirectory || !logDirectory->parent_path().is_absolute() || !created || !messaging) {
            return false;
        }
        observer.emplace(logDirectory->parent_path(), GetCurrentProcessId(), created);
        return messaging->RegisterListener(OnMessage);
    } catch (...) {
        return false;
    }
}
