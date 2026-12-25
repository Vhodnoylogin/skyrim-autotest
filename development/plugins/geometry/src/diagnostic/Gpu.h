#pragma once
// Optional developer instrumentation. No stage, resource binding, shader or camera changes.
#include <d3d11_1.h>
#include <wrl/client.h>
#include <string_view>
#include "../main/Mesh.h"

namespace geometry::pass {
using Microsoft::WRL::ComPtr;
using Context=ID3D11DeviceContext;

// One bracket per selected lighting pass. Retrieve it later without ever
// flushing the pipeline, waiting for the GPU or mapping the game's buffer.
struct Readback {
    ComPtr<ID3D11Query> query;
    ComPtr<ID3D11Buffer> staging;
    D3D11_QUERY_DATA_PIPELINE_STATISTICS stats{};
    unsigned slot=10, offset=0, length=0, byteWidth=0, count=0;
    unsigned stride=0, vertexOffset=0, indexOffset=0;
    bool vertexMatch=false,indexMatch=false;
    D3D11_PRIMITIVE_TOPOLOGY topology{};
    const char* status="no_query";
    const char* palette="no_buffer";
    std::vector<Rows> rows;

    bool begin(Context& context)
    {
        if (context.GetType()!=D3D11_DEVICE_CONTEXT_IMMEDIATE) return false;
        ComPtr<ID3D11Device> device;
        context.GetDevice(&device);
        const D3D11_QUERY_DESC description{D3D11_QUERY_PIPELINE_STATISTICS,0};
        if (!device || FAILED(device->CreateQuery(&description,&query))) return false;
        context.Begin(query.Get());
        status="pending";
        return true;
    }

    bool validExtent() const
    {
        return count && count<=maxBones && byteWidth && byteWidth<=65536 && byteWidth%16==0 &&
               offset<=byteWidth/16 && length>=count*3 && byteWidth/16-offset>=count*3;
    }

    void finish(Context& context,unsigned bones, const void* expectedVB,const void* expectedIB)
    {
        context.End(query.Get());
        count=bones;
        ComPtr<ID3D11Buffer> vertex,index,buffer;
        DXGI_FORMAT format{};
        context.IAGetPrimitiveTopology(&topology);
        context.IAGetVertexBuffers(0,1,vertex.GetAddressOf(),&stride,&vertexOffset);
        context.IAGetIndexBuffer(index.GetAddressOf(),&format,&indexOffset);
        vertexMatch=expectedVB && vertex.Get()==expectedVB;
        indexMatch=expectedIB && index.Get()==expectedIB && format==DXGI_FORMAT_R16_UINT;
        // A ranged binding must be interpreted in 16-byte constants. Do not
        // assume an offset of zero on the 11.1 path.
        ComPtr<ID3D11DeviceContext1> ctx1;
        if (FAILED(context.QueryInterface(IID_PPV_ARGS(&ctx1)))) { palette="context1_unavailable"; return; }
        ctx1->VSGetConstantBuffers1(slot,1,buffer.GetAddressOf(),&offset,&length);
        if (!buffer) return;
        D3D11_BUFFER_DESC desc{};
        buffer->GetDesc(&desc);
        byteWidth=desc.ByteWidth;
        if (!validExtent() || !vertexMatch || !indexMatch) {
            palette=!validExtent()?"invalid_buffer_range":"different_geometry_buffers";
            return;
        }
        ComPtr<ID3D11Device> device;
        context.GetDevice(&device);
        const D3D11_BUFFER_DESC copy{byteWidth,D3D11_USAGE_STAGING,0,D3D11_CPU_ACCESS_READ,0,0};
        if (!device || FAILED(device->CreateBuffer(&copy,nullptr,&staging))) {
            palette="staging_unavailable"; return;
        }
        context.CopyResource(staging.Get(),buffer.Get());
        palette="pending";
    }

    void collect(Context& context)
    {
        if (!query) return;
        const auto hr=context.GetData(query.Get(),&stats,sizeof(stats),D3D11_ASYNC_GETDATA_DONOTFLUSH);
        status=hr==S_OK?"available":hr==S_FALSE?"pending":"query_failed";
        if (!staging || hr!=S_OK) return;
        rows.resize(count);
        D3D11_MAPPED_SUBRESOURCE map{};
        const auto mapped=context.Map(staging.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&map);
        if (FAILED(mapped)) {
            rows.clear();
            palette=mapped==DXGI_ERROR_WAS_STILL_DRAWING?"pending":"map_failed";
            return;
        }
        std::memcpy(rows.data(),static_cast<const std::byte*>(map.pData)+16*offset,count*sizeof(Rows));
        context.Unmap(staging.Get(),0);
        if (!std::ranges::all_of(rows,[](const auto& m){return finite(m);})) {
            rows.clear(); palette="nonfinite"; return;
        }
        palette="available";
    }

    bool hasWork() const
    {
        return vertexMatch && indexMatch && topology==D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST &&
               stats.IAPrimitives && stats.IAVertices && stats.VSInvocations &&
               std::string_view(status)=="available";
    }
};
}
