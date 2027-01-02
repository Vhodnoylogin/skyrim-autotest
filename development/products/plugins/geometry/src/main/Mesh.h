#pragma once
// Bounded CPU stream and topology decoding, adapted from CLAW geometry_witness.
// See plugins/NOTICE.md for copyright and permission.
#include <DirectXPackedVector.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <optional>
#include <span>
#include <stdexcept>
#include <vector>

namespace geometry {
constexpr unsigned maxBones=256, maxPartitions=64, maxPoints=128, maxTriangles=65535;
inline void check(bool valid, const char* reason)
{
    if (!valid) throw std::runtime_error(reason);
}

using XYZ = std::array<float,3>;
using Rows = std::array<float,12>; // x,y,z rows with translation last
using Triangle = std::array<std::uint16_t,3>;

inline bool finite(const auto& values)
{
    return std::ranges::all_of(values, [](float v){ return std::isfinite(v); });
}

struct Layout {
    unsigned stride, position, skinning, flags;
    bool skinned() const { return (flags & 0x40) != 0; }
    bool valid() const
    {
        return (flags & 1) && stride>=16 && stride<=128 && stride%4==0 &&
               position%4==0 && position<=stride-16 &&
               (!skinned() || (skinning%4==0 && skinning>=position+16 && skinning<=stride-12));
    }
    bool operator==(const Layout&) const = default;
};

struct Vertex {
    XYZ position{};
    std::array<std::uint16_t,4> halfBits{};
    std::array<std::uint8_t,4> indices{};
    std::array<float,4> weights{};
    bool operator==(const Vertex&) const = default;
};

inline Vertex decode(std::span<const std::uint8_t> bytes, Layout layout, unsigned index)
{
    check(layout.valid() && bytes.size()%layout.stride==0 && index<bytes.size()/layout.stride,
          "invalid_vertex_layout_or_index");
    const auto* row=bytes.data()+std::size_t(index)*layout.stride;
    Vertex result{};
    std::memcpy(result.position.data(),row+layout.position,12);
    check(finite(result.position),"nonfinite_position");
    if (!layout.skinned()) return result;
    std::memcpy(result.halfBits.data(),row+layout.skinning,8);
    std::memcpy(result.indices.data(),row+layout.skinning+8,4);
    float sum=0;
    for (unsigned i=0; i<4; ++i) {
        const float w=DirectX::PackedVector::XMConvertHalfToFloat(result.halfBits[i]);
        check(std::isfinite(w) && w>=0 && w<=1,"invalid_weight");
        result.weights[i]=w;
        sum+=w;
    }
    check(sum>0,"empty_weights");
    return result;
}

inline XYZ applyRows(const Rows& m, const XYZ& p)
{
    XYZ result{};
    for (int i=0; i<3; ++i)
        result[i]=m[i*4]*p[0]+m[i*4+1]*p[1]+m[i*4+2]*p[2]+m[i*4+3];
    return result;
}

// This prediction assumes packed global indices. Keep raw values available to
// consumers that can verify the index convention against their exact NIF.
inline bool predict(const Vertex& vertex, std::span<const std::optional<Rows>> transforms, XYZ& point, float& total)
{
    XYZ sum{};
    total=0;
    for (int i=0; i<4; ++i) {
        const auto bone=vertex.indices[i];
        const auto w=vertex.weights[i];
        if (!w) continue;
        if (bone>=transforms.size() || !transforms[bone]) return false;
        for (int j=0;j<i;++j)
            if (vertex.weights[j] && vertex.indices[j]==bone) return false;
        const auto projected=applyRows(*transforms[bone],vertex.position);
        for (int j=0; j<3; ++j) sum[j]+=w*projected[j];
        total+=w;
    }
    if (!finite(sum) || total<=0 || !std::isfinite(total)) return false;
    point=sum;
    return true;
}

// CLAW's winding-preserving fingerprint. Permutations of triangles and cyclic
// rotations are equivalent. A reverse winding or vertex renumbering can differ.
inline std::uint64_t fingerprint(std::vector<Triangle>& rows)
{
    check(!rows.empty() && rows.size()<=maxTriangles,"triangle_count");
    for (auto& t:rows) {
        check(t[0]!=t[1] && t[1]!=t[2] && t[2]!=t[0],"degenerate_triangle");
        std::rotate(t.begin(),std::min_element(t.begin(),t.end()),t.end());
    }
    std::sort(rows.begin(),rows.end());
    std::uint64_t h=14695981039346656037ull;
    for (auto t:rows) for (auto index:t) for (unsigned s:{0u,8u}) {
        h^=(index>>s)&255;
        h*=1099511628211ull;
    }
    return h;
}

struct Topology {
    bool directValid=true, mappedValid=true;
    std::vector<Triangle> direct,mapped;

    void add(std::span<const Triangle> faces, unsigned count, unsigned localCount, const std::uint16_t* map)
    {
        check(count && count<=65535 && localCount && localCount<=count &&
              !faces.empty() && faces.size()<=maxTriangles-direct.size(),"invalid_triangle_extent");
        for (auto t:faces) {
            Triangle mappedFace{};
            for (unsigned c=0;c<3;++c) {
                const auto idx=t[c];
                if (idx>=count) directValid=false;
                if (idx>=localCount) mappedValid=false;
                else {
                    mappedFace[c]=map ? map[idx] : idx;
                    if (mappedFace[c]>=count) mappedValid=false;
                }
            }
            direct.push_back(t);
            mapped.push_back(mappedFace);
        }
    }
};
}
