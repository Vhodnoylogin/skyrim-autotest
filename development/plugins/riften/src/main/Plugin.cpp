#include "AutotestPlugin.h"
#include <algorithm>
#include <cmath>

namespace {
struct Pose { float t,x,y,z,yaw; };
constexpr Pose route[]{
    {0,174305,-92649,11264,181}, {4,174305,-93870,11264,197},
    {7,173635,-94950,11264,197}, {10,173625,-95880,11264,217},
    {12.4f,172915,-96195,11264,217}, {14,172540,-96530,11264,164},
    {15.4f,172530,-97000,11264,130}, {17,172686,-97445,11264,122},
    {18.7f,173138,-97795,11264,135}, {20,173382,-98090,11264,172},
    {21.8f,173367,-98679,11264,179}, {23.9f,173362,-99288,11320,159},
    {26,173330,-99922,11557,126}, {28,173781,-100093,11602,90},
    {30,174290,-100046,11620,138}
};
enum Phase { idle, armed, moving, done, interrupted };
std::atomic<Phase> phase{idle};
std::atomic_uint samples{};
std::uint64_t start;
constexpr float rad=0.01745329252f;

// Only the explicit tool may arm one pass. Registration and status reads are inert.
void Arm(void*,const char*,void* sink,DevBenchAPI::WriteFn write)
{
    Phase expected=idle;
    write(sink,phase.compare_exchange_strong(expected,armed) ?
        R"({"armed":true})" : R"({"armed":false})");
}

bool Tick(void*,float* value,std::int32_t*)
{
    const auto state=phase.load();
    if (state!=armed && state!=moving) return false;
    const auto player=RE::PlayerCharacter::GetSingleton();
    auto world=player ? player->GetWorldspace() : nullptr;
    auto camera=RE::PlayerCamera::GetSingleton();
    auto ui=RE::UI::GetSingleton();
    if (!world || world->GetFormID()!=0x16bb4 || !ui || ui->GameIsPaused() ||
        !camera || !camera->currentState || camera->currentState->id!=RE::CameraStates::kFree) {
        phase=interrupted;
        return false;
    }
    auto& cam=*static_cast<RE::FreeCameraState*>(camera->currentState.get());
    const auto now=autotest::plugin::MonotonicNs();
    if (state==armed) {
        if (!(std::abs(cam.translation.x-route[0].x)<1 &&
              std::abs(cam.translation.y-route[0].y)<1 &&
              std::abs(cam.translation.z-route[0].z)<1)) {
            phase=interrupted;
            return false;
        }
        start=now;
        phase=moving;
    }
    const auto t=(std::min)(30.f,static_cast<float>(now-start)*1e-9f);
    unsigned i=1;
    while (route[i].t<t) ++i;
    const auto& a=route[i-1];
    const auto& b=route[i];
    const auto u=(t-a.t)/(b.t-a.t);
    cam.translation={std::lerp(a.x,b.x,u),std::lerp(a.y,b.y,u),std::lerp(a.z,b.z,u)};
    cam.rotation.x=0;
    cam.rotation.y=rad*std::lerp(a.yaw,b.yaw,u);
    *value=t*1000.f;
    ++samples;
    if (t>=30) phase=done;
    return true;
}

struct Riften {
    static const char* Read(autotest::plugin::Json& out)
    {
        constexpr const char* names[]{"idle","armed","moving","done","interrupted"};
        out["routeState"]=names[phase.load()];
        out["samples"]=samples.load();
        return nullptr;
    }
    static void OnMessage(const autotest::plugin::Message& msg)
    {
        if (msg.type!=SKSE::MessagingInterface::kDataLoaded) return;
        auto host=SkyrimAutotest::CompatibleHost();
        if (host && host->RegisterProbe("autotest.riften.elapsedMs","Route time in ms",Tick,nullptr))
            host->RegisterTool("autotest_riften_run",
                R"({"description":"Arm a single Riften free camera pass","inputSchema":{"type":"object","properties":{}},"readOnly":false})",
                Arm,nullptr);
    }
};
}
AUTOTEST_PLUGIN(Riften)

