// Compile the production include against a modeled OpenVR source and Windows BCrypt.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <Windows.h>
#include <bcrypt.h>

#include "VRInputState.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstring>
#include <future>
#include <iostream>
#include <limits>
#include <mutex>
#include <ranges>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using std::chrono::duration_cast;
using std::chrono::milliseconds;
using std::chrono::nanoseconds;
using std::chrono::seconds;
using std::chrono::steady_clock;
using dvb::json;
using dvb::VRTrackedDeviceState;
using dvb::VRTrackedInputFrame;
using dvb::VRTrackedInputFrameJson;
using dvb::VRTrackedPoseState;

constexpr auto kDevice = "vrTrackedSet";
constexpr auto firstNonce = "11112222333344445555666677778888";
constexpr auto nextNonce = "abcdabcdabcdabcdabcdabcdabcdabcd";
std::atomic<bool> g_vrReady{true};

class ToolError : public std::runtime_error {
public:
    ToolError(int code, const char* reason) : std::runtime_error(reason), status(code) {}
    const int status;
};

void Require(bool condition, const char* reason)
{
    if (!condition) {
        throw std::runtime_error(reason);
    }
}

namespace vr {
using TrackedDeviceIndex_t = std::uint32_t;
constexpr TrackedDeviceIndex_t k_unTrackedDeviceIndex_Hmd = 0;
constexpr TrackedDeviceIndex_t k_unMaxTrackedDeviceCount = 64;
enum ETrackedControllerRole { TrackedControllerRole_Invalid, TrackedControllerRole_LeftHand, TrackedControllerRole_RightHand };
enum ETrackedDeviceClass { TrackedDeviceClass_Invalid, TrackedDeviceClass_HMD, TrackedDeviceClass_Controller };
enum ETrackedDeviceProperty { Prop_TrackingSystemName_String = 1000, Prop_SerialNumber_String = 1002 };
enum ETrackedPropertyError { TrackedProp_Success = 0, TrackedProp_BufferTooSmall = 3, TrackedProp_UnknownProperty = 4 };
enum ETrackingUniverseOrigin { TrackingUniverseSeated, TrackingUniverseStanding, TrackingUniverseRawAndUncalibrated };
enum ETrackingResult { TrackingResult_Running_OK = 200, TrackingResult_Running_OutOfRange = 201 };

enum class PropertyFault { none, unavailable, embeddedNull, unterminated };

struct IVRSystem {
    std::array<std::string_view, 4> serials{"private-hmd-a", "private-left-b", "private-right-c", "private-reassigned-d"};
    std::array<TrackedDeviceIndex_t, 2> hands{1, 2};
    PropertyFault propertyFault{};

    std::uint32_t GetStringTrackedDeviceProperty(TrackedDeviceIndex_t index, ETrackedDeviceProperty property,
        char* value, std::uint32_t capacity, ETrackedPropertyError* error)
    {
        Require(index < serials.size(), "provider called property for an unbound device");
        const auto serial = property == Prop_SerialNumber_String;
        Require(serial || property == Prop_TrackingSystemName_String, "unexpected provenance property ID");
        const auto text = serial ? serials[index] : std::string_view{"private-tracking-provider-a"};
        const auto length = static_cast<std::uint32_t>(text.size() + 1);
        if (length > capacity) {
            *error = TrackedProp_BufferTooSmall;
            return length;
        }
        if (serial && index == 0 && propertyFault == PropertyFault::unavailable) {
            *error = TrackedProp_UnknownProperty;
            return 0;
        }
        std::memcpy(value, text.data(), text.size());
        value[length - 1] = serial && index == 0 && propertyFault == PropertyFault::unterminated ? 'x' : '\0';
        if (serial && index == 0 && propertyFault == PropertyFault::embeddedNull) {
            value[1] = '\0';
        }
        *error = TrackedProp_Success;
        return length;
    }
};

struct IVRCompositor {
    ETrackingUniverseOrigin origin = TrackingUniverseStanding;
    ETrackingUniverseOrigin GetTrackingSpace() const { return origin; }
};

struct VRControllerState_t {
    std::uint32_t unPacketNum{};
    std::uint64_t ulButtonPressed{};
    std::uint64_t ulButtonTouched{};
    struct Axis { float x{}, y{}; };
    Axis rAxis[5]{};
};

struct TrackedDevicePose_t {
    bool connected = true;
    bool valid = true;
    ETrackingResult eTrackingResult = TrackingResult_Running_OK;
    std::array<float, 12> matrix{1, 0, 0, .25f, 0, 1, 0, .5f, 0, 0, 1, .75f};
};
}

