#pragma once
#include "Manager.h"

namespace queue {
std::string contents(const std::filesystem::path& path);
std::vector<Target> targets(const Json& config);
bool registeredRuntime(const std::vector<Target>& targets,const std::filesystem::path& image);
void verifyFocus(const Json& spec,const Json& rows,const Json& pair,unsigned foreground);

void annotateVortex(Json& rows,const std::vector<Target>& targets);

class WindowsHost final : public Provider {
public:
    explicit WindowsHost(std::vector<Target> allowed):targets_(std::move(allowed)) {}
    Observation scan() override;
    Observation observeVortex() const;
    void validateTarget(const Json& spec) override;
    Json resources(const Json& spec) override;
    Json proof(const Json& spec,const Json& binding) override;
    Json prove(const Json& ticket,const Json& binding,const std::vector<Json>& pending) override;
private:
    Observation inventory(bool detailed,const std::string& own={});
    const Target& select(const Json& spec) const;
    std::vector<Target> targets_;
};
} // namespace queue
