#include "DashboardView.h"
#include <iostream>

namespace {
using namespace queue;
struct HiddenWindow {
    HWND parent=CreateWindowExW(0,L"STATIC",nullptr,WS_OVERLAPPEDWINDOW,0,0,1100,500,
                                nullptr,nullptr,GetModuleHandleW(nullptr),nullptr);
    ~HiddenWindow(){if(parent) DestroyWindow(parent);}
};
std::wstring cell(HWND table,int row,int column) {
    wchar_t text[512]{};
    ListView_GetItemText(table,row,column,text,512);
    return text;
}
void run() {
    INITCOMMONCONTROLSEX controls{sizeof(controls),ICC_LISTVIEW_CLASSES};
    require(InitCommonControlsEx(&controls)!=FALSE,"commonControls");
    DashboardView ui;
    HiddenWindow window;
    require(window.parent && !IsWindowVisible(window.parent),"hiddenTest");
    ui.init(window.parent);
    ui.resize(0,0);
    ui.resize(1060,480);
    require(Header_GetItemCount(ListView_GetHeader(ui.table))==5,"columnCount");
    auto check=[&](const Json& snapshot) {
        auto data=format(snapshot);
        ui.render(data);
        wchar_t title[512]{};
        GetWindowTextW(ui.label,title,512);
        require(title==data.title && ListView_GetItemCount(ui.table)==static_cast<int>(data.lines.size()),"snapshotSize");
        for(std::size_t row=0;row<data.lines.size();++row)
            for(int col=0;col<5;++col)
                require(cell(ui.table,static_cast<int>(row),col)==data.lines[row][col],"staleCell");
        require(!IsWindowVisible(window.parent),"visibleTest");
    };
    check(nullptr);
    Json page{{"ok",true},{"complete",true},{"tickets",Json::array()},{"processes",Json::array()}};
    check(page);
    Json request{{"sequence",1},{"ageMs",61000},{"state","acquired"},
                 {"spec",{{"target","vr-test"},{"mode","virtual"},{"requester","Тест VR"}}}};
    page["tickets"].push_back(request);
    page["processes"].push_back({{"kind","mo2"},{"pid",234},{"target","vr-test"},
                                 {"profile","Пример профиля"},{"reason","environmentReserved"}});
    page["processes"].push_back({{"kind","vortex"},{"pid",345},{"reason","vortexBridgeUnavailable"}});
    check(page);
    require(cell(ui.table,0,0)==L"#1  Тест VR" && cell(ui.table,1,4)==L"Пример профиля","unicode");
    page["complete"]=false;
    page["tickets"][0]["state"]="recovery";
    page["tickets"][0]["reason"]="heartbeatExpired";
    page["processes"].erase(0);
    check(page);
    check(page);
    check(nullptr);
    require(cell(ui.table,0,1)==L"Offline" && cell(ui.table,0,4).empty(),"offline");
}
} // namespace

int main() {
    try { run(); std::cout<<"Hidden Win32 Dashboard passed, six updates, no broker contact\n"; }
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
