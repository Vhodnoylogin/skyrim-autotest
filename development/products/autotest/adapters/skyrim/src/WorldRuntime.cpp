#include "WorldRuntime.h"
#include "SkyrimGame.h"
#include "DevBenchHost.h"
#include <spdlog/sinks/basic_file_sink.h>
#include <chrono>
#include <cstring>
#include <format>
#include <future>
#include <memory>
#include <windows.h>

namespace observer::world {
using Clock = std::chrono::steady_clock;
std::string session;
std::atomic<std::uint64_t> generation{0};
std::atomic<bool> loading{true};

std::int64_t Now() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}

namespace {
std::atomic<int> pending{0};
DevBenchAPI::IDevBenchInterface001* api = nullptr;

json Error(std::string reason, std::string outcome = "rejected") {
    return {{"schemaVersion",1}, {"ok",false}, {"sessionId",session}, {"loadGeneration",generation.load()},
            {"error",std::move(reason)}, {"outcome",std::move(outcome)}};
}

void Emit(json event) {
    if (!api) return;
    event.update({{"schemaVersion",1}, {"sessionId",session}, {"loadGeneration",generation.load()},
                  {"loading",loading.load()}, {"producerMonotonicNs",Now()}});
    api->EmitEvent("world_observer.lifecycle", event.dump().c_str());
}

bool InitialWorldReadable() {
    const auto ui = RE::UI::GetSingleton();
    const auto player = RE::PlayerCharacter::GetSingleton();
    const auto cell = player ? player->GetParentCell() : nullptr;
    if (!ui || !player || !cell) return false;
    const auto scene = StartScene(player, cell);
    const bool blocked = ui->IsMenuOpen("Main Menu") || ui->IsMenuOpen("Loading Menu") ||
                         ui->IsMenuOpen("RaceSex Menu") || ui->IsMenuOpen("CalibrationOptionMenu") ||
                         ui->IsMenuOpen("MessageBoxMenu") || ui->IsMenuOpen("Fader Menu");
    return observer::InitialWorldReadable(generation.load(), loading.load(),
        scene.player3D, cell->IsAttached(), scene.playroom, ui->GameIsPaused(), blocked);
}

struct Job {
    Gate gate;
    std::promise<json> promise;
    Query request;
    std::uint64_t gen;

    Job(Query query, std::uint64_t epoch)
        : gate(Now() + std::int64_t(query.timeoutMs) * 1000000, epoch),
          request(std::move(query)), gen(epoch) {}

    json Read() {
        // An alternate start may never send NewGame. Only the first task in a
        // readable world can establish epoch one. Never recover a failed load.
        if (gen == 0) {
            if (!TryInitialWorld(gate.Deadline()))
                return Error("Initial world is not readable or expired", "read_failed");
            gen = generation.load();
        }
        auto value = Snapshot(request, gen, gate.Deadline());
        if (!gate.Current(generation.load(), loading.load()))
            return Error("World changed during observation", "read_interrupted");
        if (Now() >= gate.Deadline())
            return Error("Read completed after deadline", "read_finished_after_deadline");
        return value;
    }

