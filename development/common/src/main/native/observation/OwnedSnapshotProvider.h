#pragma once

#include "DevBenchHost.h"
#include "SKSETaskThread.h"

#include <Windows.h>
#include <nlohmann/json.hpp>

#include <atomic>
#include <chrono>
#include <concepts>
#include <cstdint>
#include <exception>
#include <functional>
#include <future>
#include <memory>
#include <mutex>
#include <string>
#include <string_view>
#include <utility>

namespace autotest::observation {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;

// A policy describes one read-only SKSE snapshot. Policies with ParseTarget
// admit one additional targetFormId and sample it inside the same fenced task.
template <class Policy>
class Provider {
    using DispatchMode = SKSETaskThread::Mode;
    static constexpr bool withOperationNonce = requires(Json& reply, std::uint32_t target, std::string_view nonce) {
        { Policy::Sample(reply, target, nonce) } -> std::same_as<const char*>;
    };
    static constexpr bool requiresTarget = requires(const Json& field) {
        { Policy::ParseTarget(field) } -> std::same_as<std::uint32_t>;
    };
    // Only explicitly selectable actor snapshots can receive a frozen selector.
    static constexpr bool withSelection = requires(Json& reply, std::uint32_t target, const Json& selection) {
        { Policy::SampleSelected(reply, target, selection) } -> std::same_as<const char*>;
    };
    static_assert(!withSelection || (requiresTarget && !withOperationNonce));

    static constexpr bool nativeStartup = requires { typename Policy::NativeStartupWitness; };
    static constexpr bool hasVRInitialObservation = requires {
        { Policy::ObserveVRInitialCell() } -> std::same_as<std::uint32_t>;
    };
    static constexpr bool hasSEPump = requires(const SEWindowCensus& windows, Clock::time_point deadline,
                                               std::function<void(std::uintptr_t)> sample, std::function<void()> wait) {
        { Policy::RunPump(windows, deadline, std::move(sample), std::move(wait)) } -> std::same_as<const char*>;
    };
    static constexpr bool hasVRPump = requires(const SEWindowCensus& windows, Clock::time_point deadline,
                                               std::function<void(std::uintptr_t)> sample, std::function<void()> wait) {
        { Policy::RunVRPump(windows, deadline, std::move(sample), std::move(wait)) } -> std::same_as<const char*>;
        { Policy::AcceptsVRPumpCaller(std::uintptr_t{}) } -> std::same_as<bool>;
    };

public:
    explicit Provider(const SKSE::TaskInterface* tasks = nullptr, bool allowInitialVR = false) :
        tasks_(tasks), allowInitialVR_(allowInitialVR && hasVRInitialObservation) {}

    bool TaskThreadReady() const noexcept { return taskThread_.Ready(); }
    bool IsTaskThread() const noexcept { return taskThread_.IsCurrent(); }

    SEWindowCensus AnchoredGameWindow() const noexcept
    {
        if (taskThread_.DispatchMode() == DispatchMode::deferred) {
            return {};
        }
        const auto lease = taskThread_.Acquire();
        return lease.ready ? lease.windows : SEWindowCensus{};
    }

    bool HasActiveWorld(std::uint64_t epoch) const noexcept
    {
        const auto world = world_.load();
        return (world & active) != 0 && Epoch(world) == epoch;
    }

    void CaptureStartupThread(bool anchoredSE, SKSETaskThread::ReadWindows readWindows = ReadSEGameWindows)
    {
        CaptureStartupThread(anchoredSE ? DispatchMode::seWindow : DispatchMode::deferred, readWindows);
    }

    void CaptureStartupThread(DispatchMode mode, SKSETaskThread::ReadWindows readWindows)
    {
        taskThread_.CaptureStartup(mode, readWindows);
    }

