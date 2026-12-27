#pragma once
#include "ActorHavok.h"
#include "Mesh.h"
#include <format>
#include <string>

namespace geometry {
using namespace autotest::plugin;
using Transform = RE::NiTransform;

struct Selection {
    std::string name,contains,path;
    std::vector<unsigned> indices;
    std::vector<std::string> nodes;
    bool first=false, topology=false, havok=false;

    bool selected() const { return !name.empty() || !contains.empty() || !path.empty(); }
    bool matches(std::string_view label, std::string_view route) const
    {
        return (name.empty() || label==name) && (contains.empty() || label.find(contains)!=label.npos)
            && (path.empty() || route==path);
    }

    bool parse(const Json& request)
    {
        if (request.is_null()) return true;
        if (!request.is_object()) return false;
        for (auto& [key,v]:request.items()) {
            if (key=="perspective") {
                if (v!="third-person" && v!="first-person") return false;
                first=v=="first-person";
            } else if (key=="indices") {
                if (!v.is_array() || v.size()>maxPoints) return false;
                for (const auto& value:v) {
                    if (!value.is_number_unsigned() || value.get<std::uint64_t>()>=65535) return false;
                    const auto index=value.get<unsigned>();
                    if (std::ranges::find(indices,index)!=indices.end()) return false;
                    indices.push_back(index);
                }
            } else if (key=="nodes") {
                if (!v.is_array() || v.size()>32) return false;
                for (auto& node:v) {
                    if (!node.is_string()) return false;
                    auto& s=node.get_ref<const std::string&>();
                    if (s.empty() || s.size()>255 || s.find('\0')!=s.npos ||
                        std::ranges::find(nodes,s)!=nodes.end()) return false;
                    nodes.push_back(s);
                }
            } else if (key=="name" || key=="contains" || key=="path") {
                if (!v.is_string()) return false;
                const auto& s=v.get_ref<const std::string&>();
                if (s.empty() || s.size()>(key=="path"?512:255) || s.find('\0')!=s.npos) return false;
                (key=="name" ? name : key=="contains" ? contains : path)=s;
            } else if ((key=="topology" || key=="includeHavok") && v.is_boolean()) {
                (key=="topology" ? topology : havok)=v.get<bool>();
            } else return false;
        }
        return !(first && havok) && (selected() || (indices.empty() && !topology));
    }
};

inline std::string label(const RE::NiAVObject& node)
{
    const char* s=node.name.c_str();
    if (!s) return {};
    const auto n=strnlen_s(s,256);
    check(n<256,"object_name_too_long");
    return {s,n};
}

// As in CLAW PhysicsRuntime, a skinned BSTriShape may leave both inline
// counts at zero. Keep the two sources distinct and reject disagreements.
// A zero-length dismember section keeps its original index but owns no stream.
inline bool emptySection(const RE::NiSkinPartition::Partition& p)
{
    return !p.vertices && !p.triangles && !p.numBones && !p.strips;
}

struct Extent {
    unsigned vertices,triangles;
    const char* source="BSTriShape";

    bool fromPartitions(unsigned count,std::span<const RE::NiSkinPartition::Partition> parts)
    {
        if (!count || count>65535 || (vertices && vertices!=count) ||
            parts.empty() || parts.size()>maxPartitions) return false;
        unsigned faces=0;
        for (const auto& part:parts) {
            if (emptySection(part)) continue;
            if (part.strips || !part.triangles || !part.triList || part.triangles>maxTriangles-faces)
                return false;
            faces+=part.triangles;
        }
        if (!faces || (triangles && triangles!=faces)) return false;
        *this={count,faces,"NiSkinPartition"};
        return true;
    }
};

inline bool partitionExtent(Extent& size, const RE::NiSkinPartition* part)
{
    return part && part->partitions.data() && part->numPartitions && part->numPartitions<=maxPartitions &&
           size.fromPartitions(part->vertexCount,{part->partitions.data(),part->numPartitions});
}

struct Scene {
    unsigned visited=0;
    bool truncated=false;
    Json matches=Json::array();
    Json nodes=Json::array();
    RE::NiPointer<RE::BSTriShape> shape;

