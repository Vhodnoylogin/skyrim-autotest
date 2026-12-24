// Compile the production include against a modeled OpenVR source and Windows BCrypt.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <Windows.h>
#include <bcrypt.h>

#include "VRInputState.h"

#include <algorithm>
#include <atomic>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstring>
#include <future>
#include <iostream>
#include <limits>
#include <mutex>
#include <optional>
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
using DriverId_t = std::uint32_t;
using DriverHandle_t = std::uint64_t;
constexpr DriverHandle_t k_ulInvalidDriverHandle = 0;
constexpr TrackedDeviceIndex_t k_unTrackedDeviceIndex_Hmd = 0;
constexpr TrackedDeviceIndex_t k_unMaxTrackedDeviceCount = 64;
enum ETrackedControllerRole { TrackedControllerRole_Invalid, TrackedControllerRole_LeftHand, TrackedControllerRole_RightHand };
enum ETrackedDeviceClass { TrackedDeviceClass_Invalid, TrackedDeviceClass_HMD, TrackedDeviceClass_Controller };
enum ETrackedDeviceProperty {
    Prop_TrackingSystemName_String = 1000, Prop_SerialNumber_String = 1002, Prop_ParentDriver_Uint64 = 1034
};
enum ETrackedPropertyError { TrackedProp_Success = 0, TrackedProp_BufferTooSmall = 3, TrackedProp_UnknownProperty = 4 };
enum ETrackingUniverseOrigin { TrackingUniverseSeated, TrackingUniverseStanding, TrackingUniverseRawAndUncalibrated };
enum ETrackingResult { TrackingResult_Running_OK = 200, TrackingResult_Running_OutOfRange = 201 };
enum EVRInitError { VRInitError_None, VRInitError_Unknown };

constexpr DriverHandle_t physicalDriver = 6543219876543210ULL;
constexpr DriverHandle_t otherDriver = 4567891234567890ULL;
constexpr auto IVRDriverManager_Version = "IVRDriverManager_001";
[[maybe_unused]] void* __cdecl VR_GetGenericInterface(const char*, EVRInitError*) { return nullptr; }

enum class PropertyFault { none, unavailable, embeddedNull, unterminated };

struct IVRSystem {
    std::array<std::string_view, 4> serials{"private-hmd-a", "private-left-b", "private-right-c", "private-reassigned-d"};
    std::array<TrackedDeviceIndex_t, 2> hands{1, 2};
    std::array<DriverHandle_t, 4> parents{physicalDriver, physicalDriver, physicalDriver, physicalDriver};
    bool parentError = false;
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

struct IVRDriverManager {
    std::array<std::string_view, 3> names{"test_driver", "other_driver", "outside_provider"};
    std::uint32_t count = static_cast<std::uint32_t>(names.size());
    DriverHandle_t handle = physicalDriver;
    bool malformedName = false;

    std::uint32_t GetDriverCount() const { return count; }

    std::uint32_t GetDriverName(DriverId_t id, char* buffer, std::uint32_t capacity)
    {
        const auto name = names.at(id);
        const auto length = static_cast<std::uint32_t>(name.size() + 1);
        if (length <= capacity) {
            std::memcpy(buffer, name.data(), name.size());
            buffer[name.size()] = malformedName ? 'x' : '\0';
        }
        return length;
    }