    bool Initialize(const SKSE::LoadInterface* load, bool anchoredSE = false, bool anchoredVR = false)
    {
        if constexpr (hasVRInitialObservation) {
            const REL::Version vrLoader{1, 4, 15, 1};
            allowInitialVR_ = load && !load->IsEditor() && load->RuntimeVersion() == vrLoader &&
                              REL::Module::IsVR() && REL::Module::get().version() == SKSE::RUNTIME_VR_1_4_15;
        }
        if (anchoredVR) {
            if (!hasVRPump || !allowInitialVR_ || anchoredSE) {
                return false;
            }
            CaptureStartupThread(DispatchMode::vrWindow, ReadVRGameWindows);
        } else {
            CaptureStartupThread(anchoredSE);
        }
        SKSE::Init(load);
        tasks_ = SKSE::GetTaskInterface();
        return tasks_ != nullptr;
    }

    void OnMessage(SKSE::MessagingInterface::Message* message)
    {
        if (!message) {
            return;
        }
        switch (message->type) {
        case SKSE::MessagingInterface::kDataLoaded:
            Register();
            break;
        case SKSE::MessagingInterface::kPreLoadGame:
            Transition(false, message->type);
            break;
        case SKSE::MessagingInterface::kPostLoadGame:
            Transition(message->data != nullptr, message->type);
            break;
        case SKSE::MessagingInterface::kNewGame:
            Transition(true, message->type);
            break;
        }
    }

    static void Handle(void* user, const char* args, void* sink, DevBenchAPI::WriteFn write)
    {
        std::string payload;
        try {
            payload = static_cast<Provider*>(user)->HandleRequest(args).dump();
        } catch (...) {
            write(sink, R"({"ok":false,"available":false,"error":"provider_exception"})");
            return;
        }
        write(sink, payload.c_str());
    }

    Json HandleRequest(const char* args)
    {
        const auto world = world_.load();
        const auto input = Json::parse(args ? args : "", nullptr, false);
        if (!input.is_object() || !input.contains("kind") || input.at("kind") != Policy::kind ||
            !input.contains("action") || !input.at("action").is_string()) {
            return Failure(world, "invalid_request");
        }
        for (const auto& field : input.items()) {
            const auto& key = field.key();
            if (key != "kind" && key != "action" && key != "timeoutMs" && key != "requestNonce" &&
                !(requiresTarget && key == "targetFormId") && !(withOperationNonce && key == "operationNonce") &&
                !(withSelection && key == "selection" && field.value().is_object() && input.at("action")=="snapshot")) {
                return Failure(world, "invalid_request_key");
            }
        }
        const auto timeout = input.value("timeoutMs", Json(2000));
        if (!timeout.is_number_integer()) {
            return Failure(world, "invalid_timeout");
        }
        const auto timeoutMs = timeout.get<std::uint64_t>();
        if (timeoutMs < 100 || timeoutMs > 3000) {
            return Failure(world, "invalid_timeout");
        }
        const auto action = input.at("action").get<std::string>();
        if (action == "capabilities" && !input.contains("requestNonce") && !input.contains("targetFormId") &&
            !input.contains("operationNonce")) {
            // Supplying a native budget opts into the bounded initial observation.
            const auto mode = taskThread_.DispatchMode();
            const bool native = nativeStartup && hasVRInitialObservation &&
                (mode == DispatchMode::seWindow || (mode == DispatchMode::vrWindow && allowInitialVR_));
            if (world == 0 && (native || (allowInitialVR_ && input.contains("timeoutMs")))) {
                return Dispatch(world, std::chrono::milliseconds(timeoutMs), {}, 0, {}, true);
            }
            return Capabilities(world);
        }
        const auto nonce = input.value("requestNonce", Json());
        if (action != "snapshot" || !nonce.is_string() || !ValidNonce(nonce.get_ref<const std::string&>())) {
            return Failure(world, "invalid_snapshot_request");
        }
        std::uint32_t target = 0;
        if constexpr (requiresTarget) {
            if (!input.contains("targetFormId") || !(target = Policy::ParseTarget(input.at("targetFormId")))) {
                return Failure(world, "invalid_snapshot_target");
            }
        }
        std::string operationNonce;
        if constexpr (withOperationNonce) {
            static_assert(requiresTarget);
            if (const auto op = input.find("operationNonce"); op != input.end()) {
                if (!op->is_string() || !ValidNonce(op->get_ref<const std::string&>()) || *op == nonce) {
                    return Failure(world, "invalid_operation_nonce");
                }
                operationNonce = op->get<std::string>();
            }
        }
        return Dispatch(world, std::chrono::milliseconds(timeoutMs), nonce.get<std::string>(), target,
                        std::move(operationNonce), false, input.value("selection", Json{}));
    }

private:
    static constexpr std::uint64_t active = 1;
    static constexpr std::uint64_t initialPending = 2;
    static constexpr std::uint64_t initialActive = initialPending | active;
    // The inferred VR epoch must be distinguishable from an actual first SKSE notification.
    static constexpr std::uint64_t inferredVR = std::uint64_t{1} << 63;
    static constexpr std::uint64_t initialActiveVR = initialActive | inferredVR;