    void Run() {
        if (!gate.Begin(Now(), generation.load(), gen != 0 && loading.load())) {
            promise.set_value(Error("Queued observation expired or load generation changed", "abandoned_before_start"));
            return;
        }
        try {
            promise.set_value(Read());
        } catch (const std::exception& e) {
            promise.set_value(Error(e.what(), "read_failed"));
        } catch (...) {
            promise.set_value(Error("Native observation failed", "read_failed"));
        }
        gate.Finish();
    }
};

json Observe(Query request) {
    const auto epoch = generation.load();
    if (loading.load() && epoch != 0) return Error("World loading or not yet initialized");
    auto* tasks = SKSE::GetTaskInterface();
    if (!tasks) return Error("SKSE tasks unavailable");
    if (pending.fetch_add(1) >= 4) {
        --pending;
        return Error("Observer task capacity exceeded");
    }
    struct Reservation {
        bool transferred = false;
        ~Reservation() { if (!transferred) --pending; }
    } reservation;
    auto job = std::make_shared<Job>(std::move(request), epoch);
    auto future = job->promise.get_future();
    tasks->AddTask([job] {
        struct Finally { ~Finally() { --pending; } } release;
        job->Run();
    });
    reservation.transferred = true;
    const Clock::time_point deadline(
        std::chrono::duration_cast<Clock::duration>(std::chrono::nanoseconds(job->gate.Deadline())));
    if (future.wait_until(deadline) == std::future_status::ready)
        return future.get();
    const bool canceled = job->gate.Cancel();
    return Error("Observation deadline elapsed", canceled ? "abandoned_before_start" : "read_started_result_unavailable");
}

json Dispatch(const char* text) {
    if (!text || strnlen_s(text, 16385) > 16384) return Error("Request exceeds 16KiB");
    const auto args = json::parse(text);
    auto request = ParseQuery(args);
    if (args.value("action", std::string("snapshot")) == "capabilities") return Capabilities();
    return Observe(std::move(request));
}

void Handle(void*, const char* text, void* sink, DevBenchAPI::WriteFn write) {
    std::string output;
    try {
        output = Serialize(Dispatch(text));
        if (output.size() > 1024 * 1024) output = Error("Observation exceeds 1MiB response bound").dump();
    } catch (const std::exception& e) {
        output = Serialize(Error(e.what()));
    } catch (...) {
        output = Error("Observer request failed").dump();
    }
    write(sink, output.c_str());
}

void Connect() {
    auto* host = SkyrimAutotest::CompatibleHost();
    if (!host) {
        spdlog::warn("DevBench 1.44.0 or later is required");
        return;
    }
    const json descriptor{{"description","Read selected world reference/node state in one bounded main-thread task"},
                          {"readOnly",true}, {"inputSchema",InputSchema(Target)}, {"capabilities",Capabilities()}};
    if (!host->RegisterToolExtension("inspect", "world_observer", descriptor.dump().c_str(), Handle, nullptr)) {
        spdlog::error("DevBench rejected world reader registration");
        return;
    }
    api = host;
    spdlog::info("Registered inspect world_observer, host build {}", api->GetBuildNumber());
}

void OnMessage(SKSE::MessagingInterface::Message* m) {
    using Message = SKSE::MessagingInterface;
    if (!m) return;
    if (m->type == Message::kPostLoad || m->type == Message::kPostPostLoad) {
        Prepare(m->type);
        if (m->type == Message::kPostPostLoad) {
            Connect();
            RegisterActions();
        }
        return;
    }
    const bool post = m->type == Message::kPostLoadGame;
    if (!post && m->type != Message::kPreLoadGame && m->type != Message::kNewGame) return;
    if (!post) {
        loading.store(true);
        ++generation;
    }
    // SKSE encodes load success in the pointer value. A failed load remains blocked.
    if (post) loading.store(m->data == nullptr);
    if (m->type == Message::kNewGame) loading.store(false);
    WorldChanged(m->type, false);
    json event{{"skseMessage", m->type}};
    if (post) event["loadSucceeded"] = m->data != nullptr;
    Emit(std::move(event));
}
}

bool TryInitialWorld(std::int64_t deadline) {
    if (!InitialWorldReadable() || Now()>=deadline || !loading.load()) return false;
    std::uint64_t initial=0;
    if (!generation.compare_exchange_strong(initial,1)) return false;
    loading.store(false);
    WorldChanged(0,true);
    Emit({{"event","initialWorldObserved"},{"basis","loaded_player3d_attached_cell_no_startup_menu"}});
    return true;
}

bool Load(const SKSE::LoadInterface* skse) {
    SKSE::Init(skse);
    session = std::format("{}-{}", GetCurrentProcessId(), Now());
    if (auto dir = SKSE::log::log_directory()) {
        *dir /= "SkyrimWorldObserver.log";
        auto log = std::make_shared<spdlog::logger>("world_observer",
            std::make_shared<spdlog::sinks::basic_file_sink_mt>(dir->string(), true));
        spdlog::set_default_logger(log);
        spdlog::flush_on(spdlog::level::info);
    }
    auto* messaging = SKSE::GetMessagingInterface();
    if (!messaging || !messaging->RegisterListener(OnMessage)) return false;
    spdlog::info("World observer {} loaded, session {}", Version, session);
    return true;
}
}
