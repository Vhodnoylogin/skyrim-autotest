#pragma once
#include "Manager.h"

namespace queue {
std::string contents(const std::filesystem::path& path);
std::vector<Target> targets(const Json& config);

class WindowsHost final : public Provider {
public:
    explicit WindowsHost(std::vector<Target> allowed):targets_(std::move(allowed)) {}
    Observation scan() override;
    void validateTarget(const Json& spec) override;
    Json proof(const Json& spec,const Json& binding) override;
private:
    const Target& select(const Json& spec) const;
    std::vector<Target> targets_;
};
} // namespace queue