    static constexpr std::uint64_t Epoch(std::uint64_t world) noexcept
    {
        return (world & ~inferredVR) >> 1;
    }

    struct Request {
        std::promise<Json> response;
        std::uint64_t world;
        Clock::time_point deadline;
        std::string nonce;
        std::uint32_t target = 0;
        std::string operationNonce;
        bool initial;
        std::uint64_t observedWorld;
        SKSETaskThread::Lease lease;
        std::uintptr_t pumpReturnRva = 0;
        std::uint32_t initialVRCell = 0;
        Json selection;
    };

    static bool ValidNonce(std::string_view value)
    {
        return value.size() == 32 && value.find_first_not_of("0123456789abcdef") == std::string_view::npos;
    }

    Json Envelope(std::uint64_t world, std::uint32_t observedCell = 0) const
    {
        FILETIME creation{}, exit{}, kernel{}, user{};
        const bool identified = GetProcessTimes(GetCurrentProcess(), &creation, &exit, &kernel, &user) != FALSE;
        const auto birth = (std::uint64_t{creation.dwHighDateTime} << 32) | creation.dwLowDateTime;
        Json reply = {
            {"schemaVersion", 2}, {"contract", "owned-snapshot-v2"}, {"provider", Policy::kind},
            {"providerVersion", Policy::version}, {"ok", identified}, {"readOnly", true},
            {"lifecycleEpoch", Epoch(world)}, {"process", {
                {"identityAvailable", identified}, {"pid", GetCurrentProcessId()}, {"createdFileTime100ns", birth}
            }}
        };
        const auto cell = observedCell ? observedCell : initialCell_.load();
        if ((world == initialActiveVR || (!nativeStartup && world == initialActive && taskThread_.DispatchMode() != DispatchMode::vrWindow))
            && cell != 0) {
            reply[nativeStartup ? "nativeStartupWitness" : "initialWorld"] = {{"basis", "loaded_player3d_attached_cell_no_startup_menu"}, {"cellFormId", cell}};
        }
        Policy::Describe(reply);
        return reply;
    }

    Json Failure(std::uint64_t world, const char* reason) const
    {
        auto reply = Envelope(world);
        reply["ok"] = false;
        reply["available"] = false;
        reply["error"] = reason;
        return reply;
    }

    Json TaskEvidence(const SKSETaskThread::Lease& lease, bool callback = false,
                      std::uintptr_t pumpReturnRva = 0) const
    {
        const auto observed = taskThread_.Diagnose();
        const bool vr = observed.mode == DispatchMode::vrWindow;
        Json result = {
            {"mode", vr ? "vr_startup_and_window"
                        : observed.mode == DispatchMode::seWindow ? "se_startup_and_window" : "deferred_probe"},
            {"startupTid", observed.startup}, {"submitterTid", observed.submitter},
            {"probeTid", observed.probe}, {"authorityTid", observed.authority},
            {"currentTid", observed.current}, {"handleWait", observed.wait}, {"deferred", observed.deferred}
        };
        if (observed.mode != DispatchMode::deferred) {
            if (vr) {
                result["snapshotTransport"] = "vr_peek_message_import";
            } else if constexpr (hasSEPump) {
                result["snapshotTransport"] = "se_peek_message_import";
            }
            result["evidenceStage"] = callback ? "callback" : "listener";
            if (pumpReturnRva) {
                result["callerRva"] = pumpReturnRva;
            }
            result["windows"] = {{"complete", lease.windows.complete}, {"candidates", lease.windows.candidates},
                                 {"hwnd", reinterpret_cast<std::uintptr_t>(lease.windows.window)},
                                 {"ownerTid", lease.windows.thread}};
        }
        return result;
    }

