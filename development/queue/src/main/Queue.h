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

struct Observation {
    bool complete=false;
    Tick at=0;
    // Keep the complete inventory, including unrelated processes, for the
    // dashboard. Scheduling uses the conflicts for the requested operation.
    Json rows=Json::array();
    bool fresh(Tick tick) const;
    // Physical reservations are broker-private. Never accept them from a client.
    Json resources=Json::object();

};

class Provider {
public:
    virtual ~Provider()=default;
    virtual Observation scan()=0;
    virtual void validateTarget(const Json& spec)=0;
    // No affirmative isolation proof means no simultaneous manager grants.
    virtual Json resources(const Json&) { return Json::object(); }
    // Return only verified, bound process evidence. Never pass credentials.
    virtual Json proof(const Json& spec,const Json& binding)=0;
    virtual Json prove(const Json& ticket,const Json& binding,const std::vector<Json>&) {
        return proof(ticket.at("spec"),binding);
    }
};

class Scheduler {
public:
    Scheduler(const std::filesystem::path& db,Provider& source,std::function<Tick()> clock=now);
    ~Scheduler();
    Scheduler(const Scheduler&)=delete;
    Scheduler& operator=(const Scheduler&)=delete;
    std::string dispatch(const launch::Peer& peer,std::string_view input);
    Json call(const launch::Peer& peer,const Json& input);
    // Broker-local input only. No IPC command accepts process observations.
    bool recordVortex(const Observation& sample);
private:
    struct Store;
    std::unique_ptr<Store> db_;
    Provider& source_;
    std::function<Tick()> clock_;
    Json change(const launch::Peer& peer,const Json& command);
};
} // namespace queue
