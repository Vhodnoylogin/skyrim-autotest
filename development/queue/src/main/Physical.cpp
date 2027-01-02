#include "Manager.h"
#include <windows.h>
#include <set>

namespace queue {
namespace {
namespace fs=std::filesystem;
// Resolve junctions through a directory handle. The physical ID is stable
// across case differences, drive aliases and alternative mount points.
std::string directoryId(const fs::path& path) {
    const auto handle=CreateFileW(path.c_str(),FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS,nullptr);
    require(handle!=INVALID_HANDLE_VALUE,"storageUnavailable");
    FILE_ID_INFO id{};
    FILE_BASIC_INFO info{};
    const auto valid=GetFileInformationByHandleEx(handle,FileIdInfo,&id,sizeof(id)) &&
        GetFileInformationByHandleEx(handle,FileBasicInfo,&info,sizeof(info)) &&
        (info.FileAttributes & FILE_ATTRIBUTE_DIRECTORY);
    CloseHandle(handle);
    require(valid,"storageIdentityUnavailable");
    return launch::sha256(std::string(reinterpret_cast<const char*>(&id),sizeof(id)));
}
}
Json physicalResources(const Target& t) {
    Json keys=Json::object(),parents=Json::object();
    std::map<fs::path,std::string> seen;
    auto identify=[&](const fs::path& path) {
        auto [entry,added]=seen.emplace(path,std::string{});
        if (added) entry->second=directoryId(path);
        return entry->second;
    };
    auto add=[&](const std::string& name,const fs::path& path) {
        std::error_code ec;
        auto resolved=fs::canonical(path,ec);
        require(!ec && resolved.is_absolute() && resolved!=resolved.root_path(),"storageUnavailable");
        keys[name]=identify(resolved);
        do {
            resolved=resolved.parent_path();
            parents[identify(resolved)]=true;
        } while(resolved!=resolved.root_path());
    };
    add("gameRoot",t.game.parent_path());
    add("manager",t.manager.parent_path());
    keys["bridgePort"]="bridge:"+std::to_string(t.port);
    if(t.wanted!=t.port) keys["bridgeWanted"]="bridge:"+std::to_string(t.wanted);
    if(!t.storage.empty()) {
        add("data",t.game.parent_path()/"Data");
        for(const auto& [name,path]:t.storage) add(name,path);
    }
    return {{"keys",std::move(keys)},{"parents",std::move(parents)},{"isolated",t.storage.size()==5}};
}
} // namespace queue
