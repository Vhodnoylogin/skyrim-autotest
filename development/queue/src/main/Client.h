#pragma once
#include "Queue.h"
#include "Upgrade.h"

namespace queue {
Json local(Json request);
Json publicCall(const std::string& op);
Json ticketCredentials(const Path& file);
std::string newTicket(const Path& file);
int dashboard();
} // namespace queue
