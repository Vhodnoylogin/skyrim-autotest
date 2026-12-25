#include "Buffers.h"
#ifdef AUTOTEST_GEOMETRY_PASS
#include "../diagnostic/Pass.h"
#endif

namespace geometry {
using Boundary=ActorHavok::Boundary;

inline Boundary boundary(const ActorView& view)
{
    return {MonotonicNs(),Frame(),view.actor.AsActorState()->GetKnockState()};
}

inline Json result(const Selection& query)
{
    return {{"status","unavailable"},{"reason",""},{"matchCount",0},
            {"skinStatus","unavailable"},{"boneCount",0},{"transformCount",0},{"cacheStatus","unavailable"},
            {"vertexStatus",query.indices.empty()?"not_requested":"unavailable"},{"vertexSamples",0},
            {"topologyStatus",query.topology?"unavailable":"not_requested"},
            {"perspective",query.first?"first-person":"third-person"},
            {"units","skyrim_engine_units"},{"rotationConvention","row_major_times_column"},
            {"origin","engine_world"},{"nifCorrespondence","unverified"},
            {"drawObserved",false},{"renderPass",nullptr},{"eye",nullptr},{"gpuPostSkinObserved",false},
            {"sameFrameHavok",false},{"poseSource","NiSkinInstance.boneWorldTransforms"}};
}

struct Capture {
    RE::NiPointer<RE::NiSkinInstance> skin;
    RE::NiPointer<RE::NiSkinData> data;
    RE::NiPointer<RE::NiSkinPartition> partition;
    Transform world;
    Pose pose;
    Buffers buffers;
    Cache cache;
    const char* lockStatus="not_requested";
    std::string streamError,poseError;
    bool cacheAttempt=false;

    void read(RE::BSTriShape& shape,const Selection& q)
    {
        world=shape.world;
        matrix(world);
        skin=shape.GetGeometryRuntimeData().skinInstance;
        if (skin) {
            data=skin->skinData;
            partition=skin->skinPartition;
            try { pose.read(*skin); }
            catch (const std::runtime_error& e) { pose={}; poseError=e.what(); }
        }
        if (!skin && q.indices.empty() && !q.topology) return;
        auto* renderer=RE::BSGraphics::Renderer::GetSingleton();
        TryLock rendererLease(renderer?&renderer->GetLock():nullptr);
        if (!rendererLease) { lockStatus="renderer_busy"; return; }
        auto* lock=skinLock(skin.get());
        TryLock skinLease(lock);
        if (lock && !skinLease) { lockStatus="skin_busy"; return; }
        lockStatus=lock?"renderer_then_skin":"renderer";
        if (skin) {
            cacheAttempt=true;
            cache.copy(*skin,static_cast<unsigned>(pose.bones.size()));
        }
        if (!q.indices.empty() || q.topology) {
            try { buffers.read(shape,q,skin.get()); }
            catch (const std::runtime_error& e) { streamError=e.what(); }
        }
    }

    bool stable(RE::BSTriShape& shape) const
    {
        return shape.world==world && shape.GetGeometryRuntimeData().skinInstance.get()==skin.get() &&
               (!skin || (skin->skinData.get()==data.get() && skin->skinPartition.get()==partition.get() &&
                          (pose.bones.empty() || pose.stable(*skin))));
    }