    DriverHandle_t GetDriverHandle(const char* name)
    {
        return std::string_view(name) == "test_driver" ? handle : otherDriver;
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
    compositor, active, generation, invalidHmdPose, invalidHandPose, invalidAxis, slow,
    driverManager, driverHandle, driverName, parentDriver };

struct Fixture {
    vr::IVRSystem system, otherSystem;
    vr::IVRCompositor compositor, otherCompositor;
    vr::IVRDriverManager manager, otherManager;
    vr::IVRDriverManager* selectedManager = &manager;
    RE::BSOpenVR openvr{&system, {&compositor}};
    vr::IVRCompositor* selectedCompositor = &compositor;
    Change change = Change::none;
    std::uint64_t generation = 9;
    bool active = false;
    std::promise<void>* controllerEntered = nullptr;
    std::future<void>* releaseController = nullptr;
    std::vector<vr::TrackedDeviceIndex_t> handReads;
    std::vector<vr::TrackedDeviceIndex_t> parentReads;
    unsigned managerReads = 0;
} fixture;

RE::BSOpenVR* RE::BSOpenVR::GetSingleton() { return &fixture.openvr; }
vr::IVRCompositor* RE::BSOpenVR::GetIVRCompositor() { return fixture.selectedCompositor; }

vr::IVRDriverManager* ReadModeledDriverManager()
{
    ++fixture.managerReads;
    return fixture.selectedManager;
}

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

std::uint64_t g_uint64Property(vr::IVRSystem* system, vr::TrackedDeviceIndex_t index,
    vr::ETrackedDeviceProperty property, vr::ETrackedPropertyError* error)
{
    Require(system == &fixture.system && property == vr::Prop_ParentDriver_Uint64,
        "parent lookup did not use the original uint64 property");
    fixture.parentReads.push_back(index);
    *error = system->parentError ? vr::TrackedProp_UnknownProperty : vr::TrackedProp_Success;
    return system->parents.at(index);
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
    case Change::driverManager: fixture.selectedManager = &fixture.otherManager; break;
    case Change::driverHandle: fixture.manager.handle = vr::otherDriver; break;
    case Change::driverName: fixture.manager.names[0] = "other_name"; break;
    case Change::parentDriver: fixture.system.parents[2] = vr::otherDriver; break;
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

#if __has_include("../../../main/native/devbench/VRDeviceProvenance.inl")
#include "../../../main/native/devbench/VRDeviceProvenance.inl"
#else
#include "../../native/devbench/VRDeviceProvenance.inl"
#endif

void Reset()
{
    fixture = {};
    fixture.openvr = {&fixture.system, {&fixture.compositor}};
    fixture.selectedCompositor = &fixture.compositor;
    fixture.selectedManager = &fixture.manager;
}

json Request(std::string_view requestNonce = firstNonce)
{
    return {{"device", kDevice}, {"action", "observeProvenance"}, {"nonce", requestNonce}};
}

json DriverRequest(std::string_view name = "test_driver", std::string_view requestNonce = firstNonce)
{
    return {{"device", kDevice}, {"action", "observeDriverProvenance"}, {"nonce", requestNonce}, {"driver", name}};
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

void Refuse(const json& request, int status, std::string_view reason,
    ProvenanceDriverManagerReader manager = nullptr)
{
    try {
        ObserveTrackedSetProvenance(request, manager);
    } catch (const ToolError& error) {
        Require(error.status == status && std::string_view(error.what()).find(reason) != std::string_view::npos,
            error.what());
        return;
    }
    throw std::runtime_error("invalid native observation returned a success envelope");
}

void RegisteredDriverBracket()
{
    Reset();
    const auto first = ObserveTrackedSetProvenance(DriverRequest(), ReadModeledDriverManager);
    const auto second = ObserveTrackedSetProvenance(DriverRequest("test_driver", nextNonce), ReadModeledDriverManager);
    const auto& readings = first.at("readings");
    Require(first.at("contract") == kDriverProvenanceContract && first.at("action") == kDriverProvenanceAction
        && first.at("driver") == "test_driver" && first.at("nonce") == firstNonce && second.at("nonce") == nextNonce
        && first.at("producerPid") == GetCurrentProcessId() && first.at("idleOverrideGeneration") == 9
        && second.at("readings").at("seq").get<std::uint64_t>() == readings.at("seq").get<std::uint64_t>() + 1,
        "driver reply retains participant, request and producer identity");
    Require(fixture.managerReads == 4 && fixture.parentReads
        == std::vector<vr::TrackedDeviceIndex_t>{0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2}
        && fixture.handReads == std::vector<vr::TrackedDeviceIndex_t>{1, 2, 1, 2},
        "each driver bracket rechecks manager and every device around both controller reads");

    for (const auto* role : {"hmd", "left", "right"}) {
        const auto& identity = readings.at(role).at("driverReported");
        Require(identity.size() == 3 && identity.at("parentDriver") == "test_driver"
            && identity == second.at("readings").at(role).at("driverReported"),
            "only the exact named parent and the two existing identity digests are returned");
    }
    Require(readings.at("left").at("controllerReadSucceeded") == true
        && readings.at("right").at("controllerReadSucceeded") == true
        && readings.at("left").at("controller").at("packetNumber") == 42
        && readings.at("right").at("controller").at("packetNumber") == 43
        && first.dump().find("private-") == std::string::npos
        && first.dump().find(std::to_string(vr::physicalDriver)) == std::string::npos,
        "both controller reads remain visible without raw private strings or handles");

    fixture.system.parentError = true;
    fixture.selectedManager = nullptr;
    fixture.managerReads = 0;
    fixture.parentReads.clear();
    const auto legacy = ObserveTrackedSetProvenance(Request(), ReadModeledDriverManager);
    Require(legacy.at("contract") == kProvenanceContract && legacy.at("action") == "observeProvenance"
        && !legacy.contains("driver") && fixture.managerReads == 0 && fixture.parentReads.empty(),
        "legacy route does not consult driver inventory or parent properties");
    for (const auto* role : {"hmd", "left", "right"}) {
        auto commonIdentity = readings.at(role).at("driverReported");
        commonIdentity.erase("parentDriver");
        Require(legacy.at("readings").at(role).at("driverReported") == commonIdentity,
            "legacy route retains its existing identity shape");
    }
}

void RegisteredDriverRefusals()
{
    const auto refuseDriver = [](int status, std::string_view reason, const json& request = DriverRequest()) {
        Refuse(request, status, reason, ReadModeledDriverManager);
    };
    for (const auto name : {"null", "UPPER", "failed/path", ""}) {
        Reset();
        refuseDriver(400, "bounded non-null driver name", DriverRequest(name));
        Require(fixture.managerReads == 0, "invalid name failed before driver manager access");
    }
    Reset();
    auto request = DriverRequest();
    request["extra"] = true;
    refuseDriver(400, "requires only device", request);
    refuseDriver(400, "lowercase hex nonce", DriverRequest("test_driver", "wrong"));
    refuseDriver(503, "one exact registered driver name", DriverRequest("absent"));
    Require(fixture.handReads.empty() && fixture.parentReads.empty(), "absent name failed before device access");

    Reset();
    fixture.manager.names[1] = "test_driver";
    refuseDriver(503, "one exact registered driver name");
    Reset();
    fixture.manager.count = 65;
    refuseDriver(503, "driver inventory is unavailable");
    Reset();
    fixture.manager.malformedName = true;
    refuseDriver(503, "name is unavailable or malformed");
    Reset();
    fixture.manager.handle = vr::k_ulInvalidDriverHandle;
    refuseDriver(503, "registered driver handle is unavailable");
    Reset();
    fixture.selectedManager = nullptr;
    refuseDriver(503, "driver manager is unavailable");
    Reset();
    fixture.system.parentError = true;
    refuseDriver(503, "parent driver is unavailable");
    Reset();
    fixture.system.parents[0] = vr::k_ulInvalidDriverHandle;
    refuseDriver(503, "parent driver is unavailable");
    Reset();
    fixture.system.parents[1] = vr::otherDriver;
    refuseDriver(409, "does not belong to the requested driver");
    Require(fixture.handReads.empty(), "wrong parent failed before controller access");

    for (const auto change : {Change::driverManager, Change::driverHandle, Change::generation, Change::serial}) {
        Reset();
        fixture.change = change;
        refuseDriver(409, "scope changed during acquisition");
        Require(fixture.handReads == std::vector<vr::TrackedDeviceIndex_t>{1, 2},
            "successful original hand reads alone cannot certify a changed scope");
    }
    Reset();
    fixture.change = Change::parentDriver;
    refuseDriver(409, "does not belong to the requested driver");
    Require(fixture.handReads == std::vector<vr::TrackedDeviceIndex_t>{1, 2},
        "parent replacement was detected after both successful hand reads");
    Reset();
    fixture.change = Change::driverName;
    refuseDriver(503, "one exact registered driver name");
    Reset();
    fixture.change = Change::invalidHandPose;
    refuseDriver(503, "pose is invalid");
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
        RegisteredDriverBracket();
        RegisteredDriverRefusals();
        RefuseOverlappingAcquisition();
        Refusals();
        std::cout << "VR device provenance native model passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "VR device provenance native model failed: " << error.what() << '\n';
        return 1;
    }
}
