// Offline Win32 checks. This test does not load the DLL into Skyrim or MO2.
#include "VRSaveMappingObserver.cpp"

#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
constexpr auto marker = "0123456789abcdef0123456789abcdef";
constexpr auto nonce = "11112222333344445555666677778888";

void Require(bool result, const char* error)
{
    if (!result) {
        throw std::runtime_error(error);
    }
}

void CheckLoaderAdmission()
{
    struct Request {
        std::uint32_t version;
        std::uint32_t editor;
        bool accepted;
    };
    constexpr std::array cases{
        Request{0x010400F1, 0, true},
        Request{0x010400F0, 0, false},
        Request{0x010400F2, 0, false},
        Request{0x01070680, 0, false},
        Request{0x010400F1, 1, false},
    };
    for (const auto& request : cases) {
        SKSE::Impl::SKSEInterface wire{};
        wire.runtimeVersion = request.version;
        wire.isEditor = request.editor;
        const auto* load = reinterpret_cast<const SKSE::LoadInterface*>(&wire);
        SKSE::PluginInfo info{777, "untouched", 42};
        std::array<unsigned char, sizeof(info)> before{};
        std::memcpy(before.data(), &info, sizeof(info));

        Require(SKSEPlugin_Query(load, &info) == request.accepted, "exact legacy query admission");
        if (request.accepted) {
            Require(info.infoVersion == SKSE::PluginInfo::kVersion &&
                    info.name && std::string_view(info.name) == "AutotestVRSaveMapping" &&
                    info.version == 0x01000000, "original query ABI metadata");
        } else {
            Require(std::memcmp(before.data(), &info, sizeof(info)) == 0, "refused query leaves full output untouched");
            Require(!SKSEPlugin_Load(load), "load rejects incompatible legacy packet before initialization");
        }
        Require(!SKSEPlugin_Query(load, nullptr), "query rejects a null output");

        unsigned inspections = 0;
        Require(SupportsLoadRuntime(load, [&]() -> std::optional<REL::Version> {
            ++inspections;
            return REL::Version{1, 4, 15, 0};
        }) == request.accepted, "independent loader and VR executable admission");
        Require(inspections == static_cast<unsigned>(request.accepted), "invalid loader skips executable inspection");
    }

    SKSE::Impl::SKSEInterface wire{};
    wire.runtimeVersion = 0x010400F1;
    const auto* load = reinterpret_cast<const SKSE::LoadInterface*>(&wire);
    const auto unavailable = []() -> std::optional<REL::Version> { return std::nullopt; };
    const auto wrongRevision = []() -> std::optional<REL::Version> { return REL::Version{1, 4, 15, 1}; };
    const auto wrongEdition = []() -> std::optional<REL::Version> { return REL::Version{1, 7, 104, 0}; };
    Require(!SupportsLoadRuntime(load, unavailable), "unrecognized or non-VR executable");
    Require(!SupportsLoadRuntime(load, wrongRevision), "refuse loader revision as the executable version");
    Require(!SupportsLoadRuntime(load, wrongEdition), "refuse foreign executable version");
    SKSE::PluginInfo info{777, "untouched", 42};
    Require(!SKSEPlugin_Query(nullptr, &info) && info.infoVersion == 777, "query refuses null interface without output");
    Require(!SKSEPlugin_Load(nullptr), "load refuses null interface");
}

struct Fixture {
    fs::path root = fs::temp_directory_path() /
        (L"Autotest_Mapping_Проверка_" + std::to_wstring(GetCurrentProcessId()) + L"_" + std::to_wstring(GetTickCount64()));
    fs::path directory = root / alias;
    fs::path probe = directory / (std::string("Autotest_Map_") + marker + ".probe");

    Fixture()
    {
        Require(fs::create_directory(root) && fs::create_directory(directory), "create owned fixture directory");
    }

    ~Fixture()
    {
        std::error_code ec;
        fs::remove(probe, ec);
        fs::remove(directory, ec);
        fs::remove(root, ec);
    }

