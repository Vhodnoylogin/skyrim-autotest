#pragma once
#include "Display.h"
#include <windows.h>
#include <commctrl.h>

namespace queue {
// Updates only these native controls. No timer, IPC or process access here.
struct DashboardView {
    DashboardView()=default;
    DashboardView(const DashboardView&)=delete;
    HWND label=nullptr,table=nullptr;
    HFONT title=nullptr,normal=nullptr;
    Display prior;
    int spacing=0;
    ~DashboardView() {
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
        require(title && normal && label && table,"dashboardControls");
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
    }
    void resize(int width,int height) const {
        const int inner=width>2*spacing?width-2*spacing:0;
        MoveWindow(label,spacing,spacing,inner,spacing*2,TRUE);
        MoveWindow(table,spacing,spacing*3,inner,height>spacing*4?height-spacing*4:0,TRUE);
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
};
} // namespace queue
