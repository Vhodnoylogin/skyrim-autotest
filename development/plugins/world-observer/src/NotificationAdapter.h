#pragma once
#include "UiSupport.h"
#include <autotest/NotificationHistory.h>

namespace observer::world::notifications {
using namespace ui_support;
inline NotificationHistory history;
inline Sample observe(RE::UI* ui,const Epoch& epoch,Deadline end) {
    auto menu=ui->GetMenu("HUD Menu");
    if (!menu || !menu->OnStack() || !menu->uiMovie || ui->IsMenuOpen("Main Menu") ||
        ui->IsMenuOpen("Loading Menu") || !epoch.generation || loading.load())
        return Sample::failed("hudUnavailable");
    auto* movie=menu->uiMovie.get();
    auto holder=get(movie,"_root.HUDMovieBaseInstance.MessagesInstance");
    if (!holder.IsObject()) holder=get(movie,"_root.HUDMovieBaseInstance.MessagesBlock");
    auto current=member(holder,"ShownMessageArray");
    auto queued=member(holder,"MessageArray");
    if (!current.IsArray() || !queued.IsArray()) return Sample::failed("notificationSurfaceUnavailable");
    const auto count=current.GetArraySize();
    if (count>64) return Sample::failed("notificationLimit");
    std::vector<std::string> lines;
    for(std::uint32_t n=0;n<count;++n) {
        Value entry;
        if (!current.GetElement(n,&entry)) return Sample::failed("notificationChanged");
        auto field=member(member(entry,"TextFieldClip"),"tf1");
        auto message=text(member(field,"text"));
        if (message.empty()) message=text(member(field,"htmlText"));
        if (message.empty()) message=text(entry);
        if (message.empty() || message.size()>4096) return Sample::failed("notificationTextUnavailable");
        lines.push_back(std::move(message));
    }
    if (!before(epoch,end) || current.GetArraySize()!=count) return Sample::failed("notificationChanged");
    auto result=history.observe(epoch,lines,Now());
    result["queued"]=queued.GetArraySize();
    result["scope"]="observedHudMessages";
    return {std::move(result),nullptr};
}
}
