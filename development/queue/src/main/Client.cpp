#include "Client.h"
#include <windows.h>
#include <sddl.h>

namespace queue {
namespace {
struct File {
    HANDLE handle;
    explicit File(HANDLE file):handle(file) {}
    File(const File&)=delete;
    ~File(){if(handle!=INVALID_HANDLE_VALUE)CloseHandle(handle);}
};
void validTicketPath(const Path& path) {
    require(path.is_absolute() && path.root_name().native().size()==2 && path.has_filename() &&
            std::filesystem::is_directory(path.parent_path()) &&
            !std::filesystem::equivalent(path.parent_path(),launch::self().image.parent_path()),"useAbsoluteTicketFile");
}
} // namespace

Json local(Json request) {
    request["protocol"]=launch::protocol;
    request["version"]=launch::version;
    auto wire=launch::exchange(launch::productionChannel(),launch::installedServer(),
                                request.dump(),std::chrono::steady_clock::now()+std::chrono::seconds(20));
    auto reply=parse(wire);
    require(reply.at("protocol")==launch::protocol && reply.at("version")==launch::version,"versionMismatch");
    return reply;
}
Json publicCall(const std::string& op) {return local({{"op",op}});}

std::string newTicket(const Path& path) {
    validTicketPath(path);
    auto id=launch::randomId();
    const Json values{{"id",id},{"ownerKey",launch::randomId()+launch::randomId()}};
    const auto bytes=values.dump();
    PSECURITY_DESCRIPTOR policy=nullptr;
    require(ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:P(A;;GA;;;OW)",SDDL_REVISION_1,&policy,nullptr)!=0,
            "ownerPermissions");
    SECURITY_ATTRIBUTES options{sizeof(SECURITY_ATTRIBUTES),policy,FALSE};
    File file(CreateFileW(path.c_str(),GENERIC_WRITE,0,&options,CREATE_NEW,FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    LocalFree(policy);
    require(file.handle!=INVALID_HANDLE_VALUE,"cannotCreateTicket");
    DWORD count=0;
    require(WriteFile(file.handle,bytes.data(),static_cast<DWORD>(bytes.size()),&count,nullptr) &&
            count==bytes.size() && FlushFileBuffers(file.handle),"ticketNotSaved");
    return id;
}
Json ticketCredentials(const Path& path) {
    validTicketPath(path);
    File file(CreateFileW(path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,
                          FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    BY_HANDLE_FILE_INFORMATION info{};
    require(file.handle!=INVALID_HANDLE_VALUE && GetFileInformationByHandle(file.handle,&info) &&
            info.nNumberOfLinks==1 && !(info.dwFileAttributes&(FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DIRECTORY)) &&
            !info.nFileSizeHigh && info.nFileSizeLow<=512,"invalidTicketFile");
    char data[512]{};DWORD size=0;
    require(ReadFile(file.handle,data,sizeof(data),&size,nullptr) && size==info.nFileSizeLow,"ticketUnavailable");
    auto result=parse({data,size});
    fields(result,{"id","ownerKey"});
    key(result,"id"); key(result,"ownerKey",64);
    return result;
}
} // namespace queue