    Json TaskFailure(std::uint64_t world, const char* error, const SKSETaskThread::Lease& lease = {},
                     bool callback = false, std::uintptr_t pumpReturnRva = 0) const
    {
        auto reply = Failure(world, error);
        reply["taskAuthority"] = TaskEvidence(lease, callback, pumpReturnRva);
        return reply;
    }

    Json Capabilities(std::uint64_t world) const
    {
        if ((world & active) == 0) {
            return Failure(world, "world_unavailable");
        }
        const auto lease = taskThread_.Acquire();
        if (!lease.ready) {
            return TaskFailure(world, "task_thread_unavailable", lease);
        }
        auto reply = Envelope(world);
        if (lease.windows.window) {
            reply["taskAuthority"] = TaskEvidence(lease);
        }
        reply["actions"] = Json::array({"capabilities", "snapshot"});
        if (const auto latest = world_.load(); latest != world) {
            return Failure(latest, "world_unavailable");
        }
        return reply;
    }

    Json ObserveInitialVR(Request& request)
    {
        if constexpr (hasVRInitialObservation) {
            const auto cell = Policy::ObserveVRInitialCell();
            if (cell == 0) {
                return Failure(world_.load(), "world_unavailable");
            }
            if (Clock::now() >= request.deadline) {
                return Failure(world_.load(), "snapshot_deadline_elapsed");
            }
            if (nativeStartup || taskThread_.DispatchMode() == DispatchMode::vrWindow) {
                // Keep the witness private until the exact import has been restored.
                request.initialVRCell = cell;
                auto reply = Envelope(request.world);
                reply["taskAuthority"] = TaskEvidence(request.lease, true, request.pumpReturnRva);
                return reply;
            }
            std::uint64_t pristine = 0;
            if (!world_.compare_exchange_strong(pristine, initialPending)) {
                return Failure(pristine, "world_changed_before_snapshot");
            }
            // Reserve the first epoch before publishing its witness. An SKSE
            // notification can supersede this epoch even during publication.
            initialCell_.store(cell);
            auto reservation = initialPending;
            if (Clock::now() >= request.deadline) {
                return Failure(world_.load(), "snapshot_deadline_elapsed");
            }
            if (world_.compare_exchange_strong(reservation, initialActive)) {
                request.observedWorld = initialActive;
                return Capabilities(initialActive);
            }
            return Failure(reservation, "world_changed_before_snapshot");
        }
        return Failure(world_.load(), "world_unavailable");
    }

