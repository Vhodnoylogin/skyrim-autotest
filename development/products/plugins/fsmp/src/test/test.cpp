#include "../main/Plugin.cpp"
#include <iostream>
int main()
{
    auto input=std::make_unique<Step>();
    auto& s=*input;
    s.before.count=s.after.count=3;
    for(unsigned i=0;i<3;++i) {
        auto& b=s.after.bodies[i];
        b.id=i+1;
        b.owner={i+40,90,1,0};
        b.type=SPHERE_SHAPE_PROXYTYPE;
        b.radius=1.25f;
        b.invMass=4;
        b.pose.position={2,3,4};
        s.before.bodies[i]=b;
    }
    s.sequence=78;
    s.linkCount=1;
    s.links[0].a=1;
    s.links[0].b=2;
    s.links[0].type=D6_SPRING_2_CONSTRAINT_TYPE;
    s.links[0].damping[5]=.25f;
    s.contacts.substeps=2;
    s.contacts.count=2;
    s.contacts.points[0]={1,2,2,{1,2,3},{4,5,6},{0,1,0},-.125f,3.f};
    s.contacts.points[1].a=2;
    s.contacts.points[1].b=3;
    Labels names{{1,{20,10,"A",false}},{2,{22,11,"B",true}},{3,{23,12,"C",false}}};
    Json out={{"contactStatus","unavailable"},{"contacts",nullptr}};
    render(out,s,names,20,false);
    if (out["bodyCount"]!=1 || out["bodies"][0]["mass"]!=.25f ||
        out["bodies"][0]["shape"]["radius"]!=1.25f || !out["contacts"].is_null() ||
        out["constraints"][0]["damping"][5]!=.25f) return 1;
    render(out,s,names,20,true);
    if (out["contactStatus"]!="observed" || out["contacts"].size()!=1 ||
        out["contacts"][0]["signedDistance"]!=-.125f || out["contacts"][0]["b"]["actor"]!=22 ||
        out["contacts"][0]["b"]["perspective"]!="first-person") return 2;
    if(out["solverBodyCount"]!=3) return 5;
    names.erase(2);
    render(out,s,names,20,true);
    if(out["contactStatus"]!="partial" || !out["contacts"][0]["b"].is_null()) return 6;
    s.contacts.count=0;
    render(out,s,names,20,true);
    if(out["contactStatus"]!="no_matching_points" || !out["contacts"].empty()) return 7;
    s.contacts.count=1;
    s.before.bodies[0].owner.skeleton++;
    s.contacts.dropped++;
    render(out,s,names,20,true);
    if (out["contactStatus"]!="partial" || !out["contacts"][0]["b"].is_null() ||
        !out["bodies"][0]["pre"].is_null()) return 3;
    render(out,s,names,999,true);
    if(out["status"]!="no_bound_bodies" || out["contactStatus"]!="unavailable") return 4;
    btAlignedObjectArray<btCollisionObject*> empty;
    collector.until=UINT64_MAX;
    collector.accept(empty,.016f,false);
    if(collector.missed!=1 || collector.published) return 8;
    collector.accept(empty,.015f,true);
    collector.accept(empty,.016f,false);
    if(collector.missed!=2 || collector.published) return 9;
    for(unsigned i=1;i<=4;++i) {
        collector.accept(empty,.016f,true);
        collector.accept(empty,.016f,false);
        if(collector.published!=(i&1) || collector.buffers[collector.published].sequence!=i) return 10;
    }
    FSMP::Reset();
    if(collector.until || collector.buffers[collector.published].sequence || collector.pending) return 11;
    std::cout<<"FSMP binding, contact, publication and reset controls passed\n";
}
