// Offline, with the same CommonLib headers and DevBench API as the plugin.
#include "../main/Plugin.cpp"
#include <iostream>

int main()
{
    RE::hkTransform t{};
    t.translation.quad=_mm_setr_ps(3,4,5,0);
    t.rotation.col0.quad=_mm_setr_ps(0,1,0,0);
    t.rotation.col1.quad=_mm_setr_ps(-1,0,0,0);
    t.rotation.col2.quad=_mm_setr_ps(0,0,1,0);
    RE::hkVector4 a{},b{};
    a.quad=_mm_setr_ps(1,0,0,0);
    b.quad=_mm_setr_ps(0,2,1,0);
    auto c=ActorHavok::Geometry(.25f,&t,4,&a,&b);
    if(c["radiusGameUnits"]!=1 || c["a"]!=Json::array({12,20,20}) ||
       c["b"]!=Json::array({4,16,24}) || c["space"]!="world") return 1;
    auto local=ActorHavok::Geometry(.25f,nullptr,4,&a,&b);
    if(local["space"]!="body_local"||local["a"]!=Json::array({4,0,0})) return 2;
    auto sphere=ActorHavok::Geometry(2,&t,4,nullptr,nullptr);
    if(sphere["center"]!=Json::array({12,16,20})||sphere["kind"]!="sphere") return 3;
    for(float bad:{0.f,-1.f,INFINITY,NAN})
        if(ActorHavok::Geometry(bad,&t,4,&a,&b)["status"]!="unavailable") return 4;
    if(Adapter<ActorHavok>::ParseTarget(Json::parse("20"))!=20 || Adapter<ActorHavok>::ParseTarget(Json::parse("4294967296"))) return 5;
    a.quad.m128_f32[0]=NAN;
    if(ActorHavok::Geometry(1,&t,4,&a,&b)["status"]!="unavailable") return 6;
    const auto pose=ActorHavok::BodyWorld(t,4);
    if(pose["translation"]!=Json::array({12,16,20}) || pose["rotation"]!=Json::parse("[[0,-1,0],[1,0,0],[0,0,1]]")
       || c["localA"]!=Json::array({4,0,0}) || c["localB"]!=Json::array({0,8,4})) return 7;
    RE::NiTransform node{};
    node.translate={3,4,5};
    node.scale=.75f;
    node.rotate.entry[0][1]=.5f;
    auto ni=ActorHavok::NodeWorld(node);
    if(ni["scale"]!=.75f || ni["rotation"][0][1]!=.5f || ni["rotation"][1][0]!=0 ||
       ni["translation"]!=Json::array({3,4,5})) return 8;
    node.scale=NAN;
    t.rotation.col1.quad.m128_f32[0]=INFINITY;
    if(!ActorHavok::NodeWorld(node).is_null() || !ActorHavok::BodyWorld(t,4).is_null()) return 9;
    using Knock = RE::KNOCK_STATE_ENUM;
    const ActorHavok::Boundary start{123,15,Knock::kGetUp};
    const auto stable = ActorHavok::PoseWindow(start,{156,15,Knock::kGetUp},true);
    if (stable["knockState"]!=6 || stable["knockStateBefore"]!=6 || stable["knockStateAfter"]!=6 ||
        stable["frameBefore"]!=15 || stable["frameAfter"]!=15 || stable["consistent"]!=true ||
        stable["startNs"]!=123 || stable["endNs"]!=156 || stable["traversalComplete"]!=true) return 10;
    const auto change = ActorHavok::PoseWindow(start,{156,15,Knock::kNormal},true);
    if (change["knockStateStable"]!=false || change["knockStateAfter"]!=0 || change["frameStable"]!=true ||
        change["consistent"]!=false || !change["knockState"].is_null()) return 11;
    const auto split = ActorHavok::PoseWindow(start,{156,16,Knock::kGetUp},true);
    if (split["knockStateStable"]!=true || split["frameStable"]!=false || split["consistent"]!=false ||
        !split["knockState"].is_null()) return 12;
    const auto missing = ActorHavok::PoseWindow({123,0,Knock::kNormal},{156,0,Knock::kNormal},true);
    if (!missing["frameBefore"].is_null() || !missing["frameAfter"].is_null() ||
        missing["consistent"]!=false || !missing["knockState"].is_null()) return 13;
    if (ActorHavok::PoseWindow(start,{156,15,Knock::kGetUp},false)["consistent"]!=false ||
        ActorHavok::PoseWindow(start,{120,15,Knock::kGetUp},true)["consistent"]!=false) return 14;
    std::cout<<"Havok geometry, target and pose window controls passed\n";
}
