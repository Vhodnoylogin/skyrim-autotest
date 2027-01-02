#pragma once
#include "Game.h"
#include <map>
#include <mutex>
#include <deque>

namespace autotest {
inline constexpr char protocol[] = "autotest-actions/1";
inline constexpr char version[] = "0.10.0";
// Reserve space for the caller's envelope when a transport countersigns a command.
inline constexpr std::size_t maxInput = 60 * 1024;
inline constexpr std::size_t maxOutput = 1024 * 1024;

Json parse(std::string_view input);
Json schema();

class Execution {
public:
    Execution(Game& game, Authority& authority) : game_(game), authority_(authority) {}
    Json request(const Json& input);
    std::string exchange(std::string_view wire);
private:
    Json catalogue() const;
    Json execute(const Json& input, Deadline start);
    struct Receipt { std::string request; Json result; };
    // Keep tombstones for the entire process, even after bulky results expire.
    std::map<std::string, Receipt, std::less<>> history_;
    std::deque<std::string> recent_;
    Game& game_;
    Authority& authority_;
    std::mutex mutex_;
};
}  // namespace autotest
