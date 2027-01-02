#include "../main/Window.h"
#include <iostream>
int main()
{
    cbpc::Window w{};
    cbpc::Identity actor{20,9,77,1,44,55};
    if (!w.bind(actor,90) || w.bind(actor,95)) return 1;
    w.record(42,1,"arm",1,101,7);
    w.record(0,1,"arm",1,101,7);
    w.record(44,1,"arm",NAN,101,7);
    w.record(44,1,std::string(129,'X'),0,102,7);
    w.record(44,1,"before",1,80,7);
    if (w.sequence || w.unattributed!=1 || w.dropped!=2) return 2;
    for (int i=0;i<130;++i) w.record(44,2,"RF12",.2f,120+i,8+i);
    if (w.sequence!=130 || w.dropped!=4 || w.events[1].frame!=137 || w.events[2].sequence!=3) return 3;
    actor.handle++;
    if (!w.bind(actor,300) || w.sequence || w.dropped) return 4;
    w.record(44,2,"RF12",.2f,70'000'000'000ULL,2);
    if (w.sequence) return 5;
    actor.root++;
    if(!w.bind(actor,400)) return 6;
    actor.epoch++;
    if(!w.bind(actor,410)) return 7;
    // A callback stamped before a concurrent read still belongs to this same window.
    if(w.bind(actor,430)) return 8;
    w.record(44,1,"arm",1,423,9);
    if(w.sequence!=1 || !w.bind(actor,cbpc::idleLimitNs+431) || w.sequence) return 9;
    std::cout<<"CBPC sender, lifecycle, expiry and ring controls passed\n";
}
