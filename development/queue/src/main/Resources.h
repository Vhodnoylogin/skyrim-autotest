#pragma once
#include "Queue.h"
#include <vector>

namespace queue::resources {
using Tickets=std::vector<Json>;
std::string access(const Json& spec);
bool background(const Json& spec);
void validate(const Json& spec);
// An empty result means no overlap. Compare client-independent resource IDs.
std::string overlap(const Json& first,const Json& otherTicket,bool requireIsolation);
Json relevant(const Json& ticket,const Observation& snapshot,const Tickets& pending);
Json conflict(const Json& ticket,const Tickets& pending,const Observation& snapshot,Tick now);
const Json* nextContender(const Json& donor,const Tickets& pending);
} // namespace queue::resources
