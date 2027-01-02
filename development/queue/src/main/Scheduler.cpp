#include "Queue.h"
#include "Store.h"
#include "Resources.h"
#include <algorithm>
#include <set>

namespace queue {
namespace {
constexpr Tick lifetime=120*second;
constexpr std::size_t capacity=128;
Json envelope(bool ok=true) {
    return {{"protocol",launch::protocol},{"version",launch::version},{"ok",ok}};
}
Json reject(const char* code) {
    auto r=envelope(false);r["error"]=code;return r;
}
bool owned(const Json& ticket) {
    return ticket.at("state")=="acquired" || ticket.at("state")=="returning";
}
bool expired(const Json& ticket,Tick now) {
    const auto last=decimal(ticket,"heartbeat");
    return now<last || now-last>lifetime;
}
Json publicTicket(const Json& ticket) {
    auto out=ticket;
    for(auto key:{"nonce","session","binding","bound","incoming","offered","closedLaunches","managerIdentity"}) out.erase(key);
    return out;
}
void verifyResources(const Json& ticket,Provider& source) {
    const auto& spec=ticket.at("spec");
    source.validateTarget(spec);
    require(ticket.at("resources")==source.resources(spec),"resourcesChanged");
}
void verifyActive(const resources::Tickets& tickets,Provider& source) {
    for (const auto& owner:tickets)
        if (owner.at("state")!="queued") verifyResources(owner,source);
}
void checkBinding(const Json& binding) {
    fields(binding,{"instanceId","serverBootId","leaseId","operationId","profile","run"});
    for(auto name:{"instanceId","serverBootId","operationId","profile","run"}) field(binding,name);
    key(binding,"leaseId");
}
bool compatible(const Json& a,const Json& b) {
    if(resources::access(a)!=resources::access(b)) return false;
    if(a.at("handoff")!=true || b.at("handoff")!=true) return false;
    for(auto name:{"target","edition","mode"}) if (a.at(name)!=b.at(name)) return false;
    return true;
}
bool inherited(const Json& ticket,const Json& row) {
    if(!ticket.contains("incoming")) return false;
    return std::any_of(ticket.at("incoming").begin(),ticket.at("incoming").end(),[&](const Json& previous){
        return previous.at("kind")==row.at("kind") && previous.at("identity")==row.at("identity");
    });
}
bool managerChanged(const Json& ticket,const Json& row) {
    return ticket.contains("managerIdentity") && row.at("kind")=="mo2" &&
           row.contains("target") && row.at("target")==ticket.at("spec").at("target") &&
           row.contains("identity") && row.at("identity").contains("serverBootId") &&
           row.at("identity")!=ticket.at("managerIdentity");
}
void rememberManager(Json& ticket,const Json& rows) {
    for(const auto& row:rows) if(row.at("kind")=="mo2") {
        require(!managerChanged(ticket,row),"managerReplaced");
        ticket["managerIdentity"]=row.at("identity");
        return;
    }
    throw Refusal("missingManager");
}
void verifyOrigin(const Json& ticket,const Json& row) {
    require(row.at("target")==ticket.at("spec").at("target"),"targetMismatch");
    require(!managerChanged(ticket,row),"managerReplaced");
    require(inherited(ticket,row) || decimal(row.at("identity"),"creationTimeText")>=decimal(ticket,"granted"),
            "preexistingProcess");
}
Json handoff(const Json& from,const Json& to,Provider& source,const std::function<Tick()>& clock,
             const resources::Tickets& pending) {
    require(compatible(from.at("spec"),to.at("spec")),"incompatibleTickets");
    verifyActive(pending,source);
    verifyResources(to,source);
    auto snap=source.scan();
    snap.rows=resources::relevant(from,snap,pending);
    require(snap.fresh(clock()) && !snap.rows.empty(),"handoffUnavailable");
    unsigned managers=0;
    for (const auto& row:snap.rows) {
        require(row.at("idle")==true,"busyProcess");
        if(row.at("kind")=="mo2") {
            require(++managers==1,"extraManager");
            field(row,"profile");
            field(row.at("identity"),"instanceId");
            field(row.at("identity"),"serverBootId");
        } else {
            require(row.at("kind")=="steamvr" && row.at("mode")==from.at("spec").at("mode") &&
                    from.at("spec").at("edition")=="vr","unexpectedProcess");
        }
        verifyOrigin(from,row);
    }
    const auto secondScan=source.scan();
    require(secondScan.fresh(clock()) && snap.fresh(clock()) && snap.rows==resources::relevant(from,secondScan,pending),"handoffChanged");
    return snap.rows;
}

Json view(const Json& ticket,bool full,const std::vector<Json>& pending,const Observation& snap,Tick tick) {
    auto out=full?ticket:publicTicket(ticket);
    out.erase("nonce");
    out.erase("closedLaunches");
    out.erase("resources");
    if (ticket.at("state")=="queued" && !pending.empty()) {
        auto offer=std::find_if(pending.begin(),pending.end(),[&](const auto& other) {
            return other.at("state")=="returning" && other.value("next","")==field(ticket,"id");
        });
        if (offer!=pending.end()) out["offerFrom"]=offer->at("id");
        else {
            auto check=resources::conflict(ticket,pending,snap,tick);
            if(check.empty()) out["state"]="ready";
            else out.update(check);
        }
    }
    const auto created=decimal(ticket,"created");
    out["ageMs"]=tick>=created?(tick-created)/10000:0;
    return out;
}
}

Scheduler::Scheduler(const std::filesystem::path& db,Provider& source,std::function<Tick()> clock)
    :db_(std::make_unique<Store>(db)),source_(source),clock_(std::move(clock)) {}
Scheduler::~Scheduler()=default;

bool Scheduler::recordVortex(const Observation& sample) {
    if(!sample.fresh(clock_())) return false;
    try {
        const auto tick=std::to_string(sample.at);
        std::set<std::string> seen;
        if(sample.rows.empty()) {
            sql::Statement any(db_->db,"SELECT 1 FROM vortex_observations WHERE missing_since IS NULL LIMIT 1");
            if(!any.next()) return true;
        }
        sql::Transaction tx(db_->db);
        for(const auto& row:sample.rows) {
            const auto& id=row.at("identity");
            require(row.at("kind")=="vortex" && number(id,"pid")==number(row,"pid") &&
                    decimal(id,"creationTimeText")<=sample.at,"invalidVortexSample");
            fields(id,{"pid","creationTimeText","path"});
            field(id,"path",32767);
            const auto key=id.dump();
            require(seen.insert(key).second,"duplicateProcess");
            Json detail{{"parentPid",row.at("parentPid")},{"processRole",row.at("processRole")},
                        {"registeredTargets",row.at("registeredTargets")}};
            if(row.contains("parentCreationTimeText")) detail["parentCreationTimeText"]=row.at("parentCreationTimeText");
            sql::Statement add(db_->db,
                "INSERT OR IGNORE INTO vortex_observations(identity,detail,first_seen,last_seen) VALUES(?,?,?,?)",
                {key,detail.dump(),tick,tick});
            add.next();
            // A disappearing Electron parent does not turn an already recorded
            // child into an independent manager session.
            sql::Statement update(db_->db,
                "UPDATE vortex_observations SET last_seen=?,missing_since=NULL WHERE identity=? AND CAST(last_seen AS INTEGER)<CAST(? AS INTEGER)",
                {tick,key,tick});
            update.next();
        }
        std::vector<std::string> absent;
        {
            sql::Statement rows(db_->db,"SELECT identity FROM vortex_observations WHERE missing_since IS NULL AND CAST(last_seen AS INTEGER)<CAST(? AS INTEGER)",{tick});
            while(rows.next()) if(!seen.contains(rows.text(0))) absent.push_back(rows.text(0));
        }
        for(const auto& old:absent) {
            sql::Statement missing(db_->db,"UPDATE vortex_observations SET missing_since=? WHERE identity=?",{tick,old});
            missing.next();
        }
        tx.commit();
        return true;
    } catch(...) {return false;}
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
        {
            sql::Transaction maintenance(db_->db);
            const auto tick=clock_();
            for (auto& item:db_->owners()) {
                if(!owned(item) || !expired(item,tick)) continue;
                item["state"]="recovery";
                item["reason"]="heartbeatExpired";
                item.erase("offered");item.erase("next");
                db_->save(item,tick,"heartbeatExpired");
            }
            maintenance.commit();
        }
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
    // Only a positively identified replacement of the same installation is
    // conclusive. A timeout, stale scan or ordinary manager exit proves less.
    const auto reconcile=[&](Json& ticket,const Observation& snap) {
        if(!owned(ticket) || !snap.fresh(clock_())) return;
        for(const auto& row:snap.rows) if(managerChanged(ticket,row)) {
            ticket["state"]="recovery";
            ticket["reason"]="managerReplaced";
            ticket.erase("offered"); ticket.erase("next");
            db_->save(ticket,clock_(),"managerReplaced");
            break;
        }
    };
    if (op=="hello") {
        fields(message,{"op","protocol","version"});
        result["heartbeatSeconds"]=lifetime/second;
        result["maxWaiting"]=capacity;
        result["resourcePolicy"]="operation-scope/1";
        result["vortexObservations"]="process-history/1";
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
        const auto snap=source_.scan();
        for (auto& ticket:tickets) reconcile(ticket,snap);
        const auto at=clock_();
        result["tickets"]=Json::array();
        for(const auto& t:tickets) result["tickets"].push_back(view(t,false,tickets,snap,at));
        result["processes"]=snap.rows;
        result["complete"]=snap.fresh(at);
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
            if (item.at("bound").at("game")!=caller) continue;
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
        verifyActive(pending,source_);
        require(source_.prove(ticket,ticket.at("binding"),pending)==proof,"launchChanged");
        const auto checked=clock_();
        require(!expired(ticket,checked),"heartbeatExpired");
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
        resources::validate(spec);
        source_.validateTarget(spec);
        if (t.is_null()) {
            require(db_->pending().size()<capacity,"queueFull");
            db_->insert(id,owner,{{"spec",spec},{"resources",source_.resources(spec)},{"created",std::to_string(tick)},{"closedLaunches",Json::array()}});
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
        const auto snapshot=source_.scan();
        for (auto& item:list) {
            reconcile(item,snapshot);
            if(item.at("id")==id) t=item;
        }
        result["ticket"]=view(t,true,list,snapshot,clock_());
        result["processes"]=snapshot.rows;
        result["complete"]=snapshot.fresh(clock_());
        return result;
    }
    if(op=="acquire") {
        simple();
        if(state=="acquired") {
            verifyResources(t,source_);
            reconcile(t,source_.scan());
            result["ticket"]=view(t,true,{}, {},tick);
            return result;
        }
        require(state=="queued","ticketNotWaiting");
        auto list=db_->pending();
        require(!list.empty(),"queueChanged");
        verifyResources(t,source_);
        auto offered=std::find_if(list.begin(),list.end(),[&](const auto& donor){
            return donor.at("state")=="returning" && donor.value("next","")==id;
        });
        if (offered==list.end()) {
            verifyActive(list,source_);
            const auto snapshot=source_.scan();
            const auto check=resources::conflict(t,list,snapshot,clock_());
            if (!check.empty()) {
                auto refusal=reject(check.at("blocker").get_ref<const std::string&>().c_str());
                refusal.update(check);
                return refusal;
            }
        } else {
            auto& donor=*offered;
            const auto* next=resources::nextContender(donor,list);
            require(next && next->at("id")==id,"nonAdjacent");
            const auto witness=handoff(donor,t,source_,clock_,list);
            require(!expired(donor,clock_()) && donor.at("offered")==witness,"handoffChanged");
            donor["state"]="closed"; donor["outcome"]="handedOff";
            db_->save(donor,clock_(),"handedOff");
            t["incoming"]=witness;
            rememberManager(t,witness);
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
    } else if(op=="bind") {
        fields(message,{"op","protocol","version","id","ownerKey","binding"});
        require(state=="acquired","noActiveGrant");
        const auto& binding=message.at("binding");
        checkBinding(binding);
        const auto owners=db_->owners();
        verifyActive(owners,source_);
        const auto proof=source_.prove(t,binding,owners);
        for(const auto& other:owners)
            if(other.at("id")!=id && other.contains("bound"))
                require(other.at("bound").at("game")!=proof.at("game"),"gameAlreadyBound");
        verifyOrigin(t,proof.at("manager"));
        require(decimal(proof.at("game"),"creationTimeText")>=decimal(t,"granted"),"preexistingGame");
        require(!expired(t,clock_()),"heartbeatExpired");
        if(t.contains("bound") && t.at("binding")==binding)
            require(t.at("bound")==proof,"changedProof");
        else {
            if(t.contains("bound")) {
                const auto& old=t.at("binding");
                for(auto name:{"instanceId","serverBootId","leaseId","profile","run"})
                    require(old.at(name)==binding.at(name),"changedLease");
                require(old.at("operationId")!=binding.at("operationId") &&
                        t.at("bound").at("manager")==proof.at("manager") &&
                        t.at("bound").at("game")!=proof.at("game"),"changedProof");
                t["closedLaunches"].push_back(t.at("bound").at("launchKey"));
            }
            const auto& seen=t.at("closedLaunches");
            require(seen.size()<128 && std::find(seen.begin(),seen.end(),proof.at("launchKey"))==seen.end(),"replayedLaunch");
            t["binding"]=binding;t["bound"]=proof;
            t["managerIdentity"]=proof.at("manager").at("identity");
            t.erase("nonce");t.erase("session");
            update("launchBound");
        }
    } else if(op=="permit") {
        fields(message,{"op","protocol","version","id","ownerKey","command"});
        require(state=="acquired" && t.contains("bound"),"noBoundLaunch");
        const auto& command=message.at("command");
        require(command.at("run")==t.at("binding").at("run") && command.at("session").is_string(),"wrongRun");
        if(t.contains("session")) require(t.at("session")==command.at("session"),"sessionChanged");
        const auto owners=db_->owners();
        verifyActive(owners,source_);
        require(source_.prove(t,t.at("binding"),owners)==t.at("bound"),"launchChanged");
        const auto checked=clock_();
        require(!expired(t,checked),"heartbeatExpired");
        db_->issue(t,field(command,"id"),launch::sha256(command.dump()),checked);
    } else if(op=="offer") {
        fields(message,{"op","protocol","version","id","ownerKey","next","restored","ownershipConfirmed"});
        require(state=="acquired" && message.at("restored")==true && message.at("ownershipConfirmed")==true,
                "ownershipUnconfirmed");
        const auto list=db_->pending();
        const auto* next=resources::nextContender(t,list);
        require(next && next->at("id")==message.at("next"),"nonAdjacent");
        t["offered"]=handoff(t,*next,source_,clock_,list);
        rememberManager(t,t.at("offered"));
        require(!expired(t,clock_()),"heartbeatExpired");
        t.update({{"state","returning"},{"next",message.at("next")}});
        update("offered");
    } else if(op=="retract") {
        simple(); require(state=="returning","noOffer");
        t.erase("next");t.erase("offered"); t["state"]="acquired"; update("retracted");
    } else if(op=="release" || op=="recover") {
        fields(message,{"op","protocol","version","id","ownerKey","restored"});
        require(message.at("restored")==true,"restorationRequired");
        const bool recovery=op=="recover";
        if(state!="closed") {
            require(recovery?state=="recovery":owned(t),"notReturnable");
            const auto snap=source_.scan();
            require(snap.fresh(clock_()) && resources::relevant(t,snap,db_->owners()).empty(),"returnNotQuiescent");
            t["state"]="closed";t["outcome"]=recovery?"recovered":"released";
            t.erase("next");t.erase("offered");
            update(field(t,"outcome"));
        }
    } else throw Refusal("unknownOperation");
    result["ticket"]=view(t,true,{}, {},clock_());
    return result;
}
} // namespace queue