    Json Observe(Request& request)
    {
        const auto world = world_.load();
        if (!IsTaskThread()) {
            return TaskFailure(world, "wrong_task_thread", request.lease, true, request.pumpReturnRva);
        }
        if (request.lease.windows.window) {
            if (taskThread_.DispatchMode() == DispatchMode::vrWindow) {
                if constexpr (hasVRPump) {
                    if (!Policy::AcceptsVRPumpCaller(request.pumpReturnRva)) {
                        return TaskFailure(world, "vr_pump_caller_unverified", request.lease, true,
                                           request.pumpReturnRva);
                    }
                }
            } else if (request.pumpReturnRva != 0x65139D && request.pumpReturnRva != 0x6513D2) {
                return TaskFailure(world, "se_pump_caller_unverified", request.lease, true,
                                   request.pumpReturnRva);
            }
            const auto current = taskThread_.Acquire();
            if (!current.ready || current.windows.window != request.lease.windows.window) {
                return TaskFailure(world, "game_window_lease_changed", current, true, request.pumpReturnRva);
            }
        }
        if (Clock::now() >= request.deadline) {
            return Failure(world, "snapshot_deadline_elapsed");
        }
        if (world != request.world || (!request.initial && (world & active) == 0)) {
            return Failure(world, "world_changed_before_snapshot");
        }
        if (request.initial) {
            return ObserveInitialVR(request);
        }
        auto reply = Envelope(world);
        if (reply.at("ok") != true) {
            return Failure(world, "process_identity_unavailable");
        }
        if (const auto latest = world_.load(); latest != world) {
            return Failure(latest, "world_changed_before_snapshot");
        }
        if (request.lease.windows.window && Clock::now() >= request.deadline) {
            return TaskFailure(world, "snapshot_deadline_elapsed", request.lease, true, request.pumpReturnRva);
        }
        const char* error = nullptr;
        if constexpr (withSelection) {
            error = Policy::SampleSelected(reply, request.target, request.selection);
        } else if constexpr (withOperationNonce) {
            error = Policy::Sample(reply, request.target, std::string_view(request.operationNonce));
        } else if constexpr (requiresTarget) {
            error = Policy::Sample(reply, request.target);
        } else {
            error = Policy::Sample(reply);
        }
        if (error) {
            return Failure(world, error);
        }
        const auto observed = Clock::now();
        if (observed >= request.deadline) {
            return Failure(world, "snapshot_deadline_elapsed");
        }
        reply["available"] = true;
        if (request.lease.windows.window) {
            reply["taskAuthority"] = TaskEvidence(request.lease, true, request.pumpReturnRva);
        }
        reply["sample"] = {
            {"lifecycleEpoch", Epoch(world)}, {"sequence", ++sequence_},
            {"producerMonotonicNs", std::chrono::duration_cast<std::chrono::nanoseconds>(observed.time_since_epoch()).count()},
            {"clock", "steady_clock"}, {"phase", "skse_main_thread_task"}, {"requestNonce", request.nonce}
        };
        return reply;
    }

    void Complete(Request& request)
    {
        try {
            request.response.set_value(Observe(request));
        } catch (...) {
            request.response.set_exception(std::current_exception());
        }
    }

    Json PublishInitialVR(Request& request, Json callback)
    {
        auto reply = Envelope(initialActiveVR, request.initialVRCell);
        if (reply.at("ok") != true) {
            return Failure(request.world, "process_identity_unavailable");
        }
        reply["actions"] = Json::array({"capabilities", "snapshot"});
        reply["taskAuthority"] = std::move(callback.at("taskAuthority"));
        reply["taskAuthority"]["importRestored"] = true;
        const auto current = taskThread_.Acquire();
        if (!current.ready || current.windows.window != request.lease.windows.window) {
            return TaskFailure(world_.load(), "game_window_lease_changed", current);
        }
        if (Clock::now() >= request.deadline) {
            return Failure(world_.load(), "snapshot_deadline_elapsed");
        }
        // Only the inferred epoch exposes this value. A concurrent native lifecycle notification wins the CAS.
        initialCell_.store(request.initialVRCell);
        auto pristine = request.world;
        if (!world_.compare_exchange_strong(pristine, initialActiveVR)) {
            return Failure(pristine, "world_changed_after_snapshot");
        }
        return reply;
    }

