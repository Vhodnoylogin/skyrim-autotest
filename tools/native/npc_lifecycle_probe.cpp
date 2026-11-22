// Offline production-helper regression; compile with the host's pinned SDK.
// No engine functions, real messaging dispatch, DLL loading or game required.
#include "../../native/devbench/NPCPersistence.h"
#include <cstdint>
#include <limits>

int main() {
    using namespace dvb::NPCPersistence::detail;
    using Messaging=SKSE::MessagingInterface;
    std::uint64_t generation=1;
    bool loading=true;
    Messaging::Message message{};
    if(ApplyLifecycle(nullptr,generation,loading)!=LifecycleChange::none || generation!=1 || !loading) return 1;
    message.type=Messaging::kPostLoadGame;
    message.data=reinterpret_cast<void*>(std::uintptr_t(1));
    message.dataLen=1;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::loaded || generation!=1 || loading) return 2;
    message.type=Messaging::kPreLoadGame;
    message.data=nullptr;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::beginLoad || generation!=2 || !loading) return 3;
    message.type=Messaging::kPostLoadGame;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::failedLoad || generation!=3 || !loading) return 4;
    message.type=Messaging::kDataLoaded;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::none || generation!=3 || !loading) return 5;
    message.type=Messaging::kPostLoadGame;
    message.data=reinterpret_cast<void*>(std::uintptr_t(1));
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::loaded || generation!=3 || loading) return 6;
    message.data=nullptr;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::failedLoad || generation!=4 || !loading) return 7;
    message.type=Messaging::kNewGame;
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::newGame || generation!=5 || loading) return 8;
    message.type=Messaging::kPostLoadGame;
    message.data=nullptr;
    // dataLen does not turn null data into a successful bool pointer.
    message.dataLen=sizeof(bool);
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::failedLoad || generation!=6 || !loading) return 9;
    generation=std::numeric_limits<std::uint64_t>::max();
    message.data=reinterpret_cast<void*>(std::uintptr_t(1));
    if(ApplyLifecycle(&message,generation,loading)!=LifecycleChange::failedLoad || !loading ||
       generation!=std::numeric_limits<std::uint64_t>::max()) return 10;
    return 0;
}
