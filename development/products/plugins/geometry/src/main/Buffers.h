#pragma once
#include "Scene.h"

namespace geometry {
struct Partition {
    unsigned count,faces;
    bool mapped;
    std::vector<std::uint16_t> bones;
    std::vector<int> local;
};

inline Layout layoutOf(RE::BSGraphics::VertexDesc desc)
{
    using V=RE::BSGraphics::Vertex;
    return {desc.GetSize(),desc.GetAttributeOffset(V::VA_POSITION),
            desc.GetAttributeOffset(V::VA_SKINNING),static_cast<unsigned>(desc.GetFlags())};
}

struct Buffers {
    std::vector<Partition> partitions;
    std::vector<Vertex> points;
    Topology topology;
    Layout layout{};
    unsigned count=0;
    std::string pointError, faceError;

    void readPoints(const Selection& query, const RE::BSGraphics::TriShape* stream, bool skinned)
    {
        check(stream && stream->rawVertexData,"cpu_vertex_buffer_absent");
        auto desc=layoutOf(stream->vertexDesc);
        check(desc.valid() && desc.skinned()==skinned,"unsupported_vertex_descriptor");
        const std::size_t extent=count*desc.stride;
        // BSTriShape partitions use the global stream. If a D3D buffer is
        // attached, its size is an additional rejection check, never a CPU lease.
        if (stream->vertexBuffer) {
            REX::W32::D3D11_BUFFER_DESC info{};
            stream->vertexBuffer->GetDesc(&info);
            check(info.byteWidth>=extent,"short_vertex_buffer");
        }
        const bool first=points.empty();
        if (first) layout=desc;
        else check(layout==desc,"partition_layout_mismatch");
        for (unsigned i=0; i<query.indices.size(); ++i) {
            const auto v=decode({stream->rawVertexData,extent},desc,query.indices[i]);
            if (first) points.push_back(v);
            else check(points[i]==v,"different_partition_vertices");
        }
    }

    void readFaces(const std::uint16_t* raw, unsigned n, unsigned local, const std::uint16_t* map)
    {
        check(raw && n && n<=maxTriangles-topology.direct.size(),"missing_or_excessive_triangles");
        static_assert(sizeof(Triangle)==6);
        std::vector<Triangle> rows(n);
        std::memcpy(rows.data(),raw,n*sizeof(Triangle));
        topology.add(rows,count,local,map);
    }

    void read(RE::BSTriShape& mesh, const Selection& q, RE::NiSkinInstance* skin)
    {
        const auto& info=mesh.GetTrishapeRuntimeData();
        check(!mesh.AsDynamicTriShape(),"dynamic_stream");
        const auto part=skin ? skin->skinPartition : RE::NiPointer<RE::NiSkinPartition>{};
        Extent size{info.vertexCount,info.triangleCount};
        if (skin) check(partitionExtent(size,part.get()),"invalid_or_conflicting_partition_extent");
        count=size.vertices;
        check(count>0,"empty_stream");
        for (auto index:q.indices) check(index<count,"vertex_out_of_range");
        if (!skin) {
            auto* stream=mesh.GetGeometryRuntimeData().rendererData;
            if (!q.indices.empty()) {
                try { readPoints(q,stream,false); }
                catch (const std::runtime_error& e) { pointError=e.what(); }
            }
            if (q.topology) readFaces(stream ? stream->rawIndexData : nullptr,info.triangleCount,count,nullptr);
            return;
        }
        readPartitions(q,{part->partitions.data(),part->numPartitions});
        check(skin->skinPartition.get()==part.get(),"partition_changed");
    }

    void readPartitions(const Selection& q, std::span<const RE::NiSkinPartition::Partition> parts)
    {
        // Match selected global indices to partition-local rows in a single pass.
        std::vector<int> wanted(count,-1);
        for (unsigned i=0;i<q.indices.size();++i) wanted[q.indices[i]]=int(i);
        const auto* previous=static_cast<const RE::BSGraphics::TriShape*>(nullptr);
        for (const auto& p:parts) {
            auto& row=partitions.emplace_back(Partition{p.vertices,p.triangles,p.vertexMap!=nullptr});
            row.local.assign(q.indices.size(),-1);
            if (emptySection(p)) continue;
            check(p.vertices<=count && (p.vertices || !p.vertexMap) && p.numBones<=maxBones,"partition_extent");
            if (p.bones && p.numBones) row.bones.assign(p.bones,p.bones+p.numBones);
            for (unsigned i=0;p.vertexMap && i<p.vertices;++i) {
                const unsigned k=p.vertexMap[i];
                check(k<count,"partition_vertex_out_of_range");
                if (const int slot=wanted[k]; slot>=0) {
                    check(row.local[slot]<0,"duplicate_partition_row");
                    row.local[slot]=static_cast<int>(i);
                }
            }
            if (!q.indices.empty() && pointError.empty() && (!previous || previous!=p.buffData)) {
                try { readPoints(q,p.buffData,true); }
                catch (const std::runtime_error& e) { pointError=e.what(); }
                previous=p.buffData;
            }
            if (q.topology && faceError.empty()) {
                try { readFaces(p.triList,p.triangles,p.vertices ? p.vertices : count,p.vertexMap); }
                catch (const std::runtime_error& e) { faceError=e.what(); }
            }
        }
    }

