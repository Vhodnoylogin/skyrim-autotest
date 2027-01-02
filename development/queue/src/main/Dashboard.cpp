#include "Display.h"
#include "Client.h"
#include <windows.h>
#include <commctrl.h>
#include <future>

namespace queue {
namespace {
struct View {
    HWND label=nullptr,table=nullptr;
    HFONT title=nullptr,normal=nullptr;
    std::future<Display> pending;
    Display prior;
    int spacing=0;
    ~View() {
        if(title) DeleteObject(title);
        if(normal) DeleteObject(normal);
    }

    void init(HWND window) {
        int dpi=static_cast<int>(GetDpiForWindow(window));
        spacing=MulDiv(14,dpi,96);
        title=CreateFontW(-MulDiv(17,dpi,96),0,0,0,FW_SEMIBOLD,0,0,0,DEFAULT_CHARSET,
                          OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Segoe UI");
        normal=CreateFontW(-MulDiv(14,dpi,96),0,0,0,FW_NORMAL,0,0,0,DEFAULT_CHARSET,
                           OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Segoe UI");
        label=CreateWindowExW(0,L"STATIC",L"Contacting the local Queue broker...",WS_CHILD|WS_VISIBLE|SS_LEFTNOWORDWRAP,
                              0,0,0,0,window,nullptr,nullptr,nullptr);
        table=CreateWindowExW(0,WC_LISTVIEWW,L"",WS_CHILD|WS_VISIBLE|WS_TABSTOP|LVS_REPORT|LVS_SINGLESEL|
                              LVS_NOSORTHEADER|LVS_SHOWSELALWAYS,0,0,0,0,window,nullptr,nullptr,nullptr);
        SendMessageW(label,WM_SETFONT,reinterpret_cast<WPARAM>(title),TRUE);
        SendMessageW(table,WM_SETFONT,reinterpret_cast<WPARAM>(normal),TRUE);
        ListView_SetExtendedListViewStyle(table,LVS_EX_DOUBLEBUFFER|LVS_EX_FULLROWSELECT|LVS_EX_LABELTIP);
        const wchar_t* headers[]={L"Owner / process",L"State",L"Target",L"Reason",L"Age / profile"};
        constexpr int widths[]={230,130,238,216,180};
        for(int col=0;col<5;++col) {
            LVCOLUMNW item{};
            item.mask=LVCF_TEXT|LVCF_WIDTH;
            item.cx=MulDiv(widths[col],dpi,96);
            item.pszText=const_cast<wchar_t*>(headers[col]);
            ListView_InsertColumn(table,col,&item);
        }
        SetTimer(window,1,250,nullptr);
        refresh();
    }
    void resize(int width,int height) const {
        MoveWindow(label,spacing,spacing,width-2*spacing,spacing*2,TRUE);
        MoveWindow(table,spacing,spacing*3,width-2*spacing,height-spacing*4,TRUE);
    }
    void render(Display snapshot) {
        if(snapshot.title!=prior.title) SetWindowTextW(label,snapshot.title.c_str());
        if(snapshot.lines!=prior.lines) {
            SendMessageW(table,WM_SETREDRAW,FALSE,0);
            const int oldCount=ListView_GetItemCount(table);
            for(int i=oldCount-1;i>=static_cast<int>(snapshot.lines.size());--i) ListView_DeleteItem(table,i);
            int i=0;
            for(auto& line:snapshot.lines) {
                if(i>=oldCount) {
                    LVITEMW item{};
                    item.mask=LVIF_TEXT;item.iItem=i;item.pszText=line[0].data();
                    ListView_InsertItem(table,&item);
                }
                for(int col=0;col<5;++col) ListView_SetItemText(table,i,col,line[col].data());
                ++i;
            }
            SendMessageW(table,WM_SETREDRAW,TRUE,0);
            RedrawWindow(table,nullptr,nullptr,RDW_INVALIDATE|RDW_ALLCHILDREN);
        }
        prior=std::move(snapshot);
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
