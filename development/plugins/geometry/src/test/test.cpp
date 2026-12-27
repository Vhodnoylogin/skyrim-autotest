// Test the actual compiled observer's pure parser, decoder and math without SKSE.
#include "../main/Plugin.cpp"
#include <iostream>

#define REQUIRE(c) do { if (!(c)) { std::cerr << "failed at " << __LINE__ << ": " #c "\n"; return 1; } } while(false)
template<class F> bool refused(F f)
{
    try { f(); } catch (const std::runtime_error&) { return true; }
    return false;
}

int main()
{
    using namespace geometry;
    REQUIRE(Selection{}.parse(nullptr));
    Selection q;
    REQUIRE(q.parse(Json::parse(R"({"contains":"Body","indices":[1,0],"topology":true,"includeHavok":true,"nodes":["node"]})")));
    REQUIRE(q.selected() && q.matches("Root Body[1]","0.1") && !q.matches("body","0"));
    REQUIRE(q.indices.size()==2 && q.havok && q.topology && q.nodes.size()==1);
    for (const auto& invalid: Json::parse(R"([1,{"extra":0},{"name":""},{"indices":[0]},
        {"name":"a","indices":[1,1]},{"name":"a","indices":[1.0]},{"name":"a","indices":[-1]},
        {"path":"0","indices":[65535]},{"perspective":"first-person","includeHavok":true},
        {"perspective":"any"},{"includeHavok":0},{"nodes":["a","a"]},{"path":"x\u0000y"}])"))
        REQUIRE(!Selection{}.parse(invalid));
    Json full={{"name","x"},{"indices",Json::array()}};
    for (unsigned i=0; i<128; ++i) full["indices"].push_back(i);
    REQUIRE(Selection{}.parse(full));
    full["indices"].push_back(128u);
    REQUIRE(!Selection{}.parse(full));
    auto out=result(q);
    REQUIRE(out["drawObserved"]==false && out["vertexStatus"]=="unavailable");
    const Layout layout{28,0,16,0x41};
    std::array<std::uint8_t,56> bytes{};
    const XYZ position{10,-2,3};
    const std::uint16_t weights[]{0x3800,0x3800,0,0};
    std::memcpy(&bytes[28],position.data(),12);
    std::memcpy(&bytes[44],weights,8);
    bytes[53]=1; bytes[54]=255;
    auto point=decode(bytes,layout,1);
    REQUIRE(point.weights[0]==0.5f && point.indices[1]==1 && point.position==position);
    REQUIRE(refused([&]{ decode(bytes,layout,0); }));
    REQUIRE(refused([&]{ decode(bytes,layout,2); }));
    REQUIRE(refused([&]{ decode(std::span(bytes).first(55),layout,1); }));
    REQUIRE(refused([&]{ decode(bytes,{28,0,8,0x41},1); }));
    REQUIRE(refused([&]{ decode(bytes,{0,0,0,1},1); }));
    bytes[45]=0x7c;
    REQUIRE(refused([&]{ decode(bytes,layout,1); }));
    bytes[45]=0xb8;
    REQUIRE(refused([&]{ decode(bytes,layout,1); }));
    Transform t{};
    t.scale=2; t.translate={3,5,7};
    const XYZ shifted{23,1,13};
    REQUIRE(applyRows(matrix(t),position)==shifted);
    Transform bind{};
    bind.translate={-2,1,0};
    const std::array<std::optional<Rows>,2> rows{matrix(t*bind),matrix(t)};
    XYZ projected;
    float sum;
    REQUIRE(predict(point,rows,projected,sum));
    REQUIRE(sum==1 && projected==XYZ({21,2,13}));
    REQUIRE(!predict(point,std::span(rows).first(1),projected,sum));
    auto sparse=rows;
    sparse[1].reset();
    REQUIRE(!predict(point,sparse,projected,sum));
    auto single=point;
    single.weights={1,0,0,0};
    REQUIRE(predict(single,sparse,projected,sum) && sum==1);
    Pose holes;
    holes.bones.resize(2);
    holes.matrices.resize(2);
    holes.bones[0].worldSource=&t;
    Json partial;
    holes.write(partial);
    REQUIRE(partial["skinStatus"]=="partial" && partial["transformCount"]==0);
    REQUIRE(partial["missingBoneNodes"]==Json::array({0,1}));
    REQUIRE(partial["missingBoneWorldTransforms"]==Json::array({1}));
    REQUIRE(partial["bones"][0]["name"].is_null() && partial["bones"][0]["world"].is_null());
    REQUIRE(partial["bones"][1]["index"]==1 && partial["bones"][1]["skinToWorldRows"].is_null());
    point.indices[1]=0;
    REQUIRE(!predict(point,rows,projected,sum));
    t.scale=NAN;
    REQUIRE(refused([&]{matrix(t);}));
    std::vector<Triangle> x{{0,1,2},{3,2,1}}, y{{2,1,3},{1,2,0}}, reverse{{2,1,0},{2,1,3}};
    REQUIRE(fingerprint(x)==fingerprint(y));
    REQUIRE(fingerprint(x)!=fingerprint(reverse));
    Topology topo;
    const std::uint16_t map[]{1,0,2,3};
    topo.add(x,4,4,map);
    REQUIRE(topo.directValid && topo.mappedValid && topo.mapped!=topo.direct);
    Topology noMap;
    noMap.add(x,4,3,nullptr);
    REQUIRE(noMap.directValid && !noMap.mappedValid);
    std::vector<Triangle> invalid{{0,1,1}};
    REQUIRE(refused([&]{fingerprint(invalid);}));
    Buffers streams;
    streams.topology=topo;
    streams.layout=layout;
    streams.points={decode(std::array<std::uint8_t,16>{},{16,0,0,1},0),point};
    streams.write(out,q,{},bind,true);
    REQUIRE(out["vertexSamples"]==2 && out["vertices"][0]["index"]==1);
    REQUIRE(out["vertices"][1]["predictedWorld"].is_null());
    REQUIRE(out["topologyStatus"]=="available" && out["topology"]["directFNV64"]!=out["topology"]["mappedFNV64"]);
    Cache c;
    c={2645,38,3,1824};
    REQUIRE(c.valid(38) && !c.valid(37));
    c.bytes=1823;
    REQUIRE(!c.valid(38));
    c.bytes=1824;
    c.registers=114;
    REQUIRE(!c.valid(38));
    std::uint16_t dummy[3]{0,1,2};
    RE::NiSkinPartition::Partition part{};
    part.triList=dummy;
    part.triangles=11776;
    Extent e{0,0};
    REQUIRE(e.fromPartitions(6374,{&part,1}) && e.vertices==6374 && e.triangles==11776);
    REQUIRE(!e.fromPartitions(6373,{&part,1}));
    ++part.triangles;
    REQUIRE(!e.fromPartitions(6374,{&part,1}));
    part.triList=nullptr;
    REQUIRE(!e.fromPartitions(6374,{&part,1}));
    {
        // A leading zero-size section is valid. Every non-empty section is still checked.
        RE::NiSkinPartition::Partition rows[3]{};
        rows[1].vertices=1056;
        rows[1].triangles=704;
        rows[1].triList=dummy;
        Extent total{0,0};
        REQUIRE(total.fromPartitions(1056,rows) && total.triangles==704);
        REQUIRE(!total.fromPartitions(1056,{rows,1}));
        rows[0].strips=1;
        REQUIRE(!total.fromPartitions(1056,rows));
        rows[0].strips=0;
        rows[0].numBones=1;
        REQUIRE(!total.fromPartitions(1056,rows));
        rows[0].numBones=0;
        rows[0].vertices=1;
        REQUIRE(!total.fromPartitions(1056,rows));
        rows[0].vertices=0;
        rows[1].triangles=1;
        rows[1].vertices=3;
        rows[1].vertexMap=dummy;
        Selection query{};
        query.topology=true;
        Buffers buffers{};
        buffers.count=3;
        buffers.readPartitions(query,rows);
        REQUIRE(buffers.partitions.size()==3 && !buffers.partitions[0].count &&
                buffers.partitions[1].count==3 && !buffers.partitions[2].faces);
        REQUIRE(buffers.topology.direct.size()==1 && buffers.faceError.empty());
        query.indices={2};
        Buffers sample{};
        sample.count=3;
        sample.readPartitions(query,rows);
        REQUIRE(sample.partitions[0].local[0]==-1 && sample.partitions[1].local[0]==2);
        REQUIRE(sample.partitions[2].local[0]==-1 && !sample.pointError.empty());
    }
    c.frame=100;
    c.write(out,101);
    REQUIRE(out["cache"]["matchesSampleFrame"]==false && out["cacheStatus"]=="unavailable");
    std::cout << "Geometry selection, vertex layout, skin weights, world projection, cache and topology passed\n";
}
