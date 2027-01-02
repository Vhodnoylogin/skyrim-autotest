#pragma once
#include "Queue.h"

namespace queue {
std::string contents(const std::filesystem::path& path);
Targets targets(const Json& config);
bool samePath(const std::filesystem::path& left,const std::filesystem::path& right);
namespace resources {
using Tickets=std::vector<Json>;
std::string access(const Json& spec);
Json declaration(const Json& spec,const Targets& registry);
Json conflict(const Json& ticket,const Tickets& pending);
const Json* nextContender(const Json& donor,const Tickets& pending);
}
} // namespace queue
