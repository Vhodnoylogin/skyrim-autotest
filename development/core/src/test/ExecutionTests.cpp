#include <autotest/Execution.h>
#include <autotest/Observation.h>
#include <autotest/Range.h>
#include <autotest/NotificationHistory.h>
#include <atomic>
#include <iostream>
#include <future>
#include <thread>

using namespace autotest;
namespace {
int tests = 0;
void check(bool ok, int line) {
    if (!ok) throw std::runtime_error("failed assertion at line " + std::to_string(line));
    ++tests;
}
#define CHECK(x) check((x),__LINE__)
class Sandbox final : public Game {
public:
    int items=0, calls=0;
    Epoch state{"test-session",42};
    bool change=false, explode=false, invalid=false, hang=false;
    std::atomic<bool> entered{false},resume{false};
    Epoch epoch() const override { return state; }
    Json identity() const override { return {{"name","Paper world"},{"distanceUnit","tile"}}; }
    std::string unavailable(Action a) const override {
        return a==Action::node ? "missingSkeleton" : "";
    }
    void check(Action, const Json& args) const override {
        if (args.contains("item") && args.at("item") != "apple") throw std::invalid_argument("unknownItem");
    }
    Sample perform(Action a,Json args,Epoch e,Deadline until) override {
        ++calls;
        if (until <= Clock::now() || e!=state) return Sample::failed("stale");
        if (hang) {
            entered=true;
            while (!resume && Clock::now()<until) std::this_thread::yield();
        }
        if (a==Action::add) items += args.at("quantity").get<int>();
        if (change) ++state.generation;
        if (explode) throw std::runtime_error("transport error");
        if (invalid) return {Json{{"bad",std::numeric_limits<double>::infinity()}},nullptr};
        Json out{{"count",items},{"ready",true},{"cell",{{"name","Home"}}}};
        if(a==Action::add) {
            out["added"]=args.at("quantity");
            out["before"]=items-args.at("quantity").get<int>();
        }
        return {out,Json{{"trace",calls}}};
    }
};

class Permission final : public Authority {
public:
    bool allow=true;
    bool delay=false;
    std::string deny(const Epoch&,const Json& command,std::size_t index,bool,Deadline end) override {
        if(delay) std::this_thread::sleep_until(end+std::chrono::milliseconds(1));
        return allow && command.at("run")=="test" && index<command.at("steps").size() ? "" : "noOwner";
    }
};

Json step(std::string name, Json args=Json::object()) { return {{"action",name},{"args",args}}; }
Json command(std::string id,std::initializer_list<Json> steps,std::string op="script") {
    return {{"protocol",protocol},{"operation",op},{"id",id},{"session","test-session"},
            {"generation",42},{"run","test"},{"steps",std::vector<Json>(steps)}};
}
void run() {
    const Range ratio{-1,1,0.1f},choice{0,9,1};
    CHECK(ratio.accepts(0.3) && ratio.accepts(-1) && ratio.accepts(1));
    CHECK(!ratio.accepts(0.02) && !ratio.accepts(-1.01));
    CHECK(choice.accepts(8) && !choice.accepts(7.5) && !choice.accepts(10));
    CHECK(!choice.accepts(std::numeric_limits<double>::quiet_NaN()));
    CHECK((!Range{0,1,0}.valid() && !Range{1,0,0.1}.valid()));
    Observation observation;
    auto t=Clock::now();
    const Epoch expected{"test",2};
    NotificationHistory messages;
    auto sample=messages.observe(expected,{"First","First"},1);
    CHECK(sample["history"].size()==2 && sample["history"][0]["id"]!=sample["history"][1]["id"]);
    CHECK(messages.observe(expected,{"First"},2)["history"].size()==2);
    CHECK(messages.observe(expected,{},3)["history"].size()==2);
    CHECK(messages.observe(expected,{"First"},4)["history"].size()==3);
    for(int n=0;n<70;++n) sample=messages.observe(expected,{std::to_string(n)},5+n);
    CHECK(sample["evicted"]==true && sample["history"].size()==64 && sample["history"][0]["text"]=="6");
    sample["queued"]=0;
    CHECK(resultMatches(Action::notifications,{},sample));
    CHECK(messages.observe({"test",3},{"New"},99)["history"].size()==1);
    const auto id=observation.record("dialog",expected,{{"button","yes"}},t);
    CHECK(!observation.consume(id,expected,{{"button","no"}},t));
    CHECK(!observation.consume(id,expected,{{"button","yes"}},t));
    auto stamp=observation.record("dialog",expected,7,t);
    CHECK(!observation.consume(stamp,{"test",3},7,t));
    stamp=observation.record("dialog",expected,7,t);
    CHECK(!observation.consume(stamp,expected,7,t+std::chrono::seconds(30)));
    auto replacement=observation.record("dialog",expected,7,t);
    CHECK(!observation.consume(stamp,expected,7,t));
    CHECK(observation.consume(replacement,expected,7,t));
    CHECK(!observation.consume(replacement,expected,7,t));
    CHECK(resultMatches(Action::dialog,{},{{"open",false}}));
    CHECK(!resultMatches(Action::dialog,{},{{"open",true}}));
    CHECK(!resultMatches(Action::dialog,{},{{"open",true},{"observation","a"},{"body","?"},{"buttons",{1}}}));
    CHECK(resultMatches(Action::dialog,{},{{"open",true},{"observation","a"},{"body","?"},{"buttons",{"Yes","No"}}}));
    CHECK(!resultMatches(Action::frameworkToggle,{{"open",true}},{{"open",false},{"apiVersion",1}}));
    CHECK(!resultMatches(Action::resetIntro,{},{{"restored",false}}));
    CHECK(resultMatches(Action::listSaves,{},{{"truncated",false},{"saves",Json::array()}}));
    // Menu dispatches report the request alone. They never claim that the
    // next movie or the loaded world has already been observed.
    for (auto a:{Action::selectNew,Action::confirmNew,Action::selectQuit,Action::confirmQuit,
        Action::skipIntro,Action::toMenu,Action::finishEditor,Action::showName,Action::nameEditor,
        Action::leaveDialogue,Action::journal,Action::mcm,Action::dismissTutorial}) {
        CHECK(resultMatches(a,{},{{"dispatched",true}}));
        CHECK(!resultMatches(a,{},{{"dispatched",false}}));
    }
    for(auto a:{Action::selectLoad,Action::loadSave,Action::selectContinue,Action::resumeLatest}) {
        const Json args{{"name","SaveA"}};
        CHECK(resultMatches(a,args,{{"name","SaveA"},{"dispatched",true}}));
        CHECK(!resultMatches(a,args,{{"name","SaveB"},{"dispatched",true}}));
        CHECK(!resultMatches(a,args,{{"name","SaveA"},{"dispatched",false}}));
    }
    const Json selected{{"dispatched",true},{"selectionVerified",true},{"activationRequested",false},
                         {"entry",{{"index",2},{"enabled",true}}}};
    CHECK(resultMatches(Action::choose,{{"index",2}},selected));
    CHECK(!resultMatches(Action::choose,{{"index",1}},selected));
    CHECK(!resultMatches(Action::choose,{{"index",2},{"activate",true}},selected));
    CHECK(!resultMatches(Action::choose,{{"index",2}},{{"dispatched",true}}));
    const Json missingLayer{{"index",0},{"name",nullptr},{"reason","unresolvedMenuName"},{"modal",true},{"movie",false}};
    CHECK(resultMatches(Action::snapshot,{},{{"menus",Json::array()},{"layers",Json::array({missingLayer})},
        {"complete",false},{"paused",true},{"modal",true}}));
    auto valid=[](std::string_view name,const Json& args) {
        try { validate(describe(name),args); return true; } catch(const std::invalid_argument&) { return false; }
    };
    CHECK(valid("menu.showAllSaves",Json::object()) && describe("menu.showAllSaves").modifies);
    CHECK(!valid("menu.showAllSaves",{{"index",0}}));
    CHECK(valid("menu.openLoad",Json::object()));
    CHECK(!valid("menu.openLoad",{{"name","a"}}));
    CHECK(!valid("menu.selectLoad",Json::object()));
    CHECK(valid("menu.selectLoad",{{"name","Test_01"}}));
    CHECK(valid("menu.load",{{"name","Test_01"}}));
    for(auto bad:{"../load","path\\foo","C:bar","test. ","save*","a.","","a\nb"})
        for (auto command:{"menu.selectLoad","menu.selectContinue","menu.continue","menu.load"})
            CHECK(!valid(command,{{"name",bad}}));
    CHECK(valid("ui.dismissTutorial",{{"observation","tutorial-7"}}));
    CHECK(!valid("ui.dismissTutorial",Json::object()));
    CHECK(!valid("ui.dismissTutorial",{{"observation","tutorial-7"},{"name","Journal Menu"}}));
    CHECK(valid("ui.answer",{{"observation","same"},{"index",0}}));
    for (auto i:Json::array({-1,0.1,true,256,"2"})) CHECK(!valid("ui.answer",{{"observation","same"},{"index",i}}));
    CHECK(!valid("ui.frameworkOpen",{{"open",true}}));
    CHECK(valid("ui.frameworkOpen",{{"open",true},{"expected",false}}));
    for(const auto& description:actions()) {
        CHECK(&describe(description.name)==&description);
        CHECK(&describe(description.id)==&description);
        CHECK(!resultSchema(description.id,"test").at("required").empty());
    }
    Sandbox game;
    Permission owner;
    Execution host(game,owner);
    auto send=[&](const Json& msg){return Json::parse(host.exchange(msg.dump()));};
    auto invalid=[&](std::string text){return Json::parse(host.exchange(text)).at("ok")==false;};
    Json cat=send({{"protocol",protocol},{"operation","catalog"}});
    CHECK(cat["ok"]==true && cat["actions"].size()==actions().size());
    const auto input=schema();
    CHECK(input.at("maxBytes")==cat["limits"]["inputBytes"]);
    CHECK(input.at("oneOf").size()==4 && input["oneOf"][0]["maxProperties"]==2);
    CHECK(input["oneOf"][1]["properties"]["generation"]==false);
    CHECK(input["oneOf"][3]["properties"]["steps"]["maxItems"]==1);
    CHECK(input["properties"]["steps"]["items"]["oneOf"].size()==actions().size());
    CHECK(cat["game"]["distanceUnit"]=="tile" && cat["actions"][2]["reason"]=="missingSkeleton");
    CHECK(cat["actions"][5]["args"]["properties"]["quantity"]["maximum"]==100);
    CHECK(cat["actions"][1]["result"]["properties"]["position"]["unit"]=="tile");
    CHECK(cat["actions"][1]["result"]["properties"]["anglesRadians"]["unit"]=="radians");
    CHECK(describe("menu.selectNew").modifies && describe("menu.confirmNew").modifies);
    CHECK(!describe("menu.inspect").modifies);
    CHECK(!resultMatches(Action::selectNew,{},{{"dispatched",false}}));
    CHECK(resultMatches(Action::confirmNew,{},{{"dispatched",true}}));
    Json current={{"state","Main"},{"newSelected",true},{"quitSelected",false},{"continueSelected",false},
                  {"entries",Json::array({{{"text","$NEW"},{"index",1},{"disabled",false}}})}};
    CHECK(resultMatches(Action::mainMenu,{},current));
    current["entries"][0]["disabled"]=0;
    CHECK(!resultMatches(Action::mainMenu,{},current));
    current["entries"]=Json::array();
    CHECK(!resultMatches(Action::mainMenu,{},current));
    Json snapshot={{"menus",Json::array()},{"layers",Json::array()},{"complete",true},{"modal",false},{"paused",false}};
    CHECK(describe("ui.snapshot").id==Action::snapshot);
    CHECK(resultMatches(Action::snapshot,{},snapshot));
    snapshot["menus"]={"HUD Menu","Custom Dialog"};
    CHECK(!resultMatches(Action::snapshot,{},snapshot));
    snapshot["layers"]=Json::array({{{"index",0},{"name","HUD Menu"},{"modal",false},{"movie",true}},
                                   {{"index",1},{"name","Custom Dialog"},{"modal",false},{"movie",true}}});
    CHECK(resultMatches(Action::snapshot,{},snapshot));
    snapshot["menus"].push_back(3);
    CHECK(!resultMatches(Action::snapshot,{},snapshot));
    snapshot["menus"]=Json::array();
    for(int i=0;i<129;++i) snapshot["menus"].push_back("test");
    CHECK(!resultMatches(Action::snapshot,{},snapshot));
    CHECK(!resultMatches(Action::menu,{},{{"open",true}}));
    CHECK(!resultMatches(Action::pose,{},{{"position",{0,0}},{"scale",1},{"anglesRadians",{1,2,3}}}));
    CHECK(resultMatches(Action::pose,{},{{"position",{0,0,0}},{"scale",1},{"anglesRadians",{1,2,3}}}));
    CHECK(!resultMatches(Action::add,{{"quantity",1}},{{"added",1},{"before",4},{"count",6}}));
    CHECK(!resultMatches(Action::count,{},{{"count",UINT64_MAX}}));
    CHECK(invalid(R"({"protocol":"autotest-actions/1","operation":"catalog","operation":"agent"})"));
    CHECK(invalid(std::string(25,'[') + std::string(25,']')));
    CHECK(invalid(std::string(maxInput+1,'x')));
    CHECK(invalid(std::string("{}\0ignored",10)));
    CHECK(invalid(R"({"protocol":"outdated","operation":"catalog"})"));
    CHECK(invalid(R"({"protocol":"autotest-actions/1","operation":"catalog","game":"guess"})"));
    const auto read=step("inspect.scene");
    auto write=step("inventory.add",{{"item","apple"},{"quantity",2}});
    write["expect"]={{"count",2},{"cell",{{"name","Home"}}}};
    auto script=command("first",{write,read});
    auto bad=script;
    bad["steps"][1]["action"]="arbitrary";
    CHECK(send(bad)["error"]=="unknownAction" && game.calls==0);
    bad["steps"][1]=step("inventory.count",{{"item","bad"}});
    CHECK(send(bad)["error"]=="unknownItem" && game.calls==0);
    bad["steps"][1]=step("model.node",{{"ref","actor"},{"name","head"}});
    CHECK(send(bad)["error"]=="missingSkeleton" && game.calls==0);
    for (const auto& qty:Json::array({false,1.0,0,-1,101,UINT64_MAX,"2",nullptr})) {
        auto v=script;
        v["steps"][0]["args"]["quantity"]=qty;
        CHECK(send(v)["error"]=="invalidArgument:quantity" && game.items==0);
    }
    bad=script; bad["operation"]="agent";
    CHECK(send(bad)["error"]=="invalidStepCount");
    bad=script; bad["generation"]=41;
    CHECK(send(bad)["error"]=="staleGeneration");
    bad=script; bad["session"]="other";
    CHECK(send(bad)["error"]=="staleSession");
    bad=script; bad["timeoutMs"]=true;
    CHECK(send(bad)["error"]=="invalidDeadline");
    CHECK(game.calls==0);
    auto result=send(script);
    CHECK(result["ok"]==true && game.calls==2 && game.items==2);
    CHECK(!result["results"][0].contains("raw"));
    CHECK(send(script)==result && game.items==2 && game.calls==2);
    CHECK(send(command("first",{read}))["error"]=="idConflict");
    auto receipt=send({{"protocol",protocol},{"operation","receipt"},{"session","test-session"},
                       {"id","first"},{"run","test"},{"detail","raw"}});
    CHECK(receipt["results"][0]["raw"]["trace"]==1 && game.calls==2);
    auto agent=send(command("single",{read},"agent"));
    CHECK(agent["results"][0]["value"]==result["results"][1]["value"]);
    owner.allow=false;
    CHECK(send(command("blocked",{write}))["error"]=="noOwner" && game.items==2);
    owner.allow=true;
    auto wrong=read;
    wrong["expect"]={{"count",1}};
    CHECK(send(command("stop",{wrong,write}))["error"]=="assertionFailed" && game.items==2);
    game.invalid=true;
    CHECK(send(command("nan",{read}))["error"]=="invalidMeasurement");
    game.invalid=false;
    game.explode=true;
    auto thrown=command("lost",{write,write});
    auto unknown=send(thrown);
    CHECK(unknown["results"][0]["uncertain"]==true && game.items==4);
    CHECK(send(thrown)==unknown && game.items==4);
    game.explode=false;
    game.change=true;
    CHECK(send(command("changed",{read,write}))["error"]=="generationChanged" && game.items==4);
    game.state.generation=42;
    game.change=false;
    game.hang=true;
    auto busy=std::async(std::launch::async,[&]{return send(command("pending",{read}));});
    while(!game.entered && busy.wait_for(std::chrono::milliseconds(1))!=std::future_status::ready) {}
    CHECK(send(command("other",{read}))["error"]=="busy");
    game.resume=true;
    CHECK(busy.get()["ok"]==true);
    game.hang=false;
    // A slow authorizer must never turn a deadline into a delayed write.
    owner.delay=true;
    const auto priorCalls=game.calls;
    auto late=command("late",{write});
    late["timeoutMs"]=20;
    auto denied=send(late);
    CHECK(denied.at("error")=="deadline" && game.calls==priorCalls && game.items==4);
    owner.delay=false;
    CHECK(send(late)==denied && game.calls==priorCalls && game.items==4);
    // Simulate the other side of the boundary, when a game accepted a
    // task before its deadline but confirmation arrived after it.
    game.hang=true;
    game.resume=false;
    late["id"]="lateResult";
    auto expired=send(late);
    CHECK(expired.at("error")=="deadline" && expired["results"][0]["uncertain"]==true);
    CHECK(send(late)==expired && game.items==6);
    game.hang=false;
    for (int i=0;i<20;++i) CHECK(send(command("d"+std::to_string(i),{read}))["ok"]==true);
    CHECK(send(script)["error"]=="receiptExpired" && game.items==6);
}
}

int main(int argc,char** argv) {
    if (argc==2 && std::string_view(argv[1])=="--schema") {
        std::cout<<schema().dump()<<'\n';
        return 0;
    }
    if (argc!=1) return 2;
    try { run(); std::cout << tests << " portable assertions passed\n"; }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
