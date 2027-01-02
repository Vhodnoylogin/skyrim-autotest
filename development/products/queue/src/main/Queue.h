#pragma once
#include <LocalChannel.h>
#include <nlohmann/json.hpp>
#include <memory>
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
    // Empty means no associated processes. Unknown or unsupported active
    // providers are blockers, including an unbound manager or Vortex.
    Json rows=Json::array();
    bool fresh(Tick tick) const;
};

class Provider {
public:
    virtual ~Provider()=default;
    virtual Observation scan()=0;
    virtual void validateTarget(const Json& spec)=0;
    // Return only verified, bound process evidence. Never pass credentials.
    virtual Json proof(const Json& spec,const Json& binding)=0;
};

class Scheduler {
public:
    Scheduler(const std::filesystem::path& db,Provider& source,std::function<Tick()> clock=now);
    ~Scheduler();
    Scheduler(const Scheduler&)=delete;
    Scheduler& operator=(const Scheduler&)=delete;
    std::string dispatch(const launch::Peer& peer,std::string_view input);
    Json call(const launch::Peer& peer,const Json& input);
private:
    struct Store;
    std::unique_ptr<Store> db_;
    Provider& source_;
    std::function<Tick()> clock_;
    Json change(const launch::Peer& peer,const Json& command);
};
} // namespace queue