    void write(Json& out,const Selection& q,std::uint32_t frame)
    {
        out["status"]="available";
        out["world"]=ActorHavok::NodeWorld(world);
        out["bufferLock"]=lockStatus;
        out["skinFrameID"]=skin ? Json(skin->frameID) : Json(nullptr);
        if (skin && !pose.bones.empty()) {
            out["boneCount"]=pose.bones.size();
            pose.write(out);
        } else if (!skin) out["skinStatus"]="not_skinned";
        else out["skinReason"]=poseError;
        if (cacheAttempt) cache.write(out,frame);
        if (q.indices.empty() && !q.topology) return;
        if (!streamError.empty()) out["streamReason"]=streamError;
        else if (!buffers.count) out["streamReason"]=lockStatus;
        else buffers.write(out,q,pose,world,static_cast<bool>(skin));
    }
};

struct Observer {
#ifdef AUTOTEST_GEOMETRY_PASS
    static void OnMessage(const Message& m) { pass::install(m); }
    static void Reset() { pass::reset(); }
#endif
    static void Describe(Json& out)
    {
        out={{"geometry",true},{"maxIndices",maxPoints},{"maxBones",maxBones},{"maxNodes",32},
             {"scenePose",true},{"havok",true},{"draw",false},{"gpuPostSkin",false}};
#ifdef AUTOTEST_GEOMETRY_PASS
        out["lightingPass"]=pass::availability;
#endif
    }

    static const char* Read(Json& reply,const ActorView& view,const Json& selection)
    {
        Selection q;
        if (!q.parse(selection)) return "invalid_geometry_selection";
        auto& out=reply["geometry"]=result(q);
        reply["truncated"]=false;
        reply["bodyStatus"]="not_requested";
        const auto start=boundary(view);
        Scene scene;
        Capture capture;
        bool complete=false;
        auto getRoot=[&]() -> RE::NiAVObject* {
            if (q.first) return view.actor.GetFormID()==0x14 ? view.actor.Get3D(true) : nullptr;
            auto* loaded=view.actor.loadedData ? view.actor.loadedData->data3D.get() : nullptr;
            return loaded ? loaded : view.actor.Get3D(false);
        };
        RE::NiPointer<RE::NiAVObject> root{getRoot()};
        try {
            check(root && (q.first ? root.get()!=&view.root : root.get()==&view.root),"perspective_unavailable");
            const Transform rootWorld=root->world;
            out["rootWorld"]=ActorHavok::NodeWorld(rootWorld);
            scene.visit(root.get(),q);
            out["matchCount"]=scene.matches.size();
            out["matches"]=std::move(scene.matches);
            out["nodes"]=std::move(scene.nodes);
            out["visited"]=scene.visited;
            check(!scene.truncated,"traversal_limit");
            if (q.selected() && out["matchCount"]==1) capture.read(*scene.shape,q);
            // Renderer/skin locks are always released before acquiring Havok.
            if (q.havok) {
                if (const auto* error=ActorHavok::Read(reply,view)) {
                    reply["bodyStatus"]="unavailable";
                    reply["bodyReason"]=error;
                }
            }
            check(root.get()==getRoot() && root->world==rootWorld && view.actor.GetParentCell()==&view.cell &&
                  view.actor.GetHandle().native_handle()==view.handle,"actor_or_root_changed");
            if (q.selected()) {
                check(scene.shape.get()!=nullptr,"shape_not_found");
                check(out["matchCount"]==1,"ambiguous_shape");
            }
            check(!scene.shape || capture.stable(*scene.shape),"pose_or_skin_changed");
            complete=true;
        } catch (const std::runtime_error& e) {
            out["reason"]=e.what();
        }
        const auto end=boundary(view);
        reply["truncated"]=scene.truncated || reply["truncated"]==true;
        out["window"]=ActorHavok::PoseWindow(start,end,complete);
        if (complete) {
            if (scene.shape) capture.write(out,q,start.frame);
            else out["status"]="inventory";
            if (q.havok && out["window"]["consistent"]==true && reply["bodyStatus"]=="available")
                out["sameFrameHavok"]=reply.at("poseWindow").at("consistent")==true &&
                                      reply.at("poseWindow").at("frameBefore")==start.frame;
#ifdef AUTOTEST_GEOMETRY_PASS
            if (scene.shape) pass::sample(out,view,*root,*scene.shape,q.first);
#endif
        }
        return nullptr;
    }
};
}

AUTOTEST_PLUGIN(geometry::Observer)
