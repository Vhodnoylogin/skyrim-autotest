#pragma once
#include "UiSupport.h"
#include <filesystem>

namespace observer::world::dialog {
using namespace ui_support;

class MenuChanges final : public RE::BSTEventSink<RE::MenuOpenCloseEvent> {
public:
    std::atomic<std::uint64_t> dialog{0},editor{0},any{0};
    RE::BSEventNotifyControl ProcessEvent(const RE::MenuOpenCloseEvent* event,
        RE::BSTEventSource<RE::MenuOpenCloseEvent>*) override {
        if (event) {
            ++any;
            if (event->menuName=="MessageBoxMenu") ++dialog;
            if (event->menuName=="RaceSex Menu") ++editor;
        }
        return RE::BSEventNotifyControl::kContinue;
    }
};
inline MenuChanges changes;
inline bool watching=false;
inline void watch(RE::UI* ui) {
    if (!watching) {
        ui->AddEventSink<RE::MenuOpenCloseEvent>(&changes);
        watching=true;
    }
}

#ifdef OBSERVER_SE104
inline bool supported() { return true; }
inline RE::MessageBoxData* current() { return RE::MessageBoxMenu::GetCurrentMessageBoxData(); }
inline int cancel(RE::MessageBoxData* box) { return box->cancelButtonIndex; }
inline int offset(RE::MessageBoxData* box) { return box->buttonPressOffset; }
inline void select(RE::MessageBoxData*,int index) { RE::MessageBoxMenu::SelectOption(index); }
#else
// The VR SDK supplies the same data layout but lacks the SE convenience methods.
// Resolve only address-library entries that actually exist on this installation.
inline bool supported() {
    static const bool available=[] {
        const REL::IDDatabase::Offset2ID ids;
        for (auto id:{519819u,51426u})
            if (std::none_of(ids.begin(),ids.end(),[id](const auto& item){return item.id==id && item.offset;}))
                return false;
        return true;
    }();
    return available;
}
inline RE::MessageBoxData* current() {
    static REL::Relocation<RE::BSTArray<RE::MessageBoxData*>*> queue{REL::ID(519819)};
    return queue->empty()?nullptr:queue->back();
}
inline int cancel(RE::MessageBoxData* box) { return box->unk3C; }
inline int offset(RE::MessageBoxData* box) { return box->unk4C; }
inline void select(RE::MessageBoxData* box,int index) {
    // Removing destroys the box. Retain its callback and offset beforehand.
    auto callback=box->callback;
    const auto choice=static_cast<RE::IMessageBoxCallback::Message>(offset(box)+index);
    using Remove=void(*)(RE::MessageBoxMenu*,RE::MessageBoxData*);
    static REL::Relocation<Remove> remove{REL::ID(51426)};
    remove(nullptr,box);
    if (!current()) RE::UIMessageQueue::GetSingleton()->AddMessage("MessageBoxMenu",RE::UI_MESSAGE_TYPE::kHide,nullptr);
    if (callback) callback->Run(choice);
}
#endif

inline std::string setting(const char* key) {
    auto* settings=RE::GameSettingCollection::GetSingleton();
    auto* s=settings?settings->GetSetting(key):nullptr;
    return s && s->GetString()?s->GetString():"";
}
inline bool editorPrompt(const json& message) {
    const int cancelIndex=message.at("cancelIndex");
    if (cancelIndex!=1 && cancelIndex!=-1) return false;
    const auto yes=setting(cancelIndex==1?"sYes":"sOK");
    const auto no=setting(cancelIndex==1?"sNo":"sCancel");
    const auto& prompt=message.at("body");
    return !prompt.empty() && (prompt==setting("sRSMConfirm") || prompt==setting("sRSMFinishedWarning")) &&
        !yes.empty() && !no.empty() && yes!=no && message.at("buttons")==json::array({yes,no});
}
inline json callbackModule(RE::IMessageBoxCallback* callback) {
    if (!callback) return nullptr;
    const void* table=nullptr;
    std::memcpy(&table,callback,sizeof(table));
    HMODULE module{};
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            static_cast<LPCWSTR>(table),&module)) return nullptr;
    wchar_t path[1024]{};
    auto n=GetModuleFileNameW(module,path,1024);
    if (!n || n>=1024) return nullptr;
    auto name=std::filesystem::path(path).filename().u8string();
    return std::string(name.begin(),name.end());
}
inline json provenance(const json& message,RE::MessageBoxData* box,Deadline end) {
    // A message record, a callback's binary and an initiating script are
    // different sources of evidence. A text match cannot identify the caller.
    json matches=json::array();
    bool complete=false;
    if (auto* handler=RE::TESDataHandler::GetSingleton()) {
        const auto& forms=handler->GetFormArray<RE::BGSMessage>();
        auto budget=std::min(end,Clock::now()+std::chrono::milliseconds(20));
        complete=true;
        for (auto* form:forms) {
            if (Clock::now()>=budget || matches.size()>=8) { complete=false; break; }
            if (!form || form->IsDeleted()) continue;
            const auto& labels=message.at("buttons");
            std::size_t i=0;
            bool same=true;
            for (const auto* b:form->menuButtons) {
                if (!b || i>=labels.size() || !b->text.c_str() || labels.at(i)!=b->text.c_str()) {same=false;break;}
                ++i;
            }
            if (!same || i!=labels.size()) continue;
            RE::BSString desc;
            form->GetDescription(desc,form);
            if (!desc.c_str() || message.at("body")!=desc.c_str()) continue;
            auto* first=form->GetFile(0);
            auto* last=form->GetFile();
            matches.push_back({{"form",Hex(form->GetFormID())},
                {"owner",first?json(std::string(first->GetFilename())):json(nullptr)},
                {"winningOverride",last?json(std::string(last->GetFilename())):json(nullptr)}});
        }
    }
    return {{"initiator",nullptr},{"uiProvider",nullptr},{"callbackModule",callbackModule(box->callback.get())},
            {"recordCandidates",std::move(matches)},{"basis","exactBodyAndButtonList"},{"scanComplete",complete}};
}

