#include "Upgrade.h"
#include "Store.h"
#include <iostream>

namespace {
using namespace queue;
struct Empty final : Provider {
    bool active=false;
    Observation scan() override {
        return {true,now(),active?Json::array({"busy"}):Json::array()};
    }
    Json proof(const Json&,const Json&) override {throw Refusal("unused");}
    void validateTarget(const Json&) override {}
};

template<class Fun> void refused(Fun f,const char* code) {
    try {f();} catch(const Refusal& r) {if(std::string(r.what())==code)return;throw;}
    throw Refusal("unexpectedAcceptance");
}

void verify(const Path& sample) {
    namespace fs=std::filesystem;
    const Path root=fs::current_path()/("transition-"+launch::randomId());
    require(fs::create_directory(root),"testRoot");
    Layout paths{root/"board.sqlite3",root};
    Empty host;
    if(!sample.empty()) {
        // Only the copy under this newly created directory can be migrated.
        sql::Connection source(sample,SQLITE_OPEN_READONLY);
        {
            sql::Connection target(paths.legacy);
            auto backup=sqlite3_backup_init(target.db,"main",source.db,"main");
            require(backup!=nullptr,"sampleUnavailable");
            int done=sqlite3_backup_step(backup,-1);
            int rc=sqlite3_backup_finish(backup);
            require(done==SQLITE_DONE && rc==SQLITE_OK,"sampleCopy");
        }
        auto report=transition(paths,host,false);
        const auto back=transition(paths,host,true);
        require(report.at("imported")==back.at("imported"),"changedHistory");
        std::cout<<report.at("imported")<<" closed entries copied and rolled back\n";
        require(root.parent_path()==fs::current_path() && root.filename().native().starts_with(L"transition-"),"cleanupRoot");
        fs::remove_all(root);
        return;
    }
    auto forward=[&]{return transition(paths,host,false);};
    auto back=[&]{return transition(paths,host,true);};
    host.active=true;
    refused(forward,"hostNotQuiescent");
    host.active=false;
    require(forward().at("imported")==0,"newInstall");
    requirePrepared(paths);
    {
        sql::Connection n(paths.db());
        n.exec("INSERT INTO tickets(id,state,body,owner) VALUES('prior','queued','{}','test')");
        refused([&]{changeNative(paths,host,true);},"nativeNotDrained");
        n.exec("UPDATE tickets SET state='closed'");
        n.exec("INSERT INTO events(id,ticks,event) VALUES('prior','1','closed')");
    }
    host.active=true;
    refused([&]{changeNative(paths,host,true);},"hostNotQuiescent");
    host.active=false;
    auto v7=changeNative(paths,host,true);
    require(v7.at("active")=="0.7.0" && fs::is_regular_file(root/field(v7,"backup")),"revertedNative");
    refused([&]{requirePrepared(paths);},"wrongNativeStore");
    requirePrepared(paths,1);
    {
        sql::Connection previous(paths.db());
        previous.exec("INSERT INTO tickets(id,state,body,owner) VALUES('added','closed','{}','test')");
        previous.exec("INSERT INTO events(id,ticks,event) VALUES('added','2','closed')");
    }
    auto v8=changeNative(paths,host,false);
    require(v8.at("active")=="0.8.0" && fs::is_regular_file(root/field(v8,"backup")),"upgradedNative");
    requirePrepared(paths);
    refused([&]{changeNative(paths,host,false);},"wrongNativeStore");
    {
        sql::Connection n(paths.db());
        sql::Statement history(n,"SELECT id FROM events ORDER BY seq");
        require(history.next() && history.text(0)=="prior" && history.next() &&
                history.text(0)=="added" && !history.next(),"historyChanged");
    }
    require(back().at("active")=="0.6.0","newRollback");
    refused([&]{requirePrepared(paths);},"boardVersion");
    // Simulate a real legacy history in a different native directory.
    paths.runtime=root/"new";
    fs::create_directory(paths.runtime);
    {
        sql::Connection old(paths.legacy);
        old.exec("INSERT INTO notices VALUES(2,'x','Requester','build','se',1),(7,'y','Прогон','next','vr',0)");
        refused(forward,"boardNotDrained");
        old.exec("UPDATE notices SET closed=1");
        old.exec("CREATE TABLE occupant(slot INTEGER PRIMARY KEY,id TEXT,mode TEXT,owner INTEGER);"
                 "INSERT INTO occupant VALUES(1,'y','acquired',1)");
        refused(forward,"sessionActive");
        old.exec("DELETE FROM occupant");
    }
    {
        Exclusive owner(paths.runtime);
        refused(forward,"brokerAlreadyActive");
    }
    require(forward().at("imported")==2,"historyCount");
    requirePrepared(paths);
    {
        sql::Connection n(paths.db());
        n.exec("INSERT INTO tickets(id,state,body,owner) VALUES('active','recovery','{}','test')");
        refused(back,"nativeNotDrained");
        n.exec("UPDATE tickets SET state='closed'");
        n.exec("UPDATE legacy SET requester='changed' WHERE seq=7");
        refused(back,"changedArchive");
        n.exec("UPDATE legacy SET requester='Прогон' WHERE seq=7");
    }
    require(back().at("active")=="0.6.0","rollback");
    require(forward().at("imported")==2,"retry");
    require(back().at("active")=="0.6.0","rollbackAgain");
    {
        sql::Connection old(paths.legacy);
        old.exec("INSERT INTO notices VALUES(9,'z','next','more','se',1)");
    }
    refused(forward,"shortArchive");
    require(root.parent_path()==fs::current_path() && root.filename().native().starts_with(L"transition-"),"cleanupRoot");
    fs::remove_all(root);
}
}
int wmain(int argc,wchar_t** argv) {
    try {verify(argc==2?Path(argv[1]):Path{}); std::cout<<"Migration, exclusive ownership and rollback passed\n";}
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
