#pragma once
#include "Game.h"

namespace autotest {
// Game adapters keep opaque identities and snapshots here. A command may
// consume only the last matching observation, and only in the same epoch.
// All calls are serialized by the game thread.
class Observation {
public:
    std::string record(std::string_view kind,const Epoch& epoch,Json identity,Deadline now) {
        identity_=std::move(identity);
        epoch_=epoch;
        expires_=now+std::chrono::seconds(30);
        token_=std::string(kind)+"-"+std::to_string(++sequence_);
        return token_;
    }
    bool consume(const std::string& token,const Epoch& epoch,const Json& identity,Deadline now) {
        const bool matches=!token_.empty() && token_==token && epoch_==epoch &&
                           now<expires_ && identity==identity_;
        if (token==token_ || now>=expires_ || epoch_!=epoch || identity!=identity_) reset();
        return matches;
    }
    void reset() { token_.clear(); identity_=nullptr; }
private:
    std::uint64_t sequence_=0;
    Epoch epoch_{};
    Json identity_;
    std::string token_;
    Deadline expires_{};
};
}
