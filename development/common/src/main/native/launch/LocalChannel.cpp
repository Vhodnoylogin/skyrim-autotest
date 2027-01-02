#include "LocalChannel.h"
#include <windows.h>
#include <sddl.h>
#include <shlobj.h>
#include <bcrypt.h>
#include <algorithm>
#include <array>
#include <stdexcept>
#include <vector>

namespace launch {
namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

void need(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}
struct Handle {
    HANDLE value;
    explicit Handle(HANDLE h):value(h){}
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    ~Handle(){ if (valid()) CloseHandle(value); }
    bool valid() const { return value && value != INVALID_HANDLE_VALUE; }
};

std::wstring sid() {
    HANDLE t = nullptr;
    need(OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&t)!=0,"processToken");
    Handle token(t);
    DWORD bytes=0;
    GetTokenInformation(t,TokenUser,nullptr,0,&bytes);
    std::vector<unsigned char> buffer(bytes);
    need(GetTokenInformation(t,TokenUser,buffer.data(),bytes,&bytes)!=0,"tokenUser");
    auto user = reinterpret_cast<TOKEN_USER*>(buffer.data());
    LPWSTR value=nullptr;
    need(ConvertSidToStringSidW(user->User.Sid,&value)!=0,"tokenSid");
    std::wstring out(value);
    LocalFree(value);
    return out;
}

DWORD remaining(End end) {
    const auto ms=std::chrono::ceil<std::chrono::milliseconds>(end-Clock::now()).count();
    return static_cast<DWORD>(std::clamp<long long>(ms,0,30000));
}

// Always complete or cancel before the OVERLAPPED or its buffer go out of scope.
template<class Start>
bool io(HANDLE pipe,End end,Start start,DWORD& bytes,bool connect=false) {
    Handle done(CreateEventW(nullptr,TRUE,FALSE,nullptr));
    if (!done.valid() || Clock::now()>=end) return false;
    OVERLAPPED op{};
    op.hEvent=done.value;
    if (!start(&op)) {
        const DWORD e=GetLastError();
        if (connect && e==ERROR_PIPE_CONNECTED) return true;
        if (e!=ERROR_IO_PENDING) return false;
        if (WaitForSingleObject(done.value,remaining(end))!=WAIT_OBJECT_0) {
            CancelIoEx(pipe,&op);
            GetOverlappedResult(pipe,&op,&bytes,TRUE);
            return false;
        }
    }
    return GetOverlappedResult(pipe,&op,&bytes,FALSE)!=FALSE;
}

void send(HANDLE pipe,std::string_view message,End end) {
    DWORD bytes=0;
    need(io(pipe,end,[&](OVERLAPPED* op){
            return WriteFile(pipe,message.data(),static_cast<DWORD>(message.size()),nullptr,op);
         },bytes) && bytes==message.size(),"channelWrite");
}
std::string receive(HANDLE pipe,std::size_t maximum,End end) {
    std::string message(maximum,'\0');
    DWORD bytes=0;
    need(io(pipe,end,[&](OVERLAPPED* op){
            return ReadFile(pipe,message.data(),static_cast<DWORD>(maximum),nullptr,op);
         },bytes) && bytes && bytes<=maximum,"channelRead");
    message.resize(bytes);
    return message;
}

bool samePath(const std::filesystem::path& a,const std::filesystem::path& b) {
    return a.is_absolute() && b.is_absolute() &&
           CompareStringOrdinal(a.c_str(),-1,b.c_str(),-1,TRUE)==CSTR_EQUAL;
}
}  // namespace

std::string utf8(std::wstring_view text) {
    if (text.empty()) return {};
    need(text.size()<=INT_MAX,"textLimit");
    auto n=static_cast<int>(text.size());
    auto size=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),n,nullptr,0,nullptr,nullptr);
    need(size>0,"invalidUtf16");
    std::string out(size,'\0');
    need(WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),n,out.data(),size,nullptr,nullptr)==size,"utf8");
    return out;
}
std::wstring wide(std::string_view text) {
    if (text.empty()) return {};
    need(text.size()<=INT_MAX,"textLimit");
    auto n=static_cast<int>(text.size());
    auto size=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text.data(),n,nullptr,0);
    need(size>0,"invalidUtf8");
    std::wstring out(size,L'\0');
    need(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text.data(),n,out.data(),size)==size,"utf16");
    return out;
}

Peer identity(std::uint32_t pid) {
    Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,FALSE,pid));
    need(process.valid(),"processUnavailable");
    FILETIME created{},exited{},kernel{},user{};
    std::wstring path(32768,L'\0');
    DWORD n=static_cast<DWORD>(path.size());
    need(GetProcessTimes(process.value,&created,&exited,&kernel,&user)!=0 &&
         QueryFullProcessImageNameW(process.value,0,path.data(),&n)!=0 &&
         WaitForSingleObject(process.value,0)==WAIT_TIMEOUT,"processChanged");
    const auto ticks=(static_cast<std::uint64_t>(created.dwHighDateTime)<<32) | created.dwLowDateTime;
    path.resize(n);
    return {pid,std::to_string(ticks),path};
}
Peer self() { return identity(GetCurrentProcessId()); }
std::wstring productionChannel() { return L"Skyrim.LaunchQueue.1."+sid(); }
std::filesystem::path installedServer() {
    PWSTR path=nullptr;
    need(SUCCEEDED(SHGetKnownFolderPath(FOLDERID_LocalAppData,KF_FLAG_DONT_VERIFY,nullptr,&path)),"localAppData");
    auto root=std::filesystem::path(path);
    CoTaskMemFree(path);
    return root/L"Skyrim Launch Queue"/L"SkyrimLaunchQueue.exe";
}
std::string randomId() {
    std::array<unsigned char,16> bytes{};
    need(BCryptGenRandom(nullptr,bytes.data(),static_cast<ULONG>(bytes.size()),BCRYPT_USE_SYSTEM_PREFERRED_RNG)==0,
         "nonceUnavailable");
    std::string id;
    for (auto b:bytes) {
        constexpr char hex[]="0123456789abcdef";
        id+=hex[b>>4]; id+=hex[b&15];
    }
    return id;
}