// A tutorial can cover another modal window. Only offer dismissal for the
// visible stock surface and require a fresh stack observation after a change.
inline Observation tutorial;
inline json tutorialIdentity(RE::UI* ui) {
    auto menu=ui->GetMenu("Tutorial Menu");
    if (!menu || !menu->Modal() || !menu->uiMovie || !foreground(ui,menu.get()) ||
        ui->menuStack.empty() || ui->menuStack.back().get()!=menu.get() ||
        movieAsset(menu->uiMovie.get())!="TutorialMenu.swf") return nullptr;
    return json::array({changes.any.load(),reinterpret_cast<std::uintptr_t>(menu.get()),
        reinterpret_cast<std::uintptr_t>(menu->uiMovie.get())});
}
inline Sample dismissTutorial(RE::UI* ui,const json& args,const Epoch& epoch,Deadline end) {
    const auto id=tutorialIdentity(ui);
    auto* queue=RE::UIMessageQueue::GetSingleton();
    if (!tutorial.consume(args.at("observation"),epoch,id,Clock::now()) || id.is_null() ||
        !queue || !before(epoch,end)) return Sample::failed("tutorialChanged");
    queue->AddMessage("Tutorial Menu",RE::UI_MESSAGE_TYPE::kHide,nullptr);
    return {json{{"dispatched",true}},nullptr};
}

inline Observation observed;
struct Naming {
    std::uint64_t editor=0;
    bool requested=false,confirmed=false,shown=false;
    Epoch epoch;
};
inline Naming naming;
inline Sample execute(RE::UI* ui,Action action,const json& args,const Epoch& epoch,Deadline end) {
    watch(ui);
    auto menu=ui->GetMenu("MessageBoxMenu");
    if (!menu || !menu->OnStack()) {
        observed.reset();
        if (action==Action::answer) return Sample::failed("dialogClosed");
        return {json{{"open",false}},nullptr};
    }
    if (!supported()) return Sample::failed("messageBoxApiUnavailable");
    auto* box=current();
    if (!box || !box->bodyText.c_str() || !box->buttonText.size() || box->buttonText.size()>256)
        return Sample::failed("dialogNotReady");
    json buttons=json::array();
    const std::string body=box->bodyText.c_str();
    if (!utf8(body) || body.size()>32768) return Sample::failed("unsupportedDialogText");
    for (const auto& s:box->buttonText) {
        if (!s.c_str() || s.size()>1024 || !utf8(s.c_str())) return Sample::failed("unsupportedDialogText");
        buttons.push_back(s.c_str());
    }
    json message={{"open",true},{"body",body},{"buttons",std::move(buttons)},{"cancelIndex",cancel(box)}};
    json id=json::array({changes.dialog.load(),reinterpret_cast<std::uintptr_t>(menu.get()),
        reinterpret_cast<std::uintptr_t>(box),reinterpret_cast<std::uintptr_t>(box->callback.get()),offset(box),message});
    const bool finish=naming.requested && naming.epoch==epoch && naming.editor==changes.editor.load() &&
                      ui->IsMenuOpen("RaceSex Menu") && editorPrompt(message);
    if (action==Action::dialog) {
        message["foreground"]=foreground(ui,menu.get());
        message["origin"]=provenance(message,box,end);
        message["origin"]["movieAsset"]=movieAsset(menu->uiMovie.get());
        message["origin"]["relatedAction"]=finish?json("character.finish"):json(nullptr);
        if (!before(epoch,end) || current()!=box) return Sample::failed("dialogChanged");
        message["observation"]=observed.record("dialog",epoch,std::move(id),Clock::now());
        message["finishPrompt"]=finish;
        return {std::move(message),nullptr};
    }
    const int index=args.at("index");
    if (index>=static_cast<int>(box->buttonText.size()) || offset(box)+index>255)
        return Sample::failed("invalidButtonIndex");
    if (!observed.consume(args.at("observation"),epoch,id,Clock::now())) return Sample::failed("dialogChanged");
    if (!foreground(ui,menu.get()) || !before(epoch,end) || !RE::UIMessageQueue::GetSingleton() || current()!=box)
        return Sample::failed("dialogNotForeground");
    if (finish) { naming.confirmed=index==0; naming.requested=false; }
    select(box,index);
    return {json{{"dispatched",true},{"index",index},{"finishConfirmed",finish && index==0}},nullptr};
}
}
