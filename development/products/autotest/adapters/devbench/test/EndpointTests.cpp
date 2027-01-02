#include "DevBenchEndpoint.h"
#include <iostream>
#include <stdexcept>

namespace {
using namespace autotest;
using adapters::DevBenchEndpoint;
int checks=0;
void check(bool ok, int line) {
    if(!ok) throw std::runtime_error("assertion "+std::to_string(line));
    ++checks;
}
#define CHECK(x) check((x),__LINE__)
struct TestGame final : Game {
    int items=0;
    Epoch epoch() const override {return {"provider", 5};}
    Json identity() const override {return {{"game","Neutral"}};}
    std::string unavailable(Action a) const override {return a==Action::add?"":"unsupported";}
    void check(Action,const Json&) const override {}
    Sample perform(Action,Json args,Epoch,Deadline) override {
        const auto quantity=args.at("quantity").get<int>();
        const auto before=items;
        items+=quantity;
        return {Json{{"before",before},{"count",items},{"added",quantity}},Json{{"sample",1}}};
    }
};
struct Permission final : Authority {
    std::string deny(const Epoch&,const Json&,std::size_t,bool,Deadline) override {return {};}
};
struct Host {
    using Writer=void (*)(void*,const char*);
    using Callback=void (*)(void*,const char*,void*,Writer);
    Callback callback=nullptr;
    void* context=nullptr;
    Json descriptor;
    bool RegisterTool(const char* name,const char* desc,Callback fn,void* owner) {
        CHECK(std::string_view(name)=="autotest");
        bool first=!callback;
        callback=fn;
        context=owner;
        descriptor=Json::parse(desc);
        return first;
    }
};
struct Delivery {
    Json response;
    int calls=0;
    bool disconnect=false;
    static void take(void* sink,const char* value) {
        auto& result=*static_cast<Delivery*>(sink);
        ++result.calls;
        if(result.disconnect) throw std::runtime_error("lost response");
        result.response=Json::parse(value);
    }
};
void test() {
    TestGame game;
    Permission permission;
    Execution runtime(game,permission);
    Host api;
    CHECK(DevBenchEndpoint::attach(api,runtime));
    CHECK(!DevBenchEndpoint::attach(api,runtime));
    CHECK(api.context==&runtime && api.descriptor.at("inputSchema")==schema());
    CHECK(api.descriptor.at("readOnly")==false);
    const auto call=[&](const char* payload,bool lost=false) {
        Delivery sink;
        sink.disconnect=lost;
        api.callback(api.context,payload,&sink,Delivery::take);
        CHECK(sink.calls==1);
        return sink.response;
    };
    CHECK(call(nullptr)["error"]=="actionTransportError");
    CHECK(call("")["error"]=="requestSize");
    CHECK(call(std::string(maxInput+7,'a').c_str())["error"]=="requestSize");
    CHECK(call("{")["error"]=="invalidJson");
    CHECK(call(R"({"protocol":"autotest-actions/1","operation":"catalog"})")["game"]["game"]=="Neutral");
    auto command=R"({"protocol":"autotest-actions/1","operation":"agent","id":"a","session":"provider","generation":5,"run":"r","steps":[{"action":"inventory.add","args":{"item":"fruit","quantity":3}}]})";
    CHECK(call(command,true).is_null() && game.items==3);
    auto receipt=call(R"({"protocol":"autotest-actions/1","operation":"receipt","id":"a","session":"provider","run":"r","detail":"raw"})");
    CHECK(receipt["ok"]==true && receipt["results"][0]["raw"]["sample"]==1);
    CHECK(call(command)["results"][0]["value"]["count"]==3 && game.items==3);
    api.callback(api.context,command,nullptr,nullptr);
    CHECK(game.items==3);
}
} // namespace
int main() {
    try {test();std::cout<<checks<<" DevBench adapter assertions passed\n";}
    catch (const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