namespace REL {
struct Module {
    static bool IsVR() { return true; }
};
}

namespace RE {
struct BSOpenVR {
    vr::IVRSystem* vrSystem = nullptr;
    struct { vr::IVRCompositor* vrCompositor = nullptr; } vrContext;
    static BSOpenVR* GetSingleton();
    static vr::IVRCompositor* GetIVRCompositor();
};
}

enum class Change { none, controllerLeftFails, controllerRightFails, serial, role, origin, system,
    compositor, active, generation, invalidHmdPose, invalidHandPose, invalidAxis, slow };

struct Fixture {
    vr::IVRSystem system, otherSystem;
    vr::IVRCompositor compositor, otherCompositor;
    RE::BSOpenVR openvr{&system, {&compositor}};
    vr::IVRCompositor* selectedCompositor = &compositor;
    Change change = Change::none;
    std::uint64_t generation = 9;
    bool active = false;
    std::promise<void>* controllerEntered = nullptr;
    std::future<void>* releaseController = nullptr;
    std::vector<vr::TrackedDeviceIndex_t> handReads;
} fixture;

RE::BSOpenVR* RE::BSOpenVR::GetSingleton() { return &fixture.openvr; }
vr::IVRCompositor* RE::BSOpenVR::GetIVRCompositor() { return fixture.selectedCompositor; }

struct VRTrackedSetManager {
    static VRTrackedSetManager& Get()
    {
        static VRTrackedSetManager manager;
        return manager;
    }

    json Status() const
    {
        return {{"active", fixture.active}, {"starting", false}, {"restoring", false},
            {"restorationAttemptActive", false}, {"generation", fixture.generation}};
    }
};

vr::TrackedDeviceIndex_t g_roleIndex(vr::IVRSystem* system, vr::ETrackedControllerRole role)
{
    return system->hands.at(static_cast<std::size_t>(role) - 1);
}

vr::ETrackedDeviceClass g_deviceClass(vr::IVRSystem*, vr::TrackedDeviceIndex_t index)
{
    return index == 0 ? vr::TrackedDeviceClass_HMD : vr::TrackedDeviceClass_Controller;
}

vr::ETrackedControllerRole g_indexRole(vr::IVRSystem* system, vr::TrackedDeviceIndex_t index)
{
    if (index == system->hands[0]) {
        return vr::TrackedControllerRole_LeftHand;
    }
    return index == system->hands[1] ? vr::TrackedControllerRole_RightHand : vr::TrackedControllerRole_Invalid;
}

bool g_connected(vr::IVRSystem*, vr::TrackedDeviceIndex_t index)
{
    return index < 4;
}

void g_getTrackingPose(vr::IVRSystem* system, vr::ETrackingUniverseOrigin origin, float prediction,
    vr::TrackedDevicePose_t* pose, std::uint32_t count)
{
    Require(system == &fixture.system && origin == fixture.compositor.origin && prediction == 0 && count == 1,
        "unexpected HMD observation request");
    *pose = {};
    if (fixture.change == Change::invalidHmdPose) {
        pose->eTrackingResult = vr::TrackingResult_Running_OutOfRange;
    }
}

VRTrackedPoseState ReadPose(const vr::TrackedDevicePose_t& pose, vr::TrackedDeviceIndex_t index)
{
    return {true, pose.connected, pose.valid, index, pose.eTrackingResult, pose.matrix};
}

void MutateAfterHandReads()
{
    switch (fixture.change) {
    case Change::serial: fixture.system.serials[1] = "private-replaced-left-e"; break;
    case Change::role: fixture.system.hands[0] = 3; break;
    case Change::origin: fixture.compositor.origin = vr::TrackingUniverseSeated; break;
    case Change::system: fixture.openvr.vrSystem = &fixture.otherSystem; break;
    case Change::compositor: fixture.selectedCompositor = &fixture.otherCompositor; break;
    case Change::active: fixture.active = true; break;
    case Change::generation: ++fixture.generation; break;
    case Change::slow: Sleep(300); break;
    default: break;
    }
}

