#include "autotest/Execution.h"
#include <algorithm>
#include <cmath>
#include <set>
#include <stdexcept>
#include <vector>

namespace autotest {
namespace {
using namespace std::chrono;
using Reason = std::invalid_argument;
constexpr std::size_t maxCommands = 16384;
constexpr std::size_t retained = 16;

Json error(std::string reason) {
    return {{"protocol",protocol},{"ok",false},{"error",std::move(reason)}};
}

void keys(const Json& row, std::initializer_list<std::string_view> names) {
    if (!row.is_object()) throw Reason("objectExpected");
    for (const auto& [key, value] : row.items())
        if (std::find(names.begin(),names.end(),key)==names.end()) throw Reason("unknownField:" + key);
}

std::string token(const Json& j, std::string_view name) {
    if (j.contains(name) && j.at(name).is_string()) {
        const auto& s = j.at(name).get_ref<const std::string&>();
        if (!s.empty() && s.size() <= 128 &&
            s.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") == std::string::npos)
            return s;
    }
    throw Reason("invalidId:" + std::string(name));
}

bool matches(const Json& actual, const Json& expected) {
    if (expected.is_object()) {
        if (!actual.is_object()) return false;
        for (const auto& [key,value] : expected.items())
            if (!actual.contains(key) || !matches(actual.at(key),value)) return false;
        return true;
    }
    if (expected.is_array()) {
        if (!actual.is_array() || actual.size() != expected.size()) return false;
        for (std::size_t i=0; i<expected.size(); ++i)
            if (!matches(actual[i],expected[i])) return false;
        return true;
    }
    if (expected.is_number_integer() && actual.is_number_integer() &&
        expected.is_number_unsigned() != actual.is_number_unsigned()) {
        const auto& negative = expected.is_number_unsigned() ? actual : expected;
        if (negative.get<std::int64_t>() < 0) return false;
    }
    if (expected.is_number_float() != actual.is_number_float()) return false;
    return actual == expected;
}

bool finite(const Json& j) {
    if (j.is_number_float()) return std::isfinite(j.get<double>());
    return !j.is_structured() || std::all_of(j.begin(),j.end(),finite);
}

Json render(Json receipt, bool raw) {
    if (!raw && receipt.contains("results"))
        for (auto& row : receipt.at("results")) row.erase("raw");
    return receipt;
}
}  // namespace

Json parse(std::string_view text) {
    if (text.empty() || text.size() > maxInput) throw Reason("requestSize");
    if (text.find('\0') != text.npos) throw Reason("embeddedNul");
    using Event = Json::parse_event_t;
    std::vector<std::set<std::string>> objects;
    return Json::parse(text, [&](int depth, Event event, Json& j){
        if (depth > 24) throw Reason("requestDepth");
        if (event == Event::object_start) objects.emplace_back();
        if (event == Event::key && !objects.back().insert(j.get<std::string>()).second)
            throw Reason("duplicateKey");
        if (event == Event::object_end) objects.pop_back();
        return true;
    });
}

Json Execution::catalogue() const {
    const auto epoch = game_.epoch();
    const auto adapter=game_.identity();
    const auto unit=adapter.value("distanceUnit",std::string{});
    Json list = Json::array();
    const auto definitions = schema().at("properties").at("steps").at("items").at("oneOf");
    for (const auto& d : actions()) {
        auto reason = game_.unavailable(d.id);
        const bool pose=d.id==Action::pose;
        const bool node=d.id==Action::node;
        if ((pose || node) && unit.empty() && reason.empty()) reason="distanceUnitMissing";
        list.push_back({{"action",d.name},{"description",d.summary},{"modifies",d.modifies},
                        {"modes",{"script","agent"}},{"requires",d.modifies?"boundLaunchAndWritePermit":"boundLaunch"},
                        {"space",pose?"world":node?"nodeLocalAndWorld":"none"},
                        {"result",resultSchema(d.id,unit)},{"deadlineMs",{{"default",5000},{"max",30000}}},
                        {"available",reason.empty()},{"reason",reason.empty()?Json(nullptr):Json(reason)},
                        {"args",definitions.at(list.size()).at("properties").at("args")}});
    }
    return {{"protocol",protocol},{"version",version},{"ok",true},{"session",epoch.session},
            {"generation",epoch.generation},{"game",adapter},{"actions",std::move(list)},
            {"limits",{{"steps",64},{"history",retained},{"commands",maxCommands},{"timeoutMs",30000},
                       {"inputBytes",maxInput},{"outputBytes",maxOutput}}}};
}

Json Execution::execute(const Json& input, Deadline start) {
    if (!input.is_object() || !input.contains("protocol") || input.at("protocol") != protocol)
        return error("protocolMismatch");
    const auto op = token(input,"operation");
    if (op == "catalog") {
        keys(input,{"protocol","operation"});
        return catalogue();
    }
    if (op != "script" && op != "agent" && op != "receipt") return error("unknownOperation");
    const auto id = token(input,"id"), run = token(input,"run"), session = token(input,"session");
    const auto key = run + "/" + id;
    if (game_.epoch().session != session) return error("staleSession");
    const auto detail = input.value("detail",std::string("compact"));
    if (detail != "compact" && detail != "raw") return error("invalidDetail");
    const auto found = history_.find(key);
    if (op == "receipt") {
        keys(input,{"protocol","operation","session","run","id","detail"});
        if (found==history_.end()) return error("receiptNotFound");
        if (found->second.request.empty()) return error("receiptExpired");
        return render(found->second.result, detail=="raw");
    }
    keys(input,{"protocol","operation","session","run","id","generation","steps","timeoutMs","detail"});
    const auto requestText = input.dump();
    if (found != history_.end()) {
        if (found->second.request.empty()) return error("receiptExpired");
        if (found->second.request != requestText) return error("idConflict");
        return render(found->second.result,detail=="raw");
    }
    if (history_.size() >= maxCommands) return error("commandCapacity");
    if (!input.contains("generation") || !input.at("generation").is_number_integer() ||
        (!input.at("generation").is_number_unsigned() && input.at("generation").get<std::int64_t>() < 0))
        return error("generationRequired");
    const Epoch epoch{session,input.at("generation").get<std::uint64_t>()};
    if (epoch != game_.epoch()) return error("staleGeneration");
    const Json limit = input.value("timeoutMs",Json(5000));
    if (!limit.is_number_integer() || limit<10 || limit>30000) return error("invalidDeadline");
    const auto end = start + milliseconds(limit.get<int>());
    const auto& steps = input.at("steps");
    if (!steps.is_array() || steps.empty() || steps.size()>64 || (op=="agent" && steps.size()!=1))
        return error("invalidStepCount");

    // Reject malformed later steps before the first can touch the game.
    for (const auto& step : steps) {
        keys(step,{"action","args","expect"});
        const auto& d = describe(token(step,"action"));
        validate(d,step.at("args"));
        if (step.contains("expect") && (!step.at("expect").is_object() || step.at("expect").empty()))
            return error("invalidExpectation");
        if (auto why=game_.unavailable(d.id); !why.empty()) return error(why);
        if ((d.id==Action::pose || d.id==Action::node) &&
            game_.identity().value("distanceUnit",std::string{}).empty()) return error("distanceUnitMissing");
        game_.check(d.id,step.at("args"));
    }

    // Reserve the id before any side effects. No uncertain write can be replayed.
    auto& stored = history_[key];
    stored.request = requestText;
    stored.result = error("outcomeUnknown");
    recent_.push_back(key);
    if (recent_.size() > retained) {
        history_.at(recent_.front()) = Receipt{};
        recent_.pop_front();
    }
    Json receipt{{"protocol",protocol},{"session",session},{"generation",epoch.generation},
                 {"run",run},{"id",id},{"ok",true},{"results",Json::array()}};
    std::size_t bytes = 0;
    for (const auto& step : steps) {
        const auto& d = describe(token(step,"action"));
        Json row{{"action",d.name},{"index",receipt.at("results").size()}};
        Sample sample;
        bool started = false;
        try {
            if (epoch != game_.epoch()) sample = Sample::failed("staleGeneration");
            else if (Clock::now() >= end) sample = Sample::failed("deadline");
            else if (auto why = authority_.deny(epoch,input,receipt.at("results").size(),d.modifies,end); !why.empty())
                sample = Sample::failed(why);
            else if (epoch != game_.epoch()) sample = Sample::failed("staleGeneration");
            else if (Clock::now() >= end) sample = Sample::failed("deadline");
            else {
                started = true;
                sample = game_.perform(d.id,step.at("args"),epoch,end);
                if (game_.epoch() != epoch) sample = Sample::failed("generationChanged",d.modifies);
                else if (Clock::now() >= end) sample = Sample::failed("deadline",d.modifies);
                else if (sample.error.empty() && (sample.uncertain || !sample.value.is_object() ||
                          !finite(sample.value) || !finite(sample.raw) ||
                          !resultMatches(d.id,step.at("args"),sample.value)))
                    sample = Sample::failed("invalidMeasurement",d.modifies);
            }
        } catch (...) { sample = Sample::failed("adapterFailed",started && d.modifies); }
        if (sample.error.empty()) {
            if (step.contains("expect") && !matches(sample.value,step.at("expect"))) sample.error="assertionFailed";
            row["value"]=std::move(sample.value);
            if (!sample.raw.is_null()) row["raw"]=std::move(sample.raw);
        }
        if (!sample.error.empty()) row["error"]=sample.error;
        row["ok"]=sample.error.empty();
        if (sample.uncertain) row["uncertain"]=true;
        row["elapsedUs"]=duration_cast<microseconds>(Clock::now()-start).count();
        bytes += row.dump().size()+1;
        if (bytes > maxOutput - 2048) {
            row = {{"index",receipt.at("results").size()},{"action",d.name},{"ok",false},
                   {"error","receiptLimit"},{"uncertain",started && d.modifies}};
            sample.error = "receiptLimit";
        }
        receipt.at("results").push_back(std::move(row));
        if (!sample.error.empty()) {
            receipt["ok"]=false;
            receipt["error"]=sample.error;
            break;
        }
    }
    stored.result = receipt;
    return render(std::move(receipt),detail=="raw");
}

Json Execution::request(const Json& input) {
    std::unique_lock lock(mutex_,std::try_to_lock);
    if (!lock.owns_lock()) return error("busy");
    try {
        if (input.dump().size() > maxInput) return error("requestSize");
        return execute(input,Clock::now());
    } catch (const Reason& e) { return error(e.what()); }
    catch (const Json::exception&) { return error("invalidRequest"); }
    catch (...) { return error("adapterFailed"); }
}

std::string Execution::exchange(std::string_view wire) {
    try {
        auto output = request(parse(wire)).dump();
        return output.size()<=maxOutput ? output : error("receiptLimit").dump();
    } catch (const Reason& e) { return error(e.what()).dump(); }
    catch (...) { return error("invalidJson").dump(); }
}
}  // namespace autotest