    Json Dispatch(std::uint64_t world, std::chrono::milliseconds timeout, std::string nonce, std::uint32_t target,
                  std::string operationNonce, bool initial, Json selection = {})
    {
        if (!initial && (world & active) == 0) {
            return Failure(world, "world_unavailable");
        }
        if (!tasks_) {
            return Failure(world, "skse_tasks_unavailable");
        }
        const auto deadline = Clock::now() + timeout;
        const auto lease = taskThread_.Acquire();
        if (taskThread_.BlocksCurrentListener()) {
            return TaskFailure(world, "listener_on_game_thread", lease);
        }
        if (!lease.ready) {
            return TaskFailure(world, "task_thread_unavailable", lease);
        }
        const auto mode = taskThread_.DispatchMode();
        const bool usePump = mode != DispatchMode::deferred;
        auto request = std::make_shared<Request>(Request{{}, world, deadline, std::move(nonce), target,
                                                        std::move(operationNonce), initial, world, lease, 0, 0,
                                                        std::move(selection)});
        auto future = request->response.get_future();
        {
            std::scoped_lock lock(pendingMutex_);
            if (!pending_.expired()) {
                return Failure(world, "snapshot_already_pending");
            }
            pending_ = request;
        }
        bool ready = false;
        const auto wait = [&] { ready = future.wait_until(deadline) == std::future_status::ready; };
        if (usePump) {
            const auto sample = [this, pending = std::weak_ptr<Request>(request)](std::uintptr_t callerRva) {
                if (const auto delivered = pending.lock()) {
                    delivered->pumpReturnRva = callerRva;
                    Complete(*delivered);
                }
            };
            const char* error = nullptr;
            if (mode == DispatchMode::vrWindow) {
                if constexpr (hasVRPump) {
                    error = Policy::RunVRPump(lease.windows, deadline, sample, wait);
                } else {
                    error = "vr_pump_transport_unavailable";
                }
            } else if constexpr (hasSEPump) {
                error = Policy::RunPump(lease.windows, deadline, sample, wait);
            } else {
                error = "se_pump_transport_unavailable";
            }
            if (error) {
                return TaskFailure(world_.load(), error, lease);
            }
        } else {
            tasks_->AddTask([this, request] { Complete(*request); });
            wait();
        }
        if (!ready || Clock::now() >= request->deadline) {
            const auto latest = world_.load();
            return usePump ? TaskFailure(latest, "snapshot_deadline_elapsed", lease)
                           : Failure(latest, "snapshot_deadline_elapsed");
        }
        const auto latest = world_.load();
        if (latest != request->observedWorld) {
            return Failure(latest, "world_changed_after_snapshot");
        }
        auto reply = future.get();
        if (usePump && reply.value("ok", false)) {
            if ((nativeStartup || mode == DispatchMode::vrWindow) && initial) {
                return PublishInitialVR(*request, std::move(reply));
            }
            const auto current = taskThread_.Acquire();
            if (!current.ready || current.windows.window != request->lease.windows.window) {
                return TaskFailure(latest, "game_window_lease_changed", current);
            }
            if (Clock::now() >= deadline) {
                return Failure(world_.load(), "snapshot_deadline_elapsed");
            }
            if (world_.load() != latest) {
                return Failure(world_.load(), "world_changed_after_snapshot");
            }
            reply["taskAuthority"]["importRestored"] = true;
        }
        return reply;
    }

    void Transition(bool loaded, std::uint32_t event)
    {
        // Invalidate on entry, before waiting for a prior notification or policy work.
        auto prior = world_.load();
        std::uint64_t inactive;
        do {
            inactive = (Epoch(prior) + 1) << 1;
        } while (!world_.compare_exchange_weak(prior, inactive));

        std::scoped_lock lock(transitionMutex_);
        if (world_.load() != inactive) {
            return;
        }
        if constexpr (requires { Policy::OnTransition(inactive >> 1, loaded, event); }) {
            Policy::OnTransition(inactive >> 1, loaded, event);
        }
        if (loaded) {
            // A later notification can have invalidated this epoch during the policy call.
            world_.compare_exchange_strong(inactive, inactive | active);
        }
    }

    void Register()
    {
        if (registrationAttempted_) {
            return;
        }
        registrationAttempted_ = true;
        try {
            auto* host = SkyrimAutotest::CompatibleHost();
            if (!host) {
                OutputDebugStringA("Autotest snapshot: incompatible or missing DevBench host.\n");
                return;
            }
            taskThread_.Begin(tasks_);
            if (!host->RegisterToolExtension("inspect", Policy::kind, Policy::descriptor, Handle, this)) {
                OutputDebugStringA("Autotest snapshot: DevBench rejected inspect registration.\n");
            }
        } catch (...) {
            OutputDebugStringA("Autotest snapshot: DevBench inspect registration failed.\n");
        }
    }

    const SKSE::TaskInterface* tasks_;
    SKSETaskThread taskThread_;
    bool registrationAttempted_ = false;
    bool allowInitialVR_ = false;
    std::atomic<std::uint64_t> world_{0};
    std::atomic<std::uint32_t> initialCell_{0};
    std::mutex transitionMutex_;
    std::uint64_t sequence_ = 0;
    std::mutex pendingMutex_;
    std::weak_ptr<Request> pending_;
};
}