bool g_controllerStatePose(vr::IVRSystem* system, vr::ETrackingUniverseOrigin origin,
    vr::TrackedDeviceIndex_t index, vr::VRControllerState_t* state, std::uint32_t size, vr::TrackedDevicePose_t* pose)
{
    Require(system == &fixture.system && origin == fixture.compositor.origin && size == sizeof(*state),
        "unexpected controller observation request");
    fixture.handReads.push_back(index);
    *pose = {};
    state->unPacketNum = 41 + index;
    state->ulButtonPressed = 1ULL << (index + 31);
    state->ulButtonTouched = 1ULL << (index + 35);
    state->rAxis[2] = {.25f, -.5f};
    if (index == 2) {
        if (fixture.change == Change::invalidHandPose) {
            pose->matrix[9] = std::numeric_limits<float>::quiet_NaN();
        }
        if (fixture.change == Change::invalidAxis) {
            state->rAxis[2].x = std::numeric_limits<float>::infinity();
        }
        MutateAfterHandReads();
        if (fixture.controllerEntered) {
            fixture.controllerEntered->set_value();
            Require(fixture.releaseController->wait_for(seconds(2)) == std::future_status::ready,
                "modeled controller read was never released");
        }
    }
    return !(index == 1 && fixture.change == Change::controllerLeftFails)
        && !(index == 2 && fixture.change == Change::controllerRightFails);
}

#include "../../native/devbench/VRDeviceProvenance.inl"

void Reset()
{
    fixture = {};
    fixture.openvr = {&fixture.system, {&fixture.compositor}};
    fixture.selectedCompositor = &fixture.compositor;
}

json Request(std::string_view requestNonce = firstNonce)
{
    return {{"device", kDevice}, {"action", "observeProvenance"}, {"nonce", requestNonce}};
}

void StableBracket()
{
    Reset();
    // Each interface is resolved independently. Exercise the existing fallback compositor.
    fixture.selectedCompositor = nullptr;
    const auto first = ObserveTrackedSetProvenance(Request());
    const auto second = ObserveTrackedSetProvenance(Request(nextNonce));
    const auto& readings = first.at("readings");
    Require(first.at("contract") == kProvenanceContract && first.at("device") == kDevice
        && first.at("action") == "observeProvenance" && first.at("source") == "openvr_original_driver_reported"
        && first.at("nonce") == firstNonce && second.at("nonce") == nextNonce
        && first.at("producerPid") == GetCurrentProcessId() && first.at("idleOverrideGeneration") == 9,
        "provenance reply reports its producer, generation, and exact request nonce");
    const auto duration = first.at("producerEndNs").get<std::int64_t>() - first.at("producerBeginNs").get<std::int64_t>();
    Require(duration > 0 && duration <= duration_cast<nanoseconds>(kProvenanceMaximum).count()
        && second.at("readings").at("seq").get<std::uint64_t>() == readings.at("seq").get<std::uint64_t>() + 1
        && !readings.contains("tMs"), "bracket bounds and sequence derive from the observation");
    Require(fixture.handReads == std::vector<vr::TrackedDeviceIndex_t>{1, 2, 1, 2},
        "each frame reads both controllers once, in role order");
    Require(readings.at("hmd").at("index") == 0 && readings.at("left").at("index") == 1
        && readings.at("right").at("index") == 2 && readings.at("originCode") == vr::TrackingUniverseStanding,
        "frame retains one origin and three tracked device indices");
    for (const auto role : {"left", "right"}) {
        const auto& hand = readings.at(role);
        const auto index = hand.at("index").get<std::uint32_t>();
        const auto& controller = hand.at("controller");
        Require(hand.at("controllerReadSucceeded") == true && controller.at("packetNumber") == 41 + index
            && controller.at("pressed") == (1ULL << (index + 31))
            && controller.at("touched") == (1ULL << (index + 35))
            && controller.at("axes").at(2) == json::array({.25f, -.5f}), "retain both actual controller readbacks");
    }
    std::array<std::string, 3> keys;
    std::size_t index = 0;
    for (const auto role : {"hmd", "left", "right"}) {
        const auto& identity = readings.at(role).at("driverReported");
        Require(identity == second.at("readings").at(role).at("driverReported"), "stable devices retain their private digests");
        for (const auto name : {"serialKey", "trackingSystemKey"}) {
            const auto digest = identity.at(name).get<std::string>();
            Require(digest.size() == 64 && digest.find_first_not_of("0123456789abcdef") == std::string::npos,
                "identity is represented as a SHA-256 digest");
        }
        keys[index++] = identity.at("serialKey").get<std::string>();
    }
    Require(keys[0] != keys[1] && keys[0] != keys[2] && keys[1] != keys[2]
        && first.dump().find("private-") == std::string::npos, "three distinct identities without raw private strings");
}

