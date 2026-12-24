// Offline request and lifecycle checks. The Skyrim camera and task queue are modeled.
#include "SECameraObserver.cpp"

#include <iostream>
#include <stdexcept>

namespace {
using Message = SKSE::MessagingInterface;
using Delegate = SKSE::Impl::TaskDelegate;
using autotest::observation::Provider;
using namespace std::chrono_literals;

constexpr auto snapshot = R"({"kind":"autotest_se_camera","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef"})";
constexpr auto capabilities = R"({"kind":"autotest_se_camera","action":"capabilities"})";
std::promise<Delegate*> nextTask;

void Require(bool value, const char* reason)
{
    if (!value) {
        throw std::runtime_error(reason);
    }
}

struct SyntheticCamera : CameraPolicy {
    static const char* Sample(Json& reply)
    {
        reply["player"] = {{"formId", "0x00000014"}, {"baseFormId", "0x00000007"},
                           {"runtimeHandle", 17}, {"cellFormId", "0x00032AE7"}, {"position", {192, -31, 0}}};
        reply["camera"] = {{"pov", "first"}, {"stateId", 0}, {"origin", {192, -31, 70}},
                           {"forward", {0, 1, 0}}, {"right", {1, 0, 0}}, {"up", {0, 0, 1}}};
        return nullptr;
    }
};

void Queue(void* task)
{
    nextTask.set_value(static_cast<Delegate*>(task));
}

void Drain(std::future<Delegate*>& queued)
{
    Require(queued.wait_for(2s) == std::future_status::ready, "expected deferred callback");
    auto* task = queued.get();
    task->Run();
    task->Dispose();
}

void Event(Provider<SyntheticCamera>& reader, std::uint32_t type)
{
    Message::Message message{"SKSE", type, 0, nullptr};
    reader.OnMessage(&message);
}

void TestCamera()
{
    const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
    Provider<SyntheticCamera> reader(reinterpret_cast<const SKSE::TaskInterface*>(&proxy));
    const auto descriptor = Json::parse(CameraPolicy::descriptor);
    Require(descriptor.at("readOnly") == true, "camera registration is read-only");
    const auto& properties = descriptor.at("inputSchema").at("properties");
    Require(properties.at("kind").at("const") == "autotest_se_camera" &&
            !properties.contains("targetFormId") && !properties.contains("operationNonce"),
            "camera registration is independent of target or operation identity");
    Require(reader.HandleRequest(snapshot)["error"] == "world_unavailable", "sample withheld before active world");

    auto probe = nextTask.get_future();
    Event(reader, Message::kDataLoaded);
    Drain(probe);
    Event(reader, Message::kNewGame);
    const auto cap = reader.HandleRequest(capabilities);
    Require(cap["provider"] == "autotest_se_camera" && cap["protocol"] == "se-gameplay-camera/1" &&
            cap["contract"] == "owned-snapshot-v2" && cap["actions"].size() == 2, "distinct bounded capabilities");

    auto invalid = Json::parse(snapshot);
    invalid["targetFormId"] = "0x00000014";
    Require(reader.HandleRequest(invalid.dump().c_str())["error"] == "invalid_request_key",
            "a pseudo-target cannot be supplied to the camera-only kind");
    invalid.erase("targetFormId");
    invalid.erase("requestNonce");
    Require(reader.HandleRequest(invalid.dump().c_str())["error"] == "invalid_snapshot_request", "nonce required");

    nextTask = std::promise<Delegate*>();
    auto queued = nextTask.get_future();
    auto sample = std::async(std::launch::async, [&reader] { return reader.HandleRequest(snapshot); });
    Drain(queued);
    const auto observed = sample.get();
    Require(observed["available"] == true && observed["camera"]["forward"] == Json::array({0, 1, 0}) &&
            observed["player"]["formId"] == "0x00000014" && !observed.contains("target") &&
            !observed.contains("crosshair") && observed["sample"]["requestNonce"] == "0123456789abcdef0123456789abcdef",
            "target-free result reaches the original read-only response envelope");

    nextTask = std::promise<Delegate*>();
    queued = nextTask.get_future();
    const auto nextRequest = Json{{"kind", CameraPolicy::kind}, {"action", "snapshot"},
                                  {"requestNonce", "11111111111111111111111111111111"}}.dump();
    sample = std::async(std::launch::async, [&reader, &nextRequest] { return reader.HandleRequest(nextRequest.c_str()); });
    Require(queued.wait_for(2s) == std::future_status::ready, "old-world callback queued");
    Event(reader, Message::kPreLoadGame);
    Drain(queued);
    const auto stale = sample.get();
    Require(stale["ok"] == false && stale["available"] == false && !stale.contains("camera"),
            "camera result cannot cross a world transition");
}
}

int main()
{
    try {
        TestCamera();
        std::cout << "SE camera observer request and lifecycle checks passed using synthetic transport.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