    void Write(std::string_view bytes) const
    {
        std::ofstream file(probe, std::ios::binary | std::ios::trunc);
        file.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
        file.close();
        Require(file.good(), "write owned fixture file");
    }
};

struct Output {
    Json response;
    unsigned writes = 0;
};

void Capture(void* raw, const char* response)
{
    auto& output = *static_cast<Output*>(raw);
    output.response = Json::parse(response);
    ++output.writes;
}
}

int main()
{
    try {
        CheckLoaderAdmission();
        std::cout << "Passed legacy loader packet and independent VR executable admission checks.\n";
        const Fixture fixture;
        const auto birth = ProcessBirth();
        const DWORD pid = GetCurrentProcessId();
        Require(birth > 0 && pid > 0, "real native process identity");
        MappingObserver reader(fixture.root, pid, birth);
        const Json capabilities = {{"kind", kind}, {"action", "capabilities"}};
        const Json probe = {{"kind", kind}, {"action", "mapping_probe"}, {"marker", marker}, {"nonce", nonce}};
        const auto declared = Json::parse(descriptor);
        Require(declared["version"] == "1.0.0" && declared["readOnly"] == true &&
                declared["inputSchema"]["additionalProperties"] == false &&
                declared["inputSchema"]["properties"]["marker"]["pattern"] == "^[0-9a-f]{32}$",
                "published closed read-only descriptor");
        const auto status = reader.HandleRequest(capabilities.dump());
        Require(status == Json{{"protocol", "autotest-vr-save-mapping/1"}, {"action", "capabilities"},
                {"edition", "vr"}, {"alias", "__MO_Saves"}, {"ok", true}, {"readOnly", true},
                {"exactBytes", 32}, {"pid", pid}, {"createdFileTime100ns", birth}}, "exact capabilities identity");
        Require(reader.HandleRequest(probe.dump())["reason"] == "mapping_probe_missing", "missing file");
        Require(reader.HandleRequest("{")["ok"] == false, "malformed request");
        auto extra = capabilities;
        extra["path"] = "C:/unrelated.probe";
        Require(reader.HandleRequest(extra.dump())["reason"] == "unexpected_capabilities_fields", "closed capabilities");
        extra = probe;
        extra["path"] = "C:/unrelated.probe";
        Require(reader.HandleRequest(extra.dump())["reason"] == "invalid_mapping_probe_fields", "reject inbound path");
        extra = probe;
        extra["marker"] = "0123456789abcdef0123456789abcd/..";
        Require(reader.HandleRequest(extra.dump())["reason"] == "invalid_mapping_probe_token", "reject path traversal");
        extra = probe;
        extra["nonce"] = "A1112222333344445555666677778888";
        Require(reader.HandleRequest(extra.dump())["reason"] == "invalid_mapping_probe_token", "reject uppercase nonce");
        fixture.Write("");
        Require(reader.HandleRequest(probe.dump())["reason"] == "mapping_probe_wrong_length", "empty file");
        fixture.Write(std::string(nonce).substr(0, 31));
        Require(reader.HandleRequest(probe.dump())["reason"] == "mapping_probe_wrong_length", "short file");
        fixture.Write(std::string(nonce) + "\n");
        Require(reader.HandleRequest(probe.dump())["reason"] == "mapping_probe_wrong_length", "overlong file");
        fixture.Write("01112222333344445555666677778888");
        Require(reader.HandleRequest(probe.dump())["reason"] == "mapping_probe_wrong_nonce", "wrong bytes");
        fixture.Write(nonce);
        Output output;
        MappingObserver::Handle(&reader, probe.dump().c_str(), &output, Capture);
        const auto directory = fixture.directory.u8string();
        auto expected = status;
        expected["action"] = "mapping_probe";
        expected["marker"] = marker;
        expected["nonce"] = nonce;
        expected["nativeDirectory"] = std::string(directory.begin(), directory.end());
        Require(output.writes == 1 && output.response == expected, "exact successful receipt with UTF-8 path");
        Require(fs::file_size(fixture.probe) == 32, "read leaves fixture untouched");
        std::cout << "Passed closed request, process identity, exact byte read, UTF-8 path and read-only receipt checks.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