std::string sha256(std::string_view data) {
    need(data.size()<=ULONG_MAX,"digestInput");
    std::array<unsigned char,32> bytes{};
    const auto status=BCryptHash(BCRYPT_SHA256_ALG_HANDLE,nullptr,0,
        reinterpret_cast<PUCHAR>(const_cast<char*>(data.data())),static_cast<ULONG>(data.size()),
        bytes.data(),static_cast<ULONG>(bytes.size()));
    need(status==0,"digestUnavailable");
    std::string out;
    for(auto b:bytes) {
        constexpr char hex[]="0123456789abcdef";
        out+=hex[b>>4]; out+=hex[b&15];
    }
    return out;
}

static std::wstring pipeName(const std::wstring& endpoint) {
    need(!endpoint.empty() && endpoint.size()<=200 &&
         endpoint.find_first_not_of(L"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_")==endpoint.npos,
         "channelName");
    return LR"(\\.\pipe\)"+endpoint;
}
std::string exchange(const std::wstring& endpoint,const std::filesystem::path& expectedServer,
                     std::string_view request, End end) {
    need(!request.empty() && request.size()<=requestLimit,"requestSize");
    const auto name=pipeName(endpoint);
    for (;;) {
        need(Clock::now()<end,"brokerBusy");
        Handle pipe(CreateFileW(name.c_str(),GENERIC_READ|GENERIC_WRITE,0,nullptr,OPEN_EXISTING,
                         FILE_FLAG_OVERLAPPED|SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION,nullptr));
        if (!pipe.valid()) {
            const auto code=GetLastError();
            if (code!=ERROR_PIPE_BUSY) throw std::runtime_error("brokerUnavailable:"+std::to_string(code));
            const auto wait=remaining(end);
            need(wait>0 && WaitNamedPipeW(name.c_str(),wait)!=0,"brokerBusy");
            continue;
        }
        ULONG pid=0;
        need(GetNamedPipeServerProcessId(pipe.value,&pid)!=0 && samePath(identity(pid).image,expectedServer),
             "unexpectedBroker");
        DWORD mode=PIPE_READMODE_MESSAGE;
        need(SetNamedPipeHandleState(pipe.value,&mode,nullptr,nullptr)!=0,"channelMode");
        send(pipe.value,request,end);
        std::string reply=receive(pipe.value,responseLimit,end);
        // A short acknowledgement avoids an unbounded FlushFileBuffers on a dead peer.
        send(pipe.value,"+",end);
        return reply;
    }
}
void serve(const std::wstring& endpoint,const Handler& respond,const std::function<bool()>& stop) {
    const auto policy=L"D:P(A;;GA;;;"+sid()+L")";
    PSECURITY_DESCRIPTOR sd=nullptr;
    need(ConvertStringSecurityDescriptorToSecurityDescriptorW(policy.c_str(),SDDL_REVISION_1,&sd,nullptr)!=0,"channelAcl");
    SECURITY_ATTRIBUTES attrs{sizeof(SECURITY_ATTRIBUTES),sd,FALSE};
    Handle pipe(CreateNamedPipeW(pipeName(endpoint).c_str(),
        PIPE_ACCESS_DUPLEX|FILE_FLAG_OVERLAPPED|FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_MESSAGE|PIPE_READMODE_MESSAGE|PIPE_WAIT|PIPE_REJECT_REMOTE_CLIENTS,
        1,static_cast<DWORD>(responseLimit),static_cast<DWORD>(requestLimit),1000,&attrs));
    LocalFree(sd);
    need(pipe.valid(),"brokerAlreadyActive");
    while(!stop()) {
        DWORD value=0;
        if (io(pipe.value,Clock::now()+500ms,[&](OVERLAPPED* op){return ConnectNamedPipe(pipe.value,op);},value,true)) {
            try {
                ULONG pid=0;
                need(GetNamedPipeClientProcessId(pipe.value,&pid)!=0,"missingClient");
                auto peer=identity(pid);
                const auto input=receive(pipe.value,requestLimit,Clock::now()+1500ms);
                need(identity(pid)==peer,"clientChanged");
                auto output=respond(peer,input);
                need(!output.empty() && output.size()<=responseLimit,"responseSize");
                send(pipe.value,output,Clock::now()+1500ms);
                receive(pipe.value,1,Clock::now()+500ms);
            } catch (...) { /* never replay a disconnected call */ }
        }
        DisconnectNamedPipe(pipe.value);
    }
}
}  // namespace launch
