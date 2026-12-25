// Offline Windows WARP test. Single offscreen triangle, no Skyrim, display or test profile.
#ifdef AUTOTEST_GEOMETRY_PASS
#include "../main/Plugin.cpp"
#elif !defined(NOMINMAX)
#define NOMINMAX
#endif
#include <array>
#include <chrono>
#include <iostream>
#include <string_view>
#include <thread>
#include <d3dcompiler.h>
#include "Gpu.h"

#define REQUIRE(c) do { if (!(c)) { std::cerr<<"failed at "<<__LINE__<<": " #c "\n"; return 1; } } while(false)
using namespace geometry::pass;

int main()
{
#ifdef AUTOTEST_GEOMETRY_PASS
    Ticket arm{};
    arm.id=42; arm.frame=100; arm.armedNs=1000; arm.withHavok=true;
    REQUIRE(arm.accepts(100,1000) && arm.accepts(104,500000999));
    REQUIRE(!arm.accepts(99,1000) && !arm.accepts(105,1000));
    REQUIRE(!arm.accepts(100,999) && !arm.accepts(100,500001000));
    Event e{};
    e.reason="no_matching_pass_in_window";
    auto row=e.report(arm,lighting);
    REQUIRE(row["view"]=="unknown" && row["stereoEnabled"].is_null());
    REQUIRE(row["sameFrameHavok"]==false && row["paletteMatchesCache"]==false);
    e.startNs=1010; e.endNs=1020; e.before=e.after=100;
    e.reason="pass_observed";
    REQUIRE(e.report(arm,lighting)["view"]=="mono");
    e.vr=true;
    REQUIRE(e.report(arm,lighting)["view"]=="unknown");
    e.stereo=true;
    REQUIRE(e.report(arm,utility)["view"]=="stereo");
    REQUIRE(e.report(arm,utility)["stage"]=="end_of_utility_pass");
    e.gpu.vertexMatch=e.gpu.indexMatch=true;
    e.gpu.status="available";
    e.gpu.topology=D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST;
    e.gpu.stats.IAPrimitives=e.gpu.stats.IAVertices=e.gpu.stats.VSInvocations=1;
    e.gpu.rows.resize(1);
    e.cache.frame=100; e.cache.raw=e.gpu.rows;
    row=e.report(arm,lighting);
    REQUIRE(row["sameFrameHavok"]==true && row["paletteMatchesCache"]==true);
    REQUIRE(row["postShaderObserved"]==false && row["visibilityProven"]==false);
    ++e.after;
    row=e.report(arm,lighting);
    REQUIRE(row["sameFrameHavok"]==false && row["paletteMatchesCache"]==false);
    ++e.before;
    row=e.report(arm,lighting);
    REQUIRE(row["pipelineActivity"]==true && row["sameFrameAsArm"]==false);
    REQUIRE(row["paletteMatchesCache"]==false && row["sameFrameHavok"]==false);
    std::cout<<"Pass tickets, missing, mono and stereo views, and frame boundaries passed\n";
#endif
    Readback invalid;
    invalid.byteWidth=512; invalid.offset=16; invalid.length=16; invalid.count=6;
    REQUIRE(!invalid.validExtent());
    invalid.count=2; invalid.offset=UINT_MAX;
    REQUIRE(!invalid.validExtent());
    invalid.offset=16; invalid.length=5;
    REQUIRE(!invalid.validExtent());
    ComPtr<ID3D11Device> device;
    ComPtr<Context> context;
    REQUIRE(SUCCEEDED(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_WARP,nullptr,0,nullptr,0,
                                      D3D11_SDK_VERSION,&device,nullptr,&context)));
    ComPtr<ID3D11DeviceContext1> ctx;
    REQUIRE(SUCCEEDED(context.As(&ctx)));
    const char code[]=R"(
        cbuffer Bones : register(b10) { float4 rows[6]; };
        float4 vs(float3 v : POSITION) : SV_Position { return float4(v,1) + rows[0]; }
        float4 ps() : SV_Target { return 1; }
    )";
    auto compile=[&](const char* name,const char* type) {
        ComPtr<ID3DBlob> result;
        D3DCompile(code,sizeof(code)-1,nullptr,nullptr,nullptr,name,type,0,0,&result,nullptr);
        return result;
    };
    auto vs=compile("vs","vs_5_0"),ps=compile("ps","ps_5_0");
    REQUIRE(vs && ps);
    ComPtr<ID3D11VertexShader> vertexShader;
    ComPtr<ID3D11PixelShader> pixelShader;
    REQUIRE(SUCCEEDED(device->CreateVertexShader(vs->GetBufferPointer(),vs->GetBufferSize(),nullptr,&vertexShader)));
    REQUIRE(SUCCEEDED(device->CreatePixelShader(ps->GetBufferPointer(),ps->GetBufferSize(),nullptr,&pixelShader)));
    ComPtr<ID3D11InputLayout> input;
    const D3D11_INPUT_ELEMENT_DESC element{"POSITION",0,DXGI_FORMAT_R32G32B32_FLOAT,0,0,D3D11_INPUT_PER_VERTEX_DATA,0};
    REQUIRE(SUCCEEDED(device->CreateInputLayout(&element,1,vs->GetBufferPointer(),vs->GetBufferSize(),&input)));
    ComPtr<ID3D11Texture2D> texture;
    ComPtr<ID3D11RenderTargetView> target;
    D3D11_TEXTURE2D_DESC tex{8,8,1,1,DXGI_FORMAT_R8G8B8A8_UNORM,{1,0},D3D11_USAGE_DEFAULT,D3D11_BIND_RENDER_TARGET};
    REQUIRE(SUCCEEDED(device->CreateTexture2D(&tex,nullptr,&texture)));
    REQUIRE(SUCCEEDED(device->CreateRenderTargetView(texture.Get(),nullptr,&target)));
    D3D11_VIEWPORT vp{0,0,8,8,0,1};
    ctx->RSSetViewports(1,&vp);
    ctx->OMSetRenderTargets(1,target.GetAddressOf(),nullptr);
    auto buffer=[&](unsigned type, const auto& data) {
        ComPtr<ID3D11Buffer> b;
        D3D11_BUFFER_DESC d{sizeof(data),D3D11_USAGE_DEFAULT,type};
        D3D11_SUBRESOURCE_DATA s{&data};
        device->CreateBuffer(&d,&s,&b);
        return b;
    };
    const std::array<float,9> vertices{-1,-1,0, 0,1,0, 1,-1,0};
    const std::array<unsigned short,3> indices{0,1,2};
    std::array<float,128> palette{};
    palette[0]=777; palette[68]=42; palette[87]=-7;
    auto vb=buffer(D3D11_BIND_VERTEX_BUFFER,vertices),ib=buffer(D3D11_BIND_INDEX_BUFFER,indices);
    auto cb=buffer(D3D11_BIND_CONSTANT_BUFFER,palette);
    REQUIRE(vb && ib && cb);
    unsigned stride=12,zero=0,range=16;
    ctx->VSSetShader(vertexShader.Get(),nullptr,0);
    ctx->PSSetShader(pixelShader.Get(),nullptr,0);
    ctx->VSSetConstantBuffers1(10,1,cb.GetAddressOf(),&range,&range);
    ctx->IASetInputLayout(input.Get());
    ctx->IASetVertexBuffers(0,1,vb.GetAddressOf(),&stride,&zero);
    ctx->IASetIndexBuffer(ib.Get(),DXGI_FORMAT_R16_UINT,0);
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    for (int control=0;control<3;++control) {
        Readback probe;
        REQUIRE(probe.begin(*ctx.Get()));
        if (control!=1) ctx->DrawIndexed(3,0,0);
        probe.finish(*ctx.Get(),2,control==2?ib.Get():vb.Get(),ib.Get());
        // Only this test owns its device and needs to emulate Present.
        ctx->Flush();
        for (int i=0;i<100;++i) {
            probe.collect(*ctx.Get());
            if (std::string_view(probe.status)!="pending" && std::string_view(probe.palette)!="pending") break;
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }
        REQUIRE(std::string_view(probe.status)=="available");
        REQUIRE(probe.hasWork()==(control==0));
        REQUIRE(probe.stats.IAPrimitives==(control==1?0:1));
        if (control==2) { REQUIRE(probe.rows.empty()); continue; }
        REQUIRE(probe.offset==16 && probe.rows.size()==2 && probe.rows[0][0]==0 &&
                probe.rows[0][4]==42 && probe.rows[1][11]==-7);
    }
    std::cout<<"WARP: selected pass, empty pass, wrong geometry and ranged VS palette passed\n";
}
