#pragma once
#include "WorldRuntime.h"
#include <autotest/Observation.h>
#include <algorithm>
#include <cmath>
#include <windows.h>

namespace observer::world::ui_support {
using namespace autotest;
using Value=RE::GFxValue;
inline bool before(const Epoch& epoch,Deadline end) {
    return generation.load()==epoch.generation && Clock::now()<end;
}
inline bool foreground(RE::UI* ui,RE::IMenu* menu) {
    if (!menu || !menu->OnStack() || ui->IsMenuOpen("Loading Menu")) return false;
    bool found=false;
    for (const auto& layer:ui->menuStack) {
        if (!layer) return false;
        if (layer.get()==menu) found=true;
        else if (found && layer->Modal()) return false;
    }
    return found;
}
inline bool utf8(const std::string& text) {
    return text.empty() || MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text.data(),
        static_cast<int>(text.size()),nullptr,0)>0;
}
inline std::string text(const Value& v) {
    if (!v.IsString() || !v.GetString()) return {};
    const std::string s=v.GetString();
    return utf8(s)?s:"";
}
// The Scaleform movie name is useful for a separate provider lookup. A
// runtime filename alone cannot tell which archive or mod supplied the UI.
inline json movieAsset(RE::GFxMovieView* movie) {
    auto* definition=movie?movie->GetMovieDef():nullptr;
    const auto* file=definition?definition->GetFileURL():nullptr;
    if (!file || !*file) return nullptr;
    std::string path=file;
    if (path.size()>512 || !utf8(path)) return nullptr;
    std::replace(path.begin(),path.end(),'\\','/');
    const auto slash=path.find_last_of('/');
    if (slash!=path.npos) path.erase(0,slash+1);
    if (path.empty() || path=="." || path==".." ||
        path.find_first_of(":?#")!=path.npos ||
        std::any_of(path.begin(),path.end(),[](unsigned char c){return c<32 || c==127;})) return nullptr;
    return path;
}
inline Value get(RE::GFxMovieView* movie,const std::string& path) {
    Value result;
    movie->GetVariable(&result,path.c_str());
    return result;
}
inline Value member(const Value& value,const char* field) {
    Value result;
    if (value.IsObject()) value.GetMember(field,&result);
    return result;
}
inline bool truth(const Value& v) {
    return (v.IsBool() && v.GetBool()) || (v.IsNumber() && v.GetNumber()==1);
}
inline bool validPath(std::string_view s) {
    if (s=="_root") return true;
    if (!s.starts_with("_root.") || s.back()=='.' || s.size()>512) return false;
    std::size_t parts=0;
    for (s.remove_prefix(6);!s.empty();) {
        auto dot=s.find('.');
        auto token=s.substr(0,dot);
        if (token.empty() || ++parts>32 || token.size()>128 || token=="__proto__" ||
            token=="_parent" || token=="_global" || token=="constructor" || token=="prototype" ||
            token.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")!=s.npos)
            return false;
        if (dot==s.npos) break;
        s.remove_prefix(dot+1);
    }
    return true;
}
inline json simple(const Value& v) {
    if (v.IsBool()) return {{"kind","boolean"},{"value",v.GetBool()}};
    if (v.IsNumber() && std::isfinite(v.GetNumber())) return {{"kind","number"},{"value",v.GetNumber()}};
    if (v.IsString()) {
        const std::string s=v.GetString()?v.GetString():"";
        if (s.size()>4096 || !utf8(s)) return {{"kind","string"},{"omitted",true},{"bytes",s.size()}};
        return {{"kind","string"},{"value",s}};
    }
    if (v.IsArray()) return {{"kind","array"},{"size",v.GetArraySize()}};
    if (v.IsDisplayObject()) return {{"kind","display"}};
    if (v.IsObject()) return {{"kind","object"}};
    if (v.IsNull()) return {{"kind","null"}};
    return {{"kind","unavailable"}};
}
inline Sample inspect(RE::UI* ui,const json& args,Deadline end) {
    const auto name=args.at("name").get<std::string>();
    const auto path=args.value("path",std::string("_root"));
    if (!validPath(path)) return Sample::failed("invalidUiPath");
    auto menu=ui->GetMenu(name);
    if (!menu || !menu->OnStack() || !menu->uiMovie) return Sample::failed("menuMovieUnavailable");
    auto v=get(menu->uiMovie.get(),path);
    if (v.IsUndefined()) return Sample::failed("nodeUnavailable");
    auto out=simple(v);
    bool partial=out.contains("omitted");
    json values=json::object();
    auto add=[&](const char* key,const Value& child) {
        if (!key || !*key || !utf8(key) || std::strlen(key)>128 || values.size()>=128 ||
            Clock::now()>=end) { partial=true; return; }
        if (child.IsUndefined()) return;
        auto row=simple(child);
        if (row.contains("omitted")) partial=true;
        values[key]=std::move(row);
    };
    if (v.IsArray()) {
        const auto length=v.GetArraySize();
        for (std::uint32_t i=0;i<length && i<128 && Clock::now()<end;++i) {
            Value child;
            if (v.GetElement(i,&child)) add(std::to_string(i).c_str(),child);
        }
        partial=partial || values.size()!=length;
    } else if (v.IsObject()) {
        if (v.IsDisplayObject()) for (auto field:{"_name","_visible","_alpha","enabled","text","htmlText",
                "selectedIndex","entryList","selectedEntry","label","_currentframe","_totalframes"})
            add(field,member(v,field));
        v.VisitMembers(std::move(add));
    }
    out.update({{"name",name},{"path",path},{"members",std::move(values)},{"truncated",partial},
                {"foreground",foreground(ui,menu.get())},{"movieAsset",movieAsset(menu->uiMovie.get())}});
    return {std::move(out),nullptr};
}
}
