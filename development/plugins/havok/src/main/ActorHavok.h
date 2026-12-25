#pragma once
#include "AutotestPlugin.h"
#include <cmath>

namespace {
using namespace autotest::plugin;

struct ActorHavok {
    static void Describe(Json& reply)
    {
        reply={{"directShapes",true},{"contactConstraints",true},{"contactPoints",false},{"poseWindow",true}};
    }

    struct Boundary {
        std::uint64_t ns;
        std::uint32_t frame;
        RE::KNOCK_STATE_ENUM knock;
    };

    // Two boundary observations do not prove that animation, skinning and Havok are in phase.
    static Json PoseWindow(Boundary before, Boundary after, bool complete)
    {
        const bool stable = before.knock == after.knock;
        const bool frame = before.frame != 0 && before.frame == after.frame;
        const bool consistent = complete && stable && frame && before.ns && before.ns < after.ns;
        const auto first = static_cast<std::uint32_t>(before.knock);
        return {{"source","ActorState::GetKnockState"},{"clock","steady_clock"},
                {"startNs",before.ns},{"endNs",after.ns},
                {"frameBefore",before.frame ? Json(before.frame) : Json(nullptr)},
                {"frameAfter",after.frame ? Json(after.frame) : Json(nullptr)},
                {"knockStateBefore",first},{"knockStateAfter",static_cast<std::uint32_t>(after.knock)},
                {"knockStateStable",stable},{"frameStable",frame},{"traversalComplete",complete},
                {"consistent",consistent},{"knockState",consistent ? Json(first) : Json(nullptr)}};
    }

    static Json Vector(const RE::hkVector4& v, float scale=1)
    {
        Json out=Json::array();
        for(int i=0;i<3;++i) {
            const auto x=v.quad.m128_f32[i]*scale;
            if(!std::isfinite(x)) return nullptr;
            out.push_back(x);
        }
        return out;
    }

    // Both rotations are rows, acting on column vectors. Havok stores columns.
    static Json BodyWorld(const RE::hkTransform& t, float scale)
    {
        auto translation = Vector(t.translation, scale);
        if (translation.is_null()) return nullptr;
        const auto& r = t.rotation;
        Json rows = Json::array();
        for (int i=0; i<3; ++i) {
            const float x=r.col0.quad.m128_f32[i], y=r.col1.quad.m128_f32[i], z=r.col2.quad.m128_f32[i];
            if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) return nullptr;
            rows.push_back(Json::array({x,y,z}));
        }
        return {{"translation",std::move(translation)}, {"rotation",std::move(rows)}};
    }