    void visit(RE::NiAVObject* node, const Selection& query, std::string path="0",
               unsigned depth=0, bool hidden=false)
    {
        if (!node || truncated) return;
        if (++visited>4096 || depth>96 || path.size()>512) { truncated=true; return; }
        hidden=hidden || node->GetAppCulled();
        if (!query.nodes.empty() && node->name.c_str() &&
            std::ranges::find(query.nodes,node->name.c_str())!=query.nodes.end()) {
            if (nodes.size()>=64) { truncated=true; return; }
            Json row={{"name",label(*node)},{"path",path},{"world",ActorHavok::NodeWorld(node->world)},
                      {"local",ActorHavok::NodeWorld(node->local)},{"parent",nullptr}};
            if (auto* parent=node->parent)
                row["parent"]={{"name",label(*parent)},{"world",ActorHavok::NodeWorld(parent->world)}};
            nodes.push_back(std::move(row));
        }
        if (auto* mesh=node->AsTriShape()) {
            const auto name=label(*mesh);
            if (query.matches(name,path)) {
                if (matches.size()>=128) { truncated=true; return; }
                const auto& data=mesh->GetTrishapeRuntimeData();
                const auto skin=mesh->GetGeometryRuntimeData().skinInstance;
                Extent size{data.vertexCount,data.triangleCount};
                if (skin && (!size.vertices || !size.triangles)) {
                    const auto partition=skin->skinPartition;
                    if (!partitionExtent(size,partition.get())) size.source="unavailable";
                }
                matches.push_back({{"name",name},{"path",path},{"appCulled",hidden},
                    {"vertexCount",size.vertices},{"triangleCount",size.triangles},{"countSource",size.source},
                    {"inlineVertices",data.vertexCount},{"inlineTriangles",data.triangleCount},
                    {"dynamic",mesh->AsDynamicTriShape()!=nullptr},{"skinned",bool(skin)}});
                if (query.selected() && matches.size()==1) shape=RE::NiPointer<RE::BSTriShape>{mesh};
            }
        }
        if (auto* branch=node->AsNode()) {
            unsigned index=0;
            for (auto& child:branch->GetChildren()) {
                if (truncated || index>=4096) { truncated=true; break; }
                if (child) visit(child.get(),query,path+"."+std::to_string(index),depth+1,hidden);
                ++index;
            }
        }
    }
};

inline Rows matrix(const Transform& t)
{
    Rows m;
    for (int row=0; row<3; ++row)
        for (int col=0; col<3; ++col) m[4*row+col]=t.rotate.entry[row][col]*t.scale;
    m[3]=t.translate.x; m[7]=t.translate.y; m[11]=t.translate.z;
    check(finite(m),"nonfinite_transform");
    return m;
}

// Copy transforms on the same game-thread callback as the geometry selection.
// Never infer a draw from NiSkinInstance.frameID or node visibility.
struct Bone {
    std::string name;
    Transform world, bind, node;
    RE::NiPointer<RE::NiAVObject> source;
    const Transform* worldSource=nullptr;
};

struct Pose {
    std::vector<Bone> bones;
    std::vector<std::optional<Rows>> matrices;
    Transform rootParentToSkin;