void Refuse(const json& request, int status, std::string_view reason)
{
    try {
        ObserveTrackedSetProvenance(request);
    } catch (const ToolError& error) {
        Require(error.status == status && std::string_view(error.what()).find(reason) != std::string_view::npos,
            error.what());
        return;
    }
    throw std::runtime_error("invalid native observation returned a success envelope");
}

void RefuseOverlappingAcquisition()
{
    Reset();
    std::promise<void> entered, release;
    auto enteredNotice = entered.get_future();
    auto released = release.get_future();
    fixture.controllerEntered = &entered;
    fixture.releaseController = &released;
    auto reading = std::async(std::launch::async, [] {
        try {
            ObserveTrackedSetProvenance(Request());
        } catch (const ToolError& error) {
            // This control forces a scheduling overlap. Slow scheduling may exceed the
            // first observation's deadline while the competing request is being refused.
            Require(error.status == 503 && std::string_view(error.what()).find("clock bounds") != std::string_view::npos,
                error.what());
        }
    });
    Require(enteredNotice.wait_for(seconds(2)) == std::future_status::ready, "first acquisition never entered controller read");
    Refuse(Request(nextNonce), 409, "acquisition is busy");
    release.set_value();
    reading.get();
    Require(fixture.handReads == std::vector<vr::TrackedDeviceIndex_t>{1, 2},
        "competing request performed no controller reads");
}

void Refusals()
{
    struct Case { Change change; int status; const char* reason; };
    constexpr std::array cases{
        Case{Change::controllerLeftFails, 503, "controller state and pose read failed"},
        Case{Change::controllerRightFails, 503, "controller state and pose read failed"},
        Case{Change::serial, 409, "scope changed"},
        Case{Change::role, 409, "scope changed"},
        Case{Change::origin, 409, "scope changed"},
        Case{Change::system, 409, "scope changed"},
        Case{Change::compositor, 409, "scope changed"},
        Case{Change::active, 409, "idle DevBench input override"},
        Case{Change::generation, 409, "scope changed"},
        Case{Change::invalidHmdPose, 503, "pose is invalid"},
        Case{Change::invalidHandPose, 503, "pose is invalid"},
        Case{Change::invalidAxis, 503, "axes are invalid"},
        Case{Change::slow, 503, "clock bounds"},
    };
    for (const auto& item : cases) {
        Reset();
        fixture.change = item.change;
        Refuse(Request(), item.status, item.reason);
    }
    for (const auto fault : {vr::PropertyFault::unavailable, vr::PropertyFault::embeddedNull,
            vr::PropertyFault::unterminated}) {
        Reset();
        fixture.system.propertyFault = fault;
        Refuse(Request(), 503, "identity is unavailable or malformed");
        Require(fixture.handReads.empty(), "bad properties fail before controller sampling");
    }
    Reset();
    fixture.system.serials[2] = fixture.system.serials[1];
    Refuse(Request(), 503, "device identities are ambiguous");
    Reset();
    fixture.active = true;
    Refuse(Request(), 409, "idle DevBench input override");
    Require(fixture.handReads.empty(), "active override refuses before controller sampling");
    Refuse(Request("wrong"), 400, "lowercase hex nonce");
}
}

int main()
{
    try {
        StableBracket();
        RefuseOverlappingAcquisition();
        Refusals();
        std::cout << "VR device provenance native model passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "VR device provenance native model failed: " << error.what() << '\n';
        return 1;
    }
}
