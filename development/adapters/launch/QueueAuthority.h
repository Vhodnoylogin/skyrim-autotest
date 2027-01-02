#pragma once
#include <autotest/Execution.h>
#include <LocalChannel.h>

namespace autotest::adapters {
static_assert(maxInput + 1024 <= launch::requestLimit, "Allow for the Queue permit envelope");
// The game has no manager token, owner key, database or configuration paths.
class QueueAuthority final : public Authority {
public:
    using Connection = std::string (*)(std::string_view, Deadline);
    explicit QueueAuthority(Connection call = [](std::string_view data, Deadline end) {
        return launch::exchange(launch::productionChannel(),launch::installedServer(),data,end);
    }) : call_(call) {}
    std::string deny(const Epoch& epoch,const Json& command,std::size_t index,bool modifies,Deadline end) override {
        try {
            if (nonce_.empty()) nonce_=launch::randomId();
            const auto self = launch::self();
            const Json query{{"protocol",launch::protocol},{"version",launch::version},{"op","authorize"},
                {"run",command.at("run")},{"session",epoch.session},{"generation",epoch.generation},
                {"nonce",nonce_},{"commandId",command.at("id")},{"index",index},{"modifies",modifies},
                {"digest",launch::sha256(command.dump())}};
            const auto wire=call_(query.dump(),end);
            const auto response=Json::parse(wire);
            if (response.at("protocol")!=launch::protocol || response.at("version")!=launch::version)
                return "queueVersionMismatch";
            if (response.at("ok")!=true) return response.value("error",std::string("queueRefused"));
            const auto& permit=response.at("permit");
            if (permit.at("request")!=query || permit.at("pid")!=self.pid ||
                permit.at("creationTimeText")!=self.birth || !permit.at("launchKey").is_string())
                return "unboundPermission";
            const auto key=permit.at("launchKey").get<std::string>();
            if (key.empty() || (!launch_.empty() && key!=launch_)) return "changedLaunch";
            launch_=key;
            return {};
        } catch (...) { return "queueUnavailable"; }
    }
private:
    Connection call_;
    std::string nonce_;
    std::string launch_;
};
}  // namespace autotest::adapters