    void read(const RE::NiSkinInstance& skin)
    {
        const auto data=skin.skinData;
        check(data!=nullptr,"missing_skin_data");
        const auto n=data->GetBoneCount();
        check(n && n<=maxBones && data->GetBoneDataAddress(0),"invalid_skin_data");
        rootParentToSkin=data->rootParentToSkin;
        matrix(rootParentToSkin);
        // A missing node leaves a hole in the original NiSkinData index space.
        // Never follow a transform pointer without a live owning node.
        bones.resize(n);
        matrices.resize(n);
        for (unsigned i=0;i<n;++i) {
            auto& row=bones[i];
            row.bind=data->GetBoneDataSkinToBone(i);
            matrix(row.bind);
            row.worldSource=skin.boneWorldTransforms ? skin.boneWorldTransforms[i] : nullptr;
            if (!skin.bones || !skin.bones[i]) continue;
            row.source.reset(skin.bones[i]);
            row.name=label(*row.source);
            row.node=row.source->world;
            matrix(row.node);
            if (!row.worldSource) continue;
            row.world=*row.worldSource;
            matrices[i]=matrix(row.world*row.bind);
        }
        check(skin.skinData.get()==data.get() && data->GetBoneCount()==n,"skin_changed");
    }

    bool stable(const RE::NiSkinInstance& skin) const
    {
        if (bones.empty() || !skin.skinData ||
            skin.skinData->GetBoneCount()!=bones.size() || skin.skinData->rootParentToSkin!=rootParentToSkin)
            return false;
        for (unsigned i=0;i<bones.size();++i) {
            auto& b=bones[i];
            if ((skin.bones?skin.bones[i]:nullptr)!=b.source.get() ||
                (skin.boneWorldTransforms?skin.boneWorldTransforms[i]:nullptr)!=b.worldSource ||
                (b.source && b.source->world!=b.node) || (matrices[i] && *b.worldSource!=b.world) ||
                b.bind!=skin.skinData->GetBoneDataSkinToBone(i)) return false;
        }
        return true;
    }

    void write(Json& out) const
    {
        out["rootParentToSkin"]=ActorHavok::NodeWorld(rootParentToSkin);
        auto& rows=out["bones"]=Json::array();
        auto& missingNodes=out["missingBoneNodes"]=Json::array();
        auto& missingWorld=out["missingBoneWorldTransforms"]=Json::array();
        unsigned complete=0;
        for (unsigned i=0;i<bones.size();++i) {
            auto& b=bones[i];
            Json row={{"index",i},{"name",nullptr},{"world",nullptr},{"skinToWorldRows",nullptr},
                      {"skinToBone",ActorHavok::NodeWorld(b.bind)},{"nodeWorldMatches",nullptr}};
            if (!b.source) missingNodes.push_back(i);
            else row["name"]=b.name;
            if (!b.worldSource) missingWorld.push_back(i);
            if (matrices[i]) {
                ++complete;
                row["world"]=ActorHavok::NodeWorld(b.world);
                row["skinToWorldRows"]=*matrices[i];
                row["nodeWorldMatches"]=b.node==b.world;
            }
            if (b.source && (!matrices[i] || b.node!=b.world)) row["nodeWorld"]=ActorHavok::NodeWorld(b.node);
            rows.push_back(std::move(row));
        }
        out["transformCount"]=complete;
        out["skinStatus"]=complete==bones.size()?"available":"partial";
        if (complete!=bones.size()) out["skinReason"]="incomplete_bone_slots";
    }
};

class TryLock {
    CRITICAL_SECTION* held=nullptr;
public:
    explicit TryLock(REX::W32::CRITICAL_SECTION* cs)
    {
        static_assert(sizeof(*cs)==sizeof(CRITICAL_SECTION));
        auto* native=reinterpret_cast<CRITICAL_SECTION*>(cs);
        if (native && TryEnterCriticalSection(native)) held=native;
    }
    TryLock(const TryLock&)=delete;
    ~TryLock() { if (held) LeaveCriticalSection(held); }
    explicit operator bool() const { return held!=nullptr; }
};

// Only the supported flat runtime has a skin lock. Cross-VR headers expose
// the common prefix and omit this member. VR has no critical section here.
inline REX::W32::CRITICAL_SECTION* skinLock(RE::NiSkinInstance* skin)
{
    if (!skin || REL::Module::IsVR()) return nullptr;
    return &REL::RelocateMember<REX::W32::CRITICAL_SECTION>(skin,0x60,0x60);
}
}
