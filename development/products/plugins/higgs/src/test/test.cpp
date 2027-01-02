#include "../main/Plugin.cpp"
#include <stdexcept>

static void check(bool ok) { if (!ok) throw std::runtime_error("HIGGS history invariant failed"); }
int main()
{
    Recorder r;
    Event grab{Kind::grabbed,31,101,{0xFF000857,34157,0x3EADD},true};
    r.record(0,grab);
    check(r.snapshot().last==0);
    check(r.arm(7)==0);
    r.record(7,grab);
    auto drop=grab;
    drop.kind=Kind::dropped;
    drop.frame++;
    drop.ns++;
    r.record(7,drop);
    Event transfer{Kind::containerChanged,33,105,{0,0,grab.object.base}};
    transfer.to=0x14;
    transfer.count=1;
    r.record(7,transfer);
    check(r.arm(7)==3);
    auto a=r.snapshot();
    auto rows=events(a,0);
    check(rows.size()==3 && rows[0]["physicalHand"]=="left" && rows[0]["handle"]==34157);
    check(rows[1]["kind"]=="dropped" && rows[1]["refFormId"]==0xFF000857 && rows[1]["producerFrame"]==32);
    check(rows[2]["physicalHand"].is_null() && rows[2]["refFormId"].is_null() && rows[2]["identityKnown"]==false);
    check(rows[2]["baseFormId"]==0x3EADD && rows[2]["newContainer"]==0x14 && rows[2]["itemCount"]==1);
    check(events(a,1).size()==2 && events(a,3).empty() && !a.invalid);
    transfer.object=grab.object;
    r.record(7,transfer);
    check(events(r.snapshot(),3)[0]["identityKnown"]==true);
    for (std::size_t i=0;i<History::capacity;++i) r.record(7,grab);
    a=r.snapshot();
    check(a.oldest()==4 && a.last==History::capacity+4);
    rows=events(a,0);
    check(rows.size()==History::capacity && rows[0]["seq"]==5 && rows.back()["seq"]==a.last);
    r.arm(0);
    r.record(7,grab);
    check(!r.snapshot().epoch && !r.snapshot().last);
    r.arm(8);
    r.record(7,drop);
    check(!r.snapshot().last);
    grab.object.handle=0;
    grab.left=false;
    r.record(8,grab);
    a=r.snapshot();
    rows=events(a,0);
    check(a.invalid==1 && rows[0]["handle"].is_null() && rows[0]["physicalHand"]=="right");
    check(rows[0]["lifecycleEpoch"]==8 && rows[0]["seq"]==1);
}
