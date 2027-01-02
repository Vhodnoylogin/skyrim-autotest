#pragma once
#include <compare>
#include <cstdint>
#include <filesystem>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace autotest::cosave {
using Id = std::uint32_t;
using Size = std::uint64_t;
struct Error final : std::runtime_error {
    Size offset;
    Error(const char* reason, Size at) : std::runtime_error(reason), offset(at) {}
};
struct Key {
    Id type, version;
    auto operator<=>(const Key&) const = default;
};
struct Counts {
    Size blocks{}, records{}, payload{};
    Size headers() const { return 12 * (blocks + records); }
    Size bytes() const { return headers() + payload; }
};
struct Plugin {
    Counts totals;
    std::map<Key, Counts> groups;
};
struct Inventory {
    Id format{}, skse{}, runtime{};
    Size size{};
    std::string sha256;
    Counts totals;
    std::map<Id, Plugin> plugins;
};
struct Change {
    Id id;
    Counts before, after;
    struct Group { Key key; Counts before, after; };
    std::vector<Group> groups;
};
// Call on a worker with a finished copy. No game state, payloads or callbacks.
Inventory inspect(const std::filesystem::path& path);
// Structural deltas only. Equal sizes do not imply equal contents.
std::vector<Change> compare(const Inventory& before, const Inventory& after);
}
