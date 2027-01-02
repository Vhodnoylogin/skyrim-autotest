#include "DashboardView.h"
#include "Client.h"
#include <future>

namespace queue {
namespace {
struct View : DashboardView {
    std::future<Display> pending;
    void init(HWND window) {
        DashboardView::init(window);
        require(SetTimer(window,1,250,nullptr)!=0,"dashboardTimer");
        refresh();
    }
    std::uint64_t started=0;
    void refresh() {
        const auto time=GetTickCount64();
        if(pending.valid()) {
            if(pending.wait_for(std::chrono::seconds(0))==std::future_status::ready)
                render(pending.get());
            else if(time-started>5000 && !prior.lines.empty()) render(format(nullptr));
        }
        if(!pending.valid() && (!started || time-started>=2000)) {
            started=time;
            pending=std::async(std::launch::async,[]{
                try {return format(publicCall("list"));} catch(...) {return format(nullptr);}
            });
        }
    }
};
LRESULT CALLBACK proc(HWND hwnd,UINT message,WPARAM w,LPARAM l) {
    auto* ui=reinterpret_cast<View*>(GetWindowLongPtrW(hwnd,GWLP_USERDATA));
    try {
        switch(message) {
        case WM_CREATE:
            ui=static_cast<View*>(reinterpret_cast<CREATESTRUCTW*>(l)->lpCreateParams);
            SetWindowLongPtrW(hwnd,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(ui));
            ui->init(hwnd);
            return 0;
        case WM_SIZE: if(ui)ui->resize(LOWORD(l),HIWORD(l));return 0;
        case WM_TIMER: if(ui)ui->refresh();return 0;
        case WM_DESTROY: KillTimer(hwnd,1);PostQuitMessage(0);return 0;
        }
    } catch(...) {PostQuitMessage(1);return 0;}
    return DefWindowProcW(hwnd,message,w,l);
}
} // namespace

int dashboard() {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_SYSTEM_AWARE);
    INITCOMMONCONTROLSEX common{sizeof(common),ICC_LISTVIEW_CLASSES};
    require(InitCommonControlsEx(&common)!=FALSE,"controlsUnavailable");
    WNDCLASSW cls{};
    cls.lpfnWndProc=proc;
    cls.hInstance=GetModuleHandleW(nullptr);
    cls.hCursor=LoadCursorW(nullptr,IDC_ARROW);
    cls.hbrBackground=GetSysColorBrush(COLOR_BTNFACE);
    cls.lpszClassName=L"SkyrimLaunchQueue.ReadOnly";
    require(RegisterClassW(&cls)!=0,"dashboardRegistration");
    View ui;
    int dpi=static_cast<int>(GetDpiForSystem());
    HWND window=CreateWindowExW(0,cls.lpszClassName,L"Skyrim Launch Queue   |   Dashboard",
               WS_OVERLAPPEDWINDOW,CW_USEDEFAULT,CW_USEDEFAULT,MulDiv(1060,dpi,96),MulDiv(480,dpi,96),
               nullptr,nullptr,cls.hInstance,&ui);
    require(window!=nullptr,"dashboardCreation");
    ShowWindow(window,SW_SHOWNORMAL);
    MSG message{};
    while(GetMessageW(&message,nullptr,0,0)>0) {TranslateMessage(&message);DispatchMessageW(&message);}
    return static_cast<int>(message.wParam);
}
} // namespace queue
