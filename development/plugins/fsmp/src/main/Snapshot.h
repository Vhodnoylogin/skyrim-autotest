#pragma once
#include "Solver.h"
#include <unordered_map>

namespace observer {
using namespace autotest::plugin;

struct Binding {
    std::uint32_t form,handle,cell;
    std::uint64_t epoch;
    Key root,first;
    bool operator==(const Binding&) const = default;
};
struct Slot {
    Binding subject{};
    std::uint64_t start{},last{};
};
struct Label {
    std::uint32_t form,handle;
    std::string node;
    bool first;
};
using Labels=std::unordered_map<Key,Label>;

// Resolve a provider's node and skeleton by equality against the *current* tree.
// Never follow a pointer captured from the solver thread.
inline bool identify(Labels& labels,const Capture& capture,const Binding& subject,bool first,unsigned& matches)
{
    auto* actor=RE::TESForm::LookupByID<RE::Actor>(subject.form);
    if(!actor || actor->IsDeleted() || actor->IsDisabled() ||
       actor->GetHandle().native_handle()!=subject.handle) return false;
    auto* cell=actor->GetParentCell();
    if(!cell || !cell->IsAttached() || cell->GetFormID()!=subject.cell) return false;
    auto* root=first ? actor->Get3D(true) : actor->loadedData ? actor->loadedData->data3D.get() : nullptr;
    if(!first && !root) root=actor->Get3D(false);
    if(!root || key(root)!=(first?subject.first:subject.root)) return false;
    auto* npc=root->GetObjectByName(RE::BSFixedString{"NPC"});
    auto* alt=root->GetObjectByName(RE::BSFixedString{"NPC Root [Root]"});
    std::unordered_multimap<Key,Key> wanted;
    for (unsigned i=0;i<capture.count;++i) {
        const auto& b=capture.bodies[i];
        if (b.owner.skeleton && (b.owner.skeleton==key(npc) || b.owner.skeleton==key(root) ||
                                 b.owner.skeleton==key(alt)))
            wanted.emplace(b.owner.node,b.id);
    }
    if(wanted.empty()) return true;
    matches+=static_cast<unsigned>(wanted.size());
    unsigned visits=0;
    auto walk=[&](auto&& self,RE::NiAVObject* node,unsigned depth)->bool {
        if (!node) return true;
        if (++visits>8192 || depth>128) return false;
        const auto range=wanted.equal_range(key(node));
        for (auto it=range.first; it!=range.second; ++it) {
            const char* name=node->name.c_str();
            if (!name || !*name || !labels.emplace(it->second,
                Label{subject.form,subject.handle,name,first}).second) return false;
        }
        if(auto* branch=node->AsNode()) for(auto& child:branch->GetChildren())
            if (!self(self,child.get(),depth+1)) return false;
        return true;
    };
    return walk(walk,root,0);
}

inline Json pose(const Pose& p)
{
    return {{"translation",p.position},{"rotation",p.basis},{"linearVelocity",p.linear},{"angularVelocity",p.angular}};
}
inline Json label(const Label& l)
{
    return {{"actor",l.form},{"runtimeHandle",l.handle},{"node",l.node},
            {"perspective",l.first?"first-person":"third-person"}};
}
inline Json shape(const Body& b)
{
    Json result={{"typeId",b.type},{"localScaling",b.scale}};
    switch(b.type) {
    case SPHERE_SHAPE_PROXYTYPE: result.update({{"kind","sphere"},{"radius",b.radius}});break;
    case CAPSULE_SHAPE_PROXYTYPE:
        result.update({{"kind","capsule"},{"radius",b.radius},{"halfHeight",b.halfHeight},{"upAxis",b.upAxis}});
        break;
    case BOX_SHAPE_PROXYTYPE: result.update({{"kind","box"},{"halfExtents",b.halfExtents}});break;
    case EMPTY_SHAPE_PROXYTYPE: result["kind"]="empty";break;
    default:result["kind"]="unsupported";break;
    }
    return result;
}

inline const Body* sameBody(const Capture& before,const Body& b)
{
    for (unsigned j=0;j<before.count;++j) {
        const auto& prior=before.bodies[j];
        if(prior.id==b.id && prior.owner.node==b.owner.node && prior.owner.skeleton==b.owner.skeleton)
            return &prior;
    }
    return nullptr;
}

inline Json stamp(const Capture& c)
{
    return {{"renderFrame",c.frame?Json(c.frame):Json(nullptr)},{"observedNs",c.ns},{"timeStep",c.dt}};
}

inline void render(Json& out,const Step& step,const Labels& labels,std::uint32_t target,bool diagnostic)
{
    const auto& after=step.after;
    out["pre"]=stamp(step.before);
    out["post"]=stamp(after);
    out["step"]=step.sequence;
    out["solverBodyCount"]=after.count+after.unresolved;
    out["unresolvedBodies"]=after.unresolved;
    bool partial=step.before.truncated || after.truncated;
    auto& rows=out["bodies"]=Json::array();
    for(unsigned i=0;i<after.count;++i) {
        const auto& b=after.bodies[i];
        const auto it=labels.find(b.id);
        if(it==labels.end() || it->second.form!=target) continue;
        if(rows.size()>=128) {partial=true;break;}
        auto row=label(it->second);
        const auto* pre=sameBody(step.before,b);
        if(!pre) partial=true;
        row.update({{"bodyIndex",i},{"pre",pre?pose(pre->pose):Json(nullptr)},{"post",pose(b.pose)},
                    {"inverseMass",b.invMass},{"mass",b.invMass>0?Json(1.f/b.invMass):Json(nullptr)},
                    {"inverseLocalInertia",b.invInertia},{"linearDamping",b.linearDamping},
                    {"angularDamping",b.angularDamping},{"friction",b.friction},{"restitution",b.restitution},
                    {"collisionFlags",b.flags},{"filterGroup",b.group},{"filterMask",b.mask},{"shape",shape(b)}});
        if(diagnostic) row.update({{"gravityFactor",b.owner.gravityFactor},{"windFactor",b.owner.windFactor}});
        rows.push_back(std::move(row));
    }
    out["bodyCount"]=rows.size();
    auto& links=out["constraints"]=Json::array();
    const auto relevant=[&](Key k){return labels.contains(k) && labels.at(k).form==target;};
    const auto participant=[&](Key k) {
        if(!labels.contains(k)) return Json(nullptr);
        auto result=label(labels.at(k));
        for(unsigned i=0;i<after.count;++i) if(after.bodies[i].id==k) {result["bodyIndex"]=i;break;}
        return result;
    };
    for(unsigned i=0;i<step.linkCount;++i) {
        const auto& b=step.links[i];
        if(!relevant(b.a) && !relevant(b.b)) continue;
        Json link={{"a",participant(b.a)},{"b",participant(b.b)},{"type",b.type},{"enabled",b.enabled}};
        if(b.type==D6_SPRING_2_CONSTRAINT_TYPE)
            link.update({{"lower",b.lower},{"upper",b.upper},{"springEnabled",b.spring},
                         {"damping",b.damping},{"stiffness",b.stiffness},{"stopERP",b.stopErp}});
        links.push_back(std::move(link));
    }
    out["status"]=rows.empty()?"no_bound_bodies":partial?"partial":"observed";
    out["truncated"]=partial;
    if (!diagnostic) return;
    const auto& solved=step.contacts;
    out["substeps"]=solved.substeps;
    out["contactsDropped"]=solved.dropped;
    auto& contacts=out["contacts"]=Json::array();
    bool unknownEndpoint=false;
    for(unsigned i=0;i<solved.count && i<fsmp_probe::capacity;++i) {
        const auto& p=solved.points[i];
        if(!relevant(p.a) && !relevant(p.b)) continue;
        unknownEndpoint|=!labels.contains(p.a) || !labels.contains(p.b);
        contacts.push_back({{"a",participant(p.a)},{"b",participant(p.b)},{"substep",p.substep},
                            {"pointA",p.pointA},{"pointB",p.pointB},{"normalOnB",p.normalB},
                            {"signedDistance",p.distance},{"appliedImpulseField",p.appliedImpulse}});
    }
    out["contactStatus"]=!solved.substeps || rows.empty()?"unavailable":
        partial || unknownEndpoint || solved.dropped || after.unresolved?"partial":contacts.empty()?"no_matching_points":"observed";
}
}
