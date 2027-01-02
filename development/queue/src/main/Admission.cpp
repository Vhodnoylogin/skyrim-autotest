#include "Admission.h"
#include "Resources.h"
#include "Store.h"
#include <algorithm>

namespace queue {
namespace {
bool sameProcess(const Json& descriptor,const launch::Peer& peer) {
    return number(descriptor,"pid")==peer.pid && field(descriptor,"creationTimeText")==peer.birth;
}
Json receipt(const Json& ticket) {
    auto out=ticket.at("admission");
    const auto& spec=ticket.at("spec");
    const auto& authority=ticket.at("delegation");
    const bool active=ticket.at("state")=="acquired";
    out.update({{"schema",admissionSchema},{"id",ticket.at("id")},{"state",ticket.at("state")},
                {"target",spec.at("target")},{"edition",spec.at("edition")},{"mode",spec.at("mode")},
                {"access",resources::access(spec)},{"instanceId",authority.at("instanceId")},
                {"serverBootId",authority.at("serverBootId")},{"operationId",authority.at("operationId")},
                {"canChange",active && (out.at("phase")=="claimed" || out.at("phase")=="ready")},
                {"canLaunch",active && out.at("phase")=="ready"}});
    auto r=envelope();
    r["admission"]=std::move(out);
    return r;
}
void validateGame(Json& ticket,const Json& request,Tick tick,const std::vector<Json>& owners) {
    const auto& b=request.at("binding");
    fields(b,{"instanceId","serverBootId","leaseId","operationId","profile","run"});
    const auto& delegation=ticket.at("delegation");
    auto& ack=ticket.at("admission");
    require(b.at("instanceId")==delegation.at("instanceId") && b.at("serverBootId")==delegation.at("serverBootId") &&
            b.at("profile")==ack.at("profile") && b.at("leaseId")==ack.at("leaseId"),"changedLease");
    const auto run=field(b,"run"), operation=field(b,"operationId"), launch=field(request,"launchKey");
    require(delegation.at("operationId")!=operation,"wrongLaunchOperation");
    if(ticket.contains("run")) require(ticket.at("run")==run,"changedRun");
    const auto& game=request.at("game");
    fields(game,{"pid","creationTimeText","path"});
    const auto gamePid=number(game,"pid"),loaderPid=number(request,"loaderPid"),managerPid=number(delegation,"pid");
    const auto gameBirth=decimal(game,"creationTimeText"),loaderBirth=decimal(request,"loaderBirth");
    require(gamePid!=loaderPid && gamePid!=managerPid && loaderPid!=managerPid &&
            loaderBirth>=decimal(ticket,"granted") && gameBirth>=loaderBirth && gameBirth<=tick &&
            std::filesystem::path(launch::wide(field(game,"path",32767))).is_absolute(),"invalidGameProof");
    for(const auto& other:owners) {
        if(other.at("id")==ticket.at("id") || !other.contains("gameProof")) continue;
        const auto& assigned=other.at("gameProof").at("game");
        require(number(assigned,"pid")!=gamePid || decimal(assigned,"creationTimeText")!=gameBirth,"gameAlreadyBound");
    }
    // Keep minimal replay identifiers for this lease, including games that no
    // owner ever bound. An exited launch cannot receive another permit.
    auto& seen=ticket.at("closedLaunches");
    require(seen.size()<128,"launchLimit");
    for(const auto& prior:seen)
        require(prior.at("key")!=launch && prior.at("operationId")!=operation &&
                (prior.at("pid")!=gamePid || prior.at("birth")!=game.at("creationTimeText")),"replayedLaunch");
    seen.push_back({{"key",launch},{"operationId",operation},{"pid",gamePid},{"birth",game.at("creationTimeText")}});
    ticket["run"]=run;
    ticket["gameProof"]={{"binding",b},{"game",game},{"launchKey",launch},
                         {"loaderPid",loaderPid},{"loaderBirth",request.at("loaderBirth")}};
    ack["launchKey"]=launch;
    ack["phase"]="running";
}
void shape(const Json& message,const std::string& op) {
    constexpr std::string_view prefix[]={"protocol","version","op","id","instanceId","serverBootId","operationId","resourceId"};
    const auto exact=[&](std::initializer_list<std::string_view> more) {
        require(message.size()==std::size(prefix)+more.size(),"wrongFields");
        for(auto name:prefix) require(message.contains(name),"wrongFields");
        for(auto name:more) require(message.contains(name),"wrongFields");
    };
    if(op=="bridgeCheck" || op=="bridgeClaim") exact({});
    else if(op=="bridgeReady") exact({"leaseId","profile"});
    else if(op=="bridgeGame") exact({"binding","launchKey","game","loaderPid","loaderBirth"});
    else if(op=="bridgeExited") exact({"launchKey"});
    else if(op=="bridgeFinish") exact({"outcome"});
    else if(op=="bridgeHandoff") exact({"next"});
    else throw Refusal("unknownOperation");
}
}

bool sameManager(const Json& t,const launch::Peer& peer) {
    return sameProcess(t.at("delegation"),peer) &&
           samePath(launch::wide(field(t.at("registration"),"manager",2048)),peer.image);
}
void delegate(Json& t,const Json& d,Tick tick,const PeerLookup& identify,bool recovery) {
    fields(d,{"pid","creationTimeText","instanceId","serverBootId","operationId"});
    field(d,"instanceId");field(d,"serverBootId");field(d,"operationId");
    const auto birth=decimal(d,"creationTimeText");
    const auto pid=number(d,"pid");
    require(birth<=tick,"invalidPeerBirth");
    if(recovery) {
        // A replacement is return-only. It cannot revive an interrupted grant.
        require(t.at("state")=="recovery" && !settled(t) && !t.at("admission").at("resourceId").is_null(),
                "noRecoveryPending");
        const auto& old=t.at("delegation");
        require(old.at("instanceId")==d.at("instanceId") && old.at("operationId")!=d.at("operationId") &&
                old.at("serverBootId")!=d.at("serverBootId"),"recoveryIdentity");
        auto& revoked=t["revoked"];
        if(revoked.is_null()) revoked=Json::array();
        require(revoked.size()<32 && std::find(revoked.begin(),revoked.end(),d.at("operationId"))==revoked.end(),
                "delegationRetired");
        revoked.push_back(old.at("operationId"));
    } else {
        require(t.at("state")=="acquired" && !t.contains("delegation"),"alreadyDelegated");
        if(t.contains("incoming")) {
            const auto& initial=t.at("incoming");
            for(auto name:{"instanceId","serverBootId","pid","creationTimeText"})
                require(initial.at(name)==d.at(name),"handoffChanged");
            require(initial.at("operationId")!=d.at("operationId"),"delegationRetired");
        } else require(birth>=decimal(t,"granted"),"preexistingManager");
        t["admission"]={{"phase","delegated"},{"resourceId",nullptr},{"leaseId",nullptr},
                        {"profile",nullptr},{"launchKey",nullptr},{"lastExitedLaunchKey",nullptr}};
    }
    t["delegation"]=d;
    require(sameManager(t,identify(pid)),"wrongManager");
    t["bridgeHeartbeat"]=std::to_string(tick);
}

void bindGame(Json& t,const Json& binding) {
    require(t.at("state")=="acquired" && t.contains("gameProof") &&
            t.at("admission").at("phase")=="running","bridgeNotReady");
    const auto& proof=t.at("gameProof");
    require(binding==proof.at("binding"),"bindingMismatch");
    t["binding"]=binding;
    t["bound"]={{"game",proof.at("game")},{"launchKey",proof.at("launchKey")}};
}

Json Scheduler::bridge(const launch::Peer& peer,const Json& m,Tick tick) {
    const auto op=field(m,"op");
    shape(m,op);
    const auto resource=key(m,"resourceId",64);
    const auto id=key(m,"id");
    auto t=db_->delegated(id);
    require(t.contains("delegation") && sameManager(t,peer),"admissionUnavailable");
    for(auto k:{"operationId","serverBootId","instanceId"})
        require(m.at(k)==t.at("delegation").at(k),"admissionMismatch");
    auto& ack=t.at("admission");
    require(ack.at("resourceId").is_null() || ack.at("resourceId")==resource,"resourceChanged");
    const auto phase=field(ack,"phase");
    const bool active=t.at("state")=="acquired";
    const bool recovery=t.at("state")=="recovery";
    const auto save=[&](const std::string& event){
        t["bridgeHeartbeat"]=std::to_string(tick);
        db_->save(t,tick,event);
        return receipt(t);
    };
    if(op=="bridgeCheck") {
        if(active && !settled(t) && tick-decimal(t,"bridgeHeartbeat")>=second) return save("");
        return receipt(t);
    }
    if(op=="bridgeHandoff") {
        require(t.at("state")=="returning" && settled(t) && t.at("next")==key(m,"next"),"noOffer");
        t["transfer"]=std::to_string(tick);
        return save("handoffConfirmed");
    }
    require((active || recovery) && !settled(t),"noActiveAdmission");
    if(op=="bridgeFinish") {
        const auto outcome=field(m,"outcome");
        require(!ack.at("resourceId").is_null(),"claimRequired");
        if(outcome=="recovery") {
            interrupt(t,"bridgeRecovery");
            return save("bridgeRecovery");
        }
        require(outcome=="restored" || outcome=="persistent","invalidOutcome");
        require(ack.at("launchKey").is_null(),"gameStillBound");
        ack["phase"]=outcome;
        return save(outcome);
    }
    if(op=="bridgeExited") {
        const auto launch=field(m,"launchKey");
        require((phase=="running" || recovery) && ack.at("launchKey")==launch,"wrongLaunch");
        forgetGame(t);
        ack["lastExitedLaunchKey"]=launch;
        ack["launchKey"]=nullptr;
        if(active) ack["phase"]="ready";
        return save("bridgeExited");
    }
    require(active,"recoveryRequired");
    if(op=="bridgeClaim") {
        require(phase=="delegated","claimNotPending");
        for(const auto& other:db_->owners()) {
            if(other.at("id")==id || !other.contains("admission")) continue;
            require(other.at("admission").at("resourceId")!=resource,"resourceReserved");
        }
        ack["resourceId"]=resource;
        ack["phase"]="claimed";
    } else if(op=="bridgeReady") {
        require(phase=="claimed","claimRequired");
        ack["leaseId"]=key(m,"leaseId");
        ack["profile"]=field(m,"profile",256);
        ack["phase"]="ready";
    } else if(op=="bridgeGame") {
        require(phase=="ready","bridgeNotReady");
        validateGame(t,m,tick,db_->owners());
    } else throw Refusal("unknownOperation");
    return save(op);
}
} // namespace queue
