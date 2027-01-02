#pragma once
#include "Game.h"
#include <deque>
#include <map>
#include <vector>

namespace autotest {
// These are observed on-screen occurrences. An identical message still
// present on the next poll is not a new notification. Preserve multiplicity.
class NotificationHistory {
public:
    Json observe(const Epoch& epoch,const std::vector<std::string>& shown,std::int64_t now) {
        if (epoch_!=epoch) {
            epoch_=epoch;
            previous_.clear();
            records_.clear();
            last_=0;
        }
        std::map<std::string,unsigned> counts;
        for (const auto& message:shown) {
            if (++counts[message]<=previous_[message]) continue;
            records_.push_back({{"id",std::to_string(++last_)},{"text",message},{"observedNs",now}});
            if (records_.size()>64) records_.pop_front();
        }
        previous_=std::move(counts);
        return {{"shown",shown},{"history",records_},{"evicted",last_>records_.size()},{"sampled",true}};
    }
private:
    Epoch epoch_{};
    std::map<std::string,unsigned> previous_;
    std::deque<Json> records_;
    std::uint64_t last_=0;
};
}
