// Offline checks. The SDK task queue is stubbed and no Skyrim address is called.
#include "SELookObserver.cpp"

#include <iostream>
#include <stdexcept>

namespace {
using autotest::look::IdentifyBasis;
using autotest::look::Projected;
using Message = SKSE::MessagingInterface;
using Delegate = SKSE::Impl::TaskDelegate;
using namespace std::chrono_literals;

constexpr Vector origin{192.f, -31.f, 70.f};
constexpr Vector right{1.f, 0.f, 0.f};
constexpr Vector forward{0.f, 1.f, 0.f};
constexpr Vector up{0.f, 0.f, 1.f};
constexpr std::array<Vector, 3> permuted{up, {0.f, -1.f, 0.f}, right};
constexpr auto snapshot = R"({"kind":"autotest_se_look","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","targetFormId":"0xff00100A"})";
constexpr auto capabilities = R"({"kind":"autotest_se_look","action":"capabilities"})";
std::promise<Delegate*> nextTask;

void Require(bool value, const char* reason)
{
    if (!value) {
        throw std::runtime_error(reason);
    }
}

std::optional<Projected> FakeProject(const Vector& v)
{
    const auto depth = v[1] - origin[1];
    if (depth <= 0) {
        return std::nullopt;
    }
    return Projected{.5f + (v[0] - origin[0]) / depth, .5f + (v[2] - origin[2]) / depth, depth};
}

void TestBasis()
{
    const auto basis = IdentifyBasis(origin, forward, permuted, 64.f, FakeProject);
    Require(basis.has_value(), "basis selected by projection despite permuted signs");
    Require(basis->forward == forward && basis->right == right && basis->up == up, "screen axes measured");
    Require(!IdentifyBasis(origin, forward, permuted, 64.f, [](const Vector&) {
        return std::optional<Projected>{{.5f, .5f, 1.f}};
    }), "ambiguous projected directions rejected");
    Require(!IdentifyBasis(origin, forward, std::array<Vector, 3>{right, right, up}, 64.f, FakeProject),
            "nonorthogonal native rotation rejected");
    Require(!IdentifyBasis(origin, forward, std::array<Vector, 3>{up, forward, right}, 64.f, FakeProject),
            "reflected native rotation rejected");
    Require(!IdentifyBasis(origin, forward, permuted, 64.f, [](const Vector& v) {
        auto projected = FakeProject(v);
        if (projected) {
            projected->vertical = 1.f - projected->vertical;
        }
        return projected;
    }), "inconsistent projected handedness rejected");
    const auto mirrored = IdentifyBasis(origin, forward, permuted, 64.f, [](const Vector& v)
        -> std::optional<Projected> {
        const auto depth = std::abs(v[1] - origin[1]);
        if (depth == 0) {
            return std::nullopt;
        }
        return Projected{.5f + (v[0] - origin[0]) / depth, .5f + (v[2] - origin[2]) / depth, depth};
    });
    Require(mirrored && mirrored->forward == forward, "native ray rejects mirrored rear projection");
}

struct SyntheticLook : LookPolicy {
    static const char* Sample(Json& reply, std::uint32_t target)
    {
        reply["observedTarget"] = Form(target);
        return nullptr;
    }
};

void Queue(void* task)
{
    nextTask.set_value(static_cast<Delegate*>(task));
}

void Event(auto& reader, std::uint32_t type)
{
    Message::Message message{"SKSE", type, 0, nullptr};
    reader.OnMessage(&message);
}

void TestTarget()
{
    using Reader = autotest::observation::Provider<SyntheticLook>;
    const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
    Reader reader(reinterpret_cast<const SKSE::TaskInterface*>(&proxy));
    auto probe = nextTask.get_future();
    Event(reader, Message::kDataLoaded);
    Require(probe.wait_for(2s) == std::future_status::ready, "dispatcher probe queued");
    auto* affinityTask = probe.get();
    affinityTask->Run();
    affinityTask->Dispose();
    Event(reader, Message::kNewGame);
    Require(reader.HandleRequest(capabilities)["protocol"] == "se-gameplay-aim/1", "argument-free capabilities");
    Require(reader.HandleRequest(R"({"kind":"autotest_se_look","action":"capabilities","targetFormId":"0x14"})")
                ["error"] == "invalid_snapshot_request", "no target in capabilities");
    auto request = Json::parse(snapshot);
    for (const Json& invalid : {Json(nullptr), Json(20), Json("0x00000000"), Json("0x100000000"), Json("0x12abx")}) {
        request["targetFormId"] = invalid;
        Require(reader.HandleRequest(request.dump().c_str())["error"] == "invalid_snapshot_target", "reject invalid target");
    }
    request.erase("targetFormId");
    Require(reader.HandleRequest(request.dump().c_str())["error"] == "invalid_snapshot_target", "target is required");
    nextTask = std::promise<Delegate*>();
    auto queued = nextTask.get_future();
    auto worker = std::async(std::launch::async, [&reader] { return reader.HandleRequest(snapshot); });
    Require(queued.wait_for(2s) == std::future_status::ready, "owned request queued");
    auto* task = queued.get();
    task->Run();
    task->Dispose();
    const auto result = worker.get();
    Require(result["available"] == true && result["observedTarget"] == "0xFF00100A" &&
            result["sample"]["requestNonce"] == "0123456789abcdef0123456789abcdef", "fenced target reaches completed task");
}
}

int main()
{
    try {
        TestBasis();
        TestTarget();
        std::cout << "17 SE look observer checks passed using synthetic projection and SKSE task queue.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
