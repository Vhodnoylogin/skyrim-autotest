#pragma once
#include <autotest/Execution.h>

namespace autotest::adapters {

// Keep the host's C callback and response lifetime out of the game adapter.
// The caller owns Execution for the full registration lifetime.
struct DevBenchEndpoint final {
    using Write = void (*)(void*,const char*);

    static void receive(void* context,const char* input,void* sink,Write write) noexcept {
        if(!write) return;
        std::string output;
        try {
            if (context && input) {
                std::size_t length=0;
                while(length<=maxInput && input[length]) ++length;
                output=static_cast<Execution*>(context)->exchange({input,length});
            }
        } catch (...) { /* The output fallback uses no allocation. */ }
        // The host owns the sink. A failure while consuming a response cannot
        // establish how much the host accepted. Never call the writer twice.
        try {
            write(sink,output.empty()
                       ? R"({"protocol":"autotest-actions/1","ok":false,"error":"actionTransportError"})"
                       : output.c_str());
        } catch (...) { /* No exceptions cross the host ABI. Retrieve by ID. */ }
    }

    template<typename Host>
    static bool attach(Host& host,Execution& execution) {
        const Json descriptor{
            {"description",std::string("Autotest ")+version+" typed scenarios, individual actions and receipts"},
            {"readOnly",false},{"inputSchema",schema()}};
        return host.RegisterTool("autotest",descriptor.dump().c_str(),receive,&execution);
    }
};
} // namespace autotest::adapters
