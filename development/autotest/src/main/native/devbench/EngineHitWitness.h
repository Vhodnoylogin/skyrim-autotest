#pragma once

#include <SKSE/SKSE.h>

namespace dvb {
class ToolRegistry;
namespace EngineHitWitness {
void Register(ToolRegistry& registry);
void OnMessage(SKSE::MessagingInterface::Message* message);
}
}
