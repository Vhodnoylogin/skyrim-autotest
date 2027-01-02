#pragma once
#include <autotest/Game.h>

namespace observer::world {
class SkyrimGame final : public autotest::Game {
public:
    autotest::Epoch epoch() const override;
    autotest::Json identity() const override;
    std::string unavailable(autotest::Action action) const override;
    void check(autotest::Action action,const autotest::Json& args) const override;
    autotest::Sample perform(autotest::Action action,autotest::Json args,
                              autotest::Epoch expected,autotest::Deadline end) override;
};
void RegisterActions();
}  // namespace observer::world