    void write(Json& out, const Selection& query, const Pose& pose, const Transform& world, bool skinned)
    {
        auto& parts=out["partitions"]=Json::array();
        for (const auto& p:partitions) {
            parts.push_back({{"vertices",p.count},{"triangles",p.faces},{"vertexMapPresent",p.mapped},
                             {"boneMap",p.bones},{"selectedLocalRows",p.local}});
        }
        if (query.topology) {
            auto hash=[](auto& rows,bool valid)->Json {
                if (!valid || rows.empty()) return nullptr;
                try { return std::format("{:016x}",fingerprint(rows)); }
                catch (const std::runtime_error&) { return nullptr; }
            };
            auto direct=hash(topology.direct,topology.directValid && faceError.empty());
            auto mapped=hash(topology.mapped,topology.mappedValid && faceError.empty());
            out["topology"]={{"triangleCount",topology.direct.size()},{"directFNV64",direct},
                             {"mappedFNV64",mapped},{"error",faceError}};
            out["topologyStatus"]=direct.is_null() && mapped.is_null() ? "unavailable" : "available";
        }
        if (query.indices.empty()) return;
        if (!pointError.empty() || points.size()!=query.indices.size()) {
            out["vertexReason"]=pointError.empty()?"incomplete_stream":pointError;
            return;
        }
        out["stream"]={{"source",skinned?"skinPartition.buffData.rawVertexData":"rendererData.rawVertexData"},
                       {"stride",layout.stride},{"flags",layout.flags},{"positionOffset",layout.position},
                       {"skinningOffset",layout.skinning},{"indexSpace","runtime_global"},
                       {"prediction",skinned?"packed_global_indices_assumed":"geometry_world"}};
        auto& rows=out["vertices"]=Json::array();
        for (unsigned i=0;i<points.size();++i) {
            const auto& v=points[i];
            Json row={{"index",query.indices[i]},{"cpuPosition",v.position},{"predictedWorld",nullptr}};
            if (skinned) {
                row["halfBits"]=v.halfBits;
                row["weights"]=v.weights;
                row["boneIndices"]=v.indices;
                XYZ p;
                float total;
                if (predict(v,pose.matrices,p,total)) {
                    row["weightSum"]=total;
                    row["rawWeightedWorld"]=p;
                    for (auto& x:p) x/=total;
                    if (finite(p)) row["predictedWorld"]=p;
                }
            } else {
                const auto p=applyRows(matrix(world),v.position);
                if (finite(p)) row["predictedWorld"]=p;
            }
            rows.push_back(std::move(row));
        }
        out["vertexSamples"]=points.size();
        out["vertexStatus"]="available";
    }
};

// The raw cache is only a CPU-side copy. Do not infer upload, frame phase,
// world origin or visibility. Require an explicit register/byte extent.
struct Cache {
    std::uint32_t frame=0,count=0,registers=0,bytes=0;
    std::vector<Rows> raw;

    bool valid(unsigned n) const
    {
        return n && n<=maxBones && count==n && registers==3 && bytes==n*sizeof(Rows) && frame!=UINT32_MAX;
    }

    void copy(const RE::NiSkinInstance& skin,unsigned n)
    {
        frame=skin.frameID; count=skin.numMatrices;
        registers=skin.numRegisters; bytes=skin.allocatedSize;
        if (!valid(n) || !skin.boneMatrices) return;
        raw.resize(n);
        std::memcpy(raw.data(),skin.boneMatrices,n*sizeof(Rows));
        if (skin.frameID!=frame || !std::ranges::all_of(raw,[](const auto& m){return finite(m);}))
            raw.clear();
    }

    void write(Json& out,std::uint32_t sampleFrame) const
    {
        out["cacheStatus"]=raw.empty()?"unavailable":"available";
        out["cache"]={{"source","NiSkinInstance.boneMatrices"},{"frameID",frame},
                      {"matchesSampleFrame",sampleFrame && frame!=UINT32_MAX && frame==sampleFrame},
                      {"matrixCount",count},{"registers",registers},{"allocatedSize",bytes},
                      {"rawFloat12",raw},{"origin",nullptr}};
    }
};
}
