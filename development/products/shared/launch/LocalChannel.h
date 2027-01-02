#pragma once
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>
#include <string_view>

namespace launch {
inline constexpr char protocol[]="launch-queue/1";
inline constexpr char version[]="0.8.0";
inline constexpr std::size_t requestLimit=65536, responseLimit=262144;
using End = std::chrono::steady_clock::time_point;

struct Peer {
    std::uint32_t pid;
    std::string birth;
    std::filesystem::path image;
    bool operator==(const Peer&) const = default;
};
Peer identity(std::uint32_t pid);
Peer self();
std::string utf8(std::wstring_view text);
std::wstring wide(std::string_view text);
std::string randomId();
std::string sha256(std::string_view data);
std::wstring productionChannel();
std::filesystem::path installedServer();

// Message-only local transport. A request is written once, even if the reply
// disappears. Callers reconcile using their original ticket or command id.
std::string exchange(const std::wstring& endpoint, const std::filesystem::path& expectedServer,
                     std::string_view request, End deadline);

using Handler = std::function<std::string(const Peer&,std::string_view)>;
void serve(const std::wstring& endpoint, const Handler& respond,
           const std::function<bool()>& stop);
}
