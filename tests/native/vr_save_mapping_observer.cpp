// Offline Win32 checks. This test does not load the DLL into Skyrim or MO2.
#include "VRSaveMappingObserver.cpp"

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