    static Json NodeWorld(const RE::NiTransform& t)
    {
        const auto& p=t.translate;
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) ||
            !std::isfinite(t.scale)) return nullptr;
        for (const auto& row : t.rotate.entry)
            for (float v : row) if (!std::isfinite(v)) return nullptr;
        return {{"translation",{p.x,p.y,p.z}}, {"rotation",t.rotate.entry}, {"scale",t.scale}};
    }

    static Json Endpoint(const RE::hkTransform& t,const RE::hkVector4& v,float scale)
    {
        const auto& r=t.rotation;
        RE::hkVector4 w=t.translation;
        for(int i=0;i<3;++i)
            w.quad.m128_f32[i]+=r.col0.quad.m128_f32[i]*v.quad.m128_f32[0]+
                r.col1.quad.m128_f32[i]*v.quad.m128_f32[1]+r.col2.quad.m128_f32[i]*v.quad.m128_f32[2];
        return Vector(w,scale);
    }

    static Json Shape(const RE::hkpShape* shape,const RE::hkTransform* pose,float scale)
    {
        if(!shape) return {{"status","unavailable"},{"reason","missing_shape"}};
        const auto type=shape->type;
        if(type!=RE::hkpShapeType::kCapsule && type!=RE::hkpShapeType::kSphere)
            return {{"status","unavailable"},{"reason","unsupported_direct_shape"},{"typeId",static_cast<int>(type)}};
        const auto radius=static_cast<const RE::hkpConvexShape*>(shape)->radius;
        if(type==RE::hkpShapeType::kSphere) return Geometry(radius,pose,scale,nullptr,nullptr);
        const auto& cap=*static_cast<const RE::hkpCapsuleShape*>(shape);
        return Geometry(radius,pose,scale,&cap.vertexA,&cap.vertexB);
    }

    static Json Geometry(float rawRadius,const RE::hkTransform* pose,float scale,
                         const RE::hkVector4* a,const RE::hkVector4* b)
    {
        const auto radius=rawRadius*scale;
        if(!std::isfinite(radius)||radius<=0) return {{"status","unavailable"},{"reason","invalid_radius"}};

        Json result={{"status","available"},{"radiusGameUnits",radius},{"space",pose?"world":"body_local"}};
        if(a&&b) {
            result["kind"]="capsule";
            result["a"]=pose?Endpoint(*pose,*a,scale):Vector(*a,scale);
            result["b"]=pose?Endpoint(*pose,*b,scale):Vector(*b,scale);
            if (pose) {
                result["localA"]=Vector(*a,scale);
                result["localB"]=Vector(*b,scale);
            }
            if(result["a"].is_null()||result["b"].is_null()) result["status"]="unavailable";
        } else {
            result["kind"]="sphere";
            result["center"]=pose?Vector(pose->translation,scale):Json::array({0,0,0});
            if(result["center"].is_null()) result["status"]="unavailable";
        }
        return result;
    }

    // A contact constraint is evidence of a Havok pair. It does not by
    // itself prove penetration, nonzero impulse or a callback in this frame.
    static Json Constraints(RE::hkpRigidBody& body)
    {
        Json pairs=Json::array();
        // CommonLib declares hkSmallArray without public accessors. Take a
        // bounded copy of its header under the world lock (Win64 SDK layout).
        struct Header {
            RE::hkConstraintInternal* data;
            std::uint16_t size,flags;
            std::uint32_t pad;
        } m{};
        static_assert(sizeof(m)==sizeof(body.constraintsMaster) && offsetof(Header,size)==8);
        std::memcpy(&m,&body.constraintsMaster,sizeof(m));
        if(m.size>(m.flags&0x3fff)) return nullptr;
        const auto& s=body.constraintsSlave;
        if(m.size>128||s.size()>128||(m.size&&!m.data)||(s.size()&&!s.data())) return nullptr;
        auto add=[&](RE::hkpConstraintInstance* c) {
            if(!c||!c->data||c->data->GetType()!=RE::hkpConstraintData::kContact) return;
            if(c->entities[0]!=&body&&c->entities[1]!=&body) return;
            auto* other=c->entities[c->entities[0]==&body?1:0];
            if(other&&other->world==body.world) pairs.push_back(other->uid);
        };
        for(unsigned i=0;i<m.size;++i) add(m.data[i].constraint);
        for(auto* c:s) add(c);
        return pairs;
    }

    static const char* Read(Json& reply,const ActorView& view)
    {
        auto* wrapper=view.cell.GetbhkWorld();
        if(!wrapper) return "third_person_world_unavailable";
        const float scale=RE::bhkWorld::GetWorldScaleInverse(),factor=RE::bhkWorld::GetWorldScale();
        if(!(scale>0&&factor>0&&std::abs(scale*factor-1)<0.001f)) return "scale_unavailable";
        reply["gameUnitsPerHavokUnit"]=scale;
        reply["perspective"]="third-person";
        reply["shapeUnits"]="skyrim_engine_units";
        reply["rotationConvention"]="row_major_times_column";
        reply["absenceProven"]=false;
        auto& rows=reply["bodies"]=Json::array();
        bool truncated=false;
        unsigned visited=0;
        Boundary before{}, after{};
        const auto* state = view.actor.AsActorState();
        {
            RE::BSReadLockGuard guard(wrapper->worldLock);
            auto* world=wrapper->GetWorld1();
            if(!world) return "world_unavailable";
            auto visit=[&](auto&& self,RE::NiAVObject* obj,unsigned depth)->void {
                if(!obj||truncated) return;
                if(++visited>4096||depth>96||rows.size()>=128){truncated=true;return;}
                if(auto* collision=obj->collisionObject.get()) if(auto* col=skyrim_cast<RE::bhkCollisionObject*>(collision)) {
                    auto* rb=col->body ? skyrim_cast<RE::bhkRigidBody*>(col->body.get()) : nullptr;
                    auto* body=rb?static_cast<RE::hkpRigidBody*>(rb->referencedObject.get()):nullptr;
                    if(body) {
                        const auto* name=obj->name.c_str();
                        Json row={{"node",name?name:""},{"shape",nullptr},{"contactConstraintPartnerUids",nullptr}};
                        row["nodeWorld"]=NodeWorld(obj->world);
                        row["nodeLocalScale"]=std::isfinite(obj->local.scale)?Json(obj->local.scale):Json(nullptr);
                        row["bodyWorld"]=nullptr;
                        if(body->world && body->world!=world) {
                            row["membership"]="other_world";
                        } else {
                            const bool attached=body->world==world;
                            row["membership"]=attached?"cell_world":"detached";
                            row["collisionLayer"]=static_cast<unsigned>(body->collidable.GetCollisionLayer());
                            row["shape"]=Shape(body->collidable.shape,attached?&body->motion.motionState.transform:nullptr,scale);
                            if(attached) {
                                row["bodyWorld"]=BodyWorld(body->motion.motionState.transform,scale);
                                row["bodyUid"]=body->uid;
                                row["velocityGameUnitsPerSecond"]=Vector(body->motion.linearVelocity,scale);
                                row["contactConstraintPartnerUids"]=Constraints(*body);
                            }
                        }
                        rows.push_back(std::move(row));
                    }
                }
                if(auto* branch=obj->AsNode()) for(auto& child:branch->GetChildren()) {
                    if(truncated) break;
                    self(self,child.get(),depth+1);
                }
            };
            before = {MonotonicNs(), Frame(), state->GetKnockState()};
            std::atomic_signal_fence(std::memory_order_seq_cst);
            visit(visit,&view.root,0);
            std::atomic_signal_fence(std::memory_order_seq_cst);
            after.knock = state->GetKnockState();
            after.frame = Frame();
            after.ns = MonotonicNs();
        }
        reply["poseWindow"] = PoseWindow(before, after, !truncated && !rows.empty());
        reply["truncated"]=truncated;
        reply["bodyStatus"]=rows.empty()?"unavailable":truncated?"partial":"available";
        return nullptr;
    }
};
}
