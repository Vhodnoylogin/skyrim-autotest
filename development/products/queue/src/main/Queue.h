#pragma once
#include <LocalChannel.h>
#include <nlohmann/json.hpp>
#include <memory>
#include <vector>
#include <stdexcept>

namespace queue {
using Json=nlohmann::json;
using Tick=std::uint64_t; // Windows FILETIME ticks, always strings across IPC.
constexpr Tick second=10'000'000;
constexpr Tick lifetime=120*second;

struct Refusal:std::runtime_error { using runtime_error::runtime_error; };
void require(bool ok,const char* reason);
void fields(const Json& object,std::initializer_list<std::string_view> names);
std::string field(const Json& row,std::string_view name,std::size_t limit=128);
std::string key(const Json& row,std::string_view name,std::size_t length=32);
std::uint64_t decimal(const Json& row,std::string_view name);
std::uint32_t number(const Json& row,std::string_view name);
Json parse(std::string_view text);
Json identity(const launch::Peer& peer);
Tick now();

struct Target {
    std::string id,edition,provider,resource;
    std::filesystem::path manager;
};
using Targets=std::vector<Target>;
using PeerLookup=std::function<launch::Peer(std::uint32_t)>;
class Scheduler {
public:
    Scheduler(const std::filesystem::path& db,Targets targets,std::function<Tick()> clock=now,
              PeerLookup identify=launch::identity);
    ~Scheduler();
    Scheduler(const Scheduler&)=delete;
    Scheduler& operator=(const Scheduler&)=delete;
    std::string dispatch(const launch::Peer& peer,std::string_view input);
    Json call(const launch::Peer& peer,const Json& input);
    void maintain();
private:
    struct Store;
    std::unique_ptr<Store> db_;
    Targets targets_;
    std::function<Tick()> clock_;
    PeerLookup identify_;
    Json change(const launch::Peer& peer,const Json& command);
    Json bridge(const launch::Peer& peer,const Json& command,Tick tick);
};
} // namespace queue
