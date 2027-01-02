#include "Queue.h"
#include "Store.h"
#include "Resources.h"
#include <algorithm>
#include <set>

namespace queue {
namespace {
constexpr std::size_t capacity=128;
bool owned(const Json& ticket) {
    return ticket.at("state")=="acquired" || ticket.at("state")=="returning";
}
Json publicTicket(const Json& t) {
    Json out{{"id",t.at("id")},{"state",t.at("state")},{"sequence",t.at("sequence")},{"spec",t.at("spec")},
             {"provider",t.at("registration").at("provider")},{"declared",t.at("registration").at("resource")}};
    for(auto k:{"reason","created","heartbeat","granted","next"}) if(t.contains(k)) out[k]=t.at(k);
    if(t.contains("admission")) out["phase"]=t.at("admission").at("phase");
    return out;
}
bool compatible(const Json& a,const Json& b) {
    if(resources::access(a)!=resources::access(b)) return false;
    if(a.at("handoff")!=true || b.at("handoff")!=true) return false;
    for(auto name:{"target","edition","mode"}) if (a.at(name)!=b.at(name)) return false;
    return true;
}
Json view(const Json& ticket,bool full,const std::vector<Json>& pending,Tick tick) {
    auto out=full?ticket:publicTicket(ticket);
    for(auto k:{"registration","nonce","closedLaunches","revoked","gameProof"}) out.erase(k);
    if (ticket.at("state")=="queued" && !pending.empty()) {
        auto offer=std::find_if(pending.begin(),pending.end(),[&](const auto& other) {
            return other.at("state")=="returning" && other.value("next","")==field(ticket,"id");
        });
        if (offer!=pending.end()) out["offerFrom"]=offer->at("id");
        else {
            auto check=resources::conflict(ticket,pending);
            if(check.empty()) out["state"]="ready";
            else out.update(check);
        }
    }
    const auto created=decimal(ticket,"created");
    out["ageMs"]=tick>=created?(tick-created)/10000:0;
    return out;
}
}

Scheduler::Scheduler(const std::filesystem::path& db,Targets targets,std::function<Tick()> clock,PeerLookup identify)
    :db_(std::make_unique<Store>(db)),targets_(std::move(targets)),clock_(std::move(clock)),identify_(std::move(identify)) {}
Scheduler::~Scheduler()=default;

void Scheduler::maintain() {
    sql::Transaction tx(db_->db);
    const auto tick=clock_();
    for(auto& item:db_->owners()) {
        if(!owned(item)) continue;
        const char* reason=nullptr;
        if(expired(decimal(item,"heartbeat"),tick)) reason="heartbeatExpired";
        else if(!settled(item) || item.at("state")=="returning") {
            if(expired(decimal(item,"bridgeHeartbeat"),tick)) reason="bridgeExpired";
            else {
                // Validate only the exact delegated IPC peer. No process survey.
                bool alive=false;
                try {alive=sameManager(item,identify_(number(item.at("delegation"),"pid")));}
                catch(...) {}
                if(!alive) reason="bridgeDisconnected";
            }
        }
        if(reason) {
            interrupt(item,reason);
            db_->save(item,tick,reason);
        }
    }
    tx.commit();
}

std::string Scheduler::dispatch(const launch::Peer& peer,std::string_view input) {
    try {
        require(input.size()<=launch::requestLimit,"requestLimit");
        auto reply=call(peer,parse(input)).dump();
        return reply.size()<=launch::responseLimit?reply:reject("responseLimit").dump();
    } catch(const Refusal& e) {return reject(e.what()).dump();}
    catch(...) {return reject("invalidRequest").dump();}
}

Json Scheduler::call(const launch::Peer& peer,const Json& message) {
    try {
        require(message.is_object() && message.value("protocol","")==launch::protocol &&
                message.value("version","")==launch::version,"versionMismatch");
        maintain();
        sql::Transaction transaction(db_->db);
        auto result=change(peer,message);
        transaction.commit();
        return result;
    } catch(const Refusal& e) {return reject(e.what());}
    catch(const Json::exception&) {return reject("invalidRequest");}
    catch(...) {return reject("operationUnavailable");}
}

Json Scheduler::change(const launch::Peer& peer,const Json& message) {
    const auto op=field(message,"op");
    const auto tick=clock_();
    Json result=envelope();
    if(op.starts_with("bridge")) return bridge(peer,message,tick);
    if (op=="hello") {
        fields(message,{"op","protocol","version"});
        result["heartbeatSeconds"]=lifetime/second;
        result["maxWaiting"]=capacity;
        result["resourcePolicy"]="declared-resources/1";
        result["bridgeAdmission"]=admissionSchema;
        result["vortexObservations"]="archived-history/1";
        result["access"]={"interactive","background","benchmark"};
        return result;
    }
    if (op=="history") {
        fields(message,{"op","protocol","version","before","source"});
        const auto previous=message.at("before");
        require(previous.is_number_integer() && previous>=0 && previous<=INT64_MAX,"historyCursor");
        const auto source=field(message,"source");
        if(source=="vortex") {
            sql::Statement rows(db_->db,
                "SELECT seq,identity,detail,first_seen,last_seen,COALESCE(missing_since,'') "
                "FROM vortex_observations WHERE seq<? ORDER BY seq DESC LIMIT 50",
                {previous==0?std::to_string(INT64_MAX):previous.dump()});
            result["rows"]=Json::array();
            result["source"]="vortex";
            std::size_t bytes=512;
            while(rows.next()) {
                auto row=parse(rows.text(2));
                row.update({{"sequence",std::stoull(rows.text(0))},{"identity",parse(rows.text(1))},
                            {"firstObserved",rows.text(3)},{"lastObserved",rows.text(4)},
                            {"firstAbsent",rows.text(5).empty()?Json(nullptr):Json(rows.text(5))},
                            {"profile",nullptr},{"instanceId",nullptr},{"serverBootId",nullptr},{"launchVerified",false}});
                bytes+=row.dump().size()+1;
                if(bytes>=launch::responseLimit) break;
                result["rows"].push_back(std::move(row));
            }
            return result;
        }
        require(source=="legacy" || source=="events","historySource");
        const bool archive=source=="legacy";
        sql::Statement rows(db_->db,archive?
           "SELECT seq,id,requester,edition FROM legacy WHERE seq<? ORDER BY seq DESC LIMIT 50":
           "SELECT seq,id,event,ticks FROM events WHERE seq<? ORDER BY seq DESC LIMIT 50",
           {previous==0?std::to_string(INT64_MAX):previous.dump()});
        result["rows"]=Json::array();
        while(rows.next()) {
            result["rows"].push_back({{"sequence",std::stoull(rows.text(0))},{"id",rows.text(1).substr(0,256)},
                {archive?"requester":"event",rows.text(2)},{archive?"edition":"ticks",rows.text(3)}});
        }
        return result;
    }
    if (op=="list") {
        fields(message,{"op","protocol","version"});
        auto tickets=db_->pending();
        result["tickets"]=Json::array();
        for(const auto& t:tickets) result["tickets"].push_back(view(t,false,tickets,tick));
        return result;
    }
    if (op=="authorize") {
        fields(message,{"protocol","version","op","run","session","generation","nonce","commandId","index","modifies","digest"});
        auto pending=db_->owners();
        const auto run=field(message,"run");
        const auto caller=identity(peer);
        Json* bound=nullptr;
        bool active=false, matchingRun=false;
        for (auto& item:pending) {
            if (item.at("state")!="acquired") continue;
            active=true;
            if (!item.contains("bound") || item.at("binding").at("run")!=run) continue;
            matchingRun=true;
            const auto& game=item.at("bound").at("game");
            if (game.at("pid")!=caller.at("pid") || game.at("creationTimeText")!=caller.at("creationTimeText") ||
                !samePath(launch::wide(field(game,"path",32767)),peer.image)) continue;
            require(!bound,"ambiguousGrant");
            bound=&item;
        }
        require(active,"noActiveGrant");
        require(matchingRun,"wrongRun");
        require(bound,"wrongGameProcess");
        auto& ticket=*bound;
        const auto& proof=ticket.at("bound");
        auto nonce=key(message,"nonce");
        const auto session=field(message,"session");
        field(message,"commandId");key(message,"digest",64);
        require(message.at("index").is_number_integer() && message.at("index")>=0 && message.at("index")<64 &&
                message.at("modifies").is_boolean() && message.at("generation").is_number_unsigned(),"invalidAction");
        if (ticket.contains("nonce")) require(ticket.at("nonce")==nonce && ticket.at("session")==session,"sessionChanged");
        require(ticket.at("admission").at("phase")=="running","bridgeNotReady");
        const auto checked=clock_();
        require(!expired(decimal(ticket,"heartbeat"),checked),"heartbeatExpired");
        if(message.at("modifies")==true) db_->consume(ticket,message,checked);
        if(!ticket.contains("nonce")) {
            ticket.update({{"nonce",nonce},{"session",session}});
            db_->save(ticket,checked,"gameBound");
        }
        result["permit"]={{"request",message},{"pid",peer.pid},{"creationTimeText",peer.birth},
                          {"launchKey",proof.at("launchKey")}};
        return result;
    }

    const auto id=key(message,"id"), owner=key(message,"ownerKey",64);
    auto t=db_->lookup(id,owner);
    if (op=="request") {
        fields(message,{"op","protocol","version","id","ownerKey","spec"});
        const auto& spec=message.at("spec");
        const auto registration=resources::declaration(spec,targets_);
        if (t.is_null()) {
            require(db_->pending().size()<capacity,"queueFull");
            db_->insert(id,owner,{{"spec",spec},{"registration",registration},{"created",std::to_string(tick)},{"closedLaunches",Json::array()}});
            db_->log(id,tick,"requested");
            t=db_->lookup(id,owner);
        } else require(t.at("spec")==spec,"ticketConflict");
    } else require(!t.is_null(),"ticketUnavailable");

    const auto state=field(t,"state");
    const auto simple=[&]{fields(message,{"op","protocol","version","id","ownerKey"});};
    auto update=[&](const std::string& event){db_->save(t,clock_(),event);};
    if (op=="request" || op=="status") {
        if(op=="status") simple();
        auto list=db_->pending();
        result["ticket"]=view(t,true,list,clock_());
        return result;
    }
    if(op=="acquire") {
        simple();
        require(resources::declaration(t.at("spec"),targets_)==t.at("registration"),"registrationChanged");
        if(state=="acquired") {
            result["ticket"]=view(t,true,{},tick);
            return result;
        }
        require(state=="queued","ticketNotWaiting");
        auto list=db_->pending();
        auto offered=std::find_if(list.begin(),list.end(),[&](const auto& donor){
            return donor.at("state")=="returning" && donor.value("next","")==id;
        });
        if(offered!=list.end()) {
            auto& donor=*offered;
            const auto* next=resources::nextContender(donor,list);
            require(next && next->at("id")==id && compatible(donor.at("spec"),t.at("spec")) &&
                    donor.at("registration")==t.at("registration"),"nonAdjacent");
            require(donor.contains("transfer") && decimal(donor,"transfer")<=tick &&
                    tick-decimal(donor,"transfer")<=5*second,"bridgeHandoffRequired");
            t["incoming"]=donor.at("delegation");
            donor["state"]="closed"; donor["outcome"]="handedOff";
            db_->save(donor,tick,"handedOff");
            list.erase(offered);
        }
        const auto check=resources::conflict(t,list);
        if(!check.empty()) {
            auto refusal=reject("earlierTicket");
            refusal.update(check);
            // Rolling the transaction back is mandatory if a donor was closed.
            require(!t.contains("incoming"),"handoffConflict");
            return refusal;
        }
        const auto start=std::to_string(clock_());
        t.update({{"state","acquired"},{"granted",start},{"heartbeat",start}});
        update("acquired");
    } else if(op=="cancel") {
        simple();
        require(state=="queued" || (state=="closed" && t.value("outcome","")=="cancelled"),"cannotCancel");
        if(state!="closed") {t["state"]="closed"; t["outcome"]="cancelled"; update("cancelled");}
    } else if(op=="heartbeat") {
        simple();
        require(owned(t),"noActiveGrant");
        t["heartbeat"]=std::to_string(tick); update("");
    } else if(op=="delegate" || op=="reconcile") {
        fields(message,{"op","protocol","version","id","ownerKey","delegation"});
        const auto& d=message.at("delegation");
        for(const auto& other:db_->owners()) {
            if(other.at("id")==id || !other.contains("delegation")) continue;
            const auto& old=other.at("delegation");
            require(d.at("pid")!=old.at("pid") || d.at("creationTimeText")!=old.at("creationTimeText"),
                    "managerAlreadyDelegated");
        }
        delegate(t,d,tick,identify_,op=="reconcile");
        update(op);
    } else if(op=="bind") {
        fields(message,{"op","protocol","version","id","ownerKey","binding"});
        const bool existing=t.contains("bound");
        bindGame(t,message.at("binding"));
        if(!existing) update("launchBound");
    } else if(op=="permit") {
        fields(message,{"op","protocol","version","id","ownerKey","command"});
        require(state=="acquired" && t.contains("bound"),"noBoundLaunch");
        const auto& command=message.at("command");
        require(command.at("run")==t.at("binding").at("run") && command.at("session").is_string(),"wrongRun");
        if(t.contains("session")) require(t.at("session")==command.at("session"),"sessionChanged");
        const auto checked=clock_();
        require(t.at("admission").at("phase")=="running" && !expired(decimal(t,"heartbeat"),checked),"bridgeNotReady");
        db_->issue(t,field(command,"id"),launch::sha256(command.dump()),checked);
    } else if(op=="offer") {
        fields(message,{"op","protocol","version","id","ownerKey","next","restored","ownershipConfirmed"});
        require(state=="acquired" && message.at("restored")==true && message.at("ownershipConfirmed")==true,
                "ownershipUnconfirmed");
        const auto list=db_->pending();
        const auto* next=resources::nextContender(t,list);
        require(next && next->at("id")==message.at("next"),"nonAdjacent");
        require(compatible(t.at("spec"),next->at("spec")) && t.at("registration")==next->at("registration"),
                "incompatibleTickets");
        require(t.contains("delegation") && settled(t),"bridgeFinishRequired");
        require(sameManager(t,identify_(number(t.at("delegation"),"pid"))),"wrongManager");
        t.update({{"state","returning"},{"next",message.at("next")},{"bridgeHeartbeat",std::to_string(tick)}});
        update("offered");
    } else if(op=="retract") {
        simple(); require(state=="returning","noOffer");
        t.erase("next");t.erase("transfer"); t["state"]="acquired"; update("retracted");
    } else if(op=="abandon") {
        simple();
        require(state=="acquired" || state=="recovery","notReturnable");
        require(!t.contains("admission") || t.at("admission").at("resourceId").is_null(),"claimAlreadyGranted");
        // No Bridge claim has committed. A late claim will see a closed ticket.
        t["state"]="closed"; t["outcome"]="unused"; update("unused");
    } else if(op=="release" || op=="recover") {
        fields(message,{"op","protocol","version","id","ownerKey","restored"});
        require(message.at("restored")==true,"restorationRequired");
        const bool recovery=op=="recover";
        if(state!="closed") {
            require(recovery?state=="recovery":state=="acquired","notReturnable");
            require(t.contains("admission") && settled(t),"bridgeFinishRequired");
            t["state"]="closed";t["outcome"]=recovery?"recovered":"released";
            update(field(t,"outcome"));
        }
    } else throw Refusal("unknownOperation");
    result["ticket"]=view(t,true,{},clock_());
    return result;
}
} // namespace queue
