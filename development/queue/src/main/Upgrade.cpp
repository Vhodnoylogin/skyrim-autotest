#include "Upgrade.h"
#include "Store.h"
#include <windows.h>
#include <memory>

namespace queue {
namespace fs=std::filesystem;
using sql::Connection;
using sql::Statement;

Exclusive::Exclusive(const Path& runtime) {
    require(fs::is_directory(runtime),"runtimeDirectory");
    lock_=CreateFileW((runtime/"broker.lock").c_str(),GENERIC_READ|GENERIC_WRITE,0,nullptr,
                      OPEN_ALWAYS,FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
    require(lock_!=INVALID_HANDLE_VALUE,"brokerAlreadyActive");
}
Exclusive::~Exclusive(){CloseHandle(lock_);}

namespace {
constexpr int boardId=0x53415442;
constexpr int disabled=7;
std::string scalar(Connection& db,const char* sql) {
    Statement st(db,sql);
    require(st.next(),"noResult");
    auto value=st.text(0);
    require(!st.next(),"ambiguousResult");
    return value;
}
void check(Connection& db,int version) {
    require(scalar(db,"PRAGMA application_id")==std::to_string(boardId) &&
            scalar(db,"PRAGMA user_version")==std::to_string(version),"boardVersion");
    require(scalar(db,"PRAGMA quick_check")=="ok","invalidBoard");
    require(scalar(db,"SELECT COUNT(*) FROM notices WHERE closed!=1 OR closed IS NULL")=="0","boardNotDrained");
    if(scalar(db,"SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='occupant'")=="1")
        require(scalar(db,"SELECT COUNT(*) FROM occupant")=="0","sessionActive");
    if(scalar(db,"SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='routes'")=="1")
        require(scalar(db,"SELECT COUNT(*) FROM routes")=="0","pendingHandoff");
}
void quiescent(Provider& source) {
    auto observed=source.scan();
    require(observed.fresh(now()) && observed.rows.empty(),"hostNotQuiescent");
}
void nativeDrained(Connection& db,int version=2) {
    require(scalar(db,"PRAGMA application_id")=="1397836849" && scalar(db,"PRAGMA user_version")==std::to_string(version) &&
            scalar(db,"PRAGMA quick_check")=="ok","wrongNativeStore");
    require(scalar(db,"SELECT COUNT(*) FROM tickets WHERE state!='closed'")=="0","nativeNotDrained");
    if (version==2) require(scalar(db,"SELECT COUNT(*) FROM reservations")=="0","nativeNotDrained");
}

void copyBoard(const Path& path,Connection& source,int nativeVersion=0) {
    // No overwrite. An earlier failed transition may leave a verified snapshot.
    if(fs::exists(path)) return;
    auto staging=path.parent_path()/("staging-"+launch::randomId()+".sqlite3");
    {
        Connection target(staging);
        auto backup=sqlite3_backup_init(target.db,"main",source.db,"main");
        require(backup!=nullptr,"backupUnavailable");
        const int done=sqlite3_backup_step(backup,-1);
        const int finished=sqlite3_backup_finish(backup);
        require(done==SQLITE_DONE && finished==SQLITE_OK,"backupFailed");
        if(nativeVersion) nativeDrained(target,nativeVersion);
        else check(target,1);
    }
    require(MoveFileExW(staging.c_str(),path.c_str(),MOVEFILE_WRITE_THROUGH)!=0,"backupConflict");
}

constexpr const char* original="SELECT sequence,id,requester,build,edition FROM notices ORDER BY sequence";
constexpr const char* archive="SELECT seq,id,requester,build,edition FROM legacy ORDER BY seq";
std::size_t compare(Connection& one,Connection& two,bool native) {
    Statement a(one,original),b(two,native?archive:original);
    std::size_t rows=0;
    while(a.next()) {
        require(b.next(),"shortArchive");
        for(int i=0;i<5;++i) require(a.text(i)==b.text(i),"changedArchive");
        ++rows;
    }
    require(!b.next(),"extraArchive");
    return rows;
}
} // namespace

void requirePrepared(const Layout& layout,int version) {
    Connection old(layout.legacy,SQLITE_OPEN_READONLY);
    check(old,disabled);
    Connection audit(layout.backup(),SQLITE_OPEN_READONLY);
    check(audit,1);
    Connection current(layout.db(),SQLITE_OPEN_READONLY);
    require(scalar(current,"PRAGMA application_id")=="1397836849" &&
            scalar(current,"PRAGMA user_version")==std::to_string(version),"wrongNativeStore");
    compare(old,audit,false);
    compare(old,current,true);
}

Json changeNative(const Layout& layout,Provider& provider,bool back) {
    Exclusive lock(layout.runtime);
    const int from=back?2:1,to=back?1:2;
    requirePrepared(layout,from);
    quiescent(provider);
    Connection db(layout.db(),SQLITE_OPEN_READWRITE);
    nativeDrained(db,from);
    const auto backup=layout.runtime/((back?"before-0.7-return-":"before-0.8-upgrade-")+launch::randomId()+".sqlite3");
    copyBoard(backup,db,from);
    sql::Transaction tx(db);
    nativeDrained(db,from);
    // Only the exclusion policy changes. Check every row against the backup.
    Connection saved(backup,SQLITE_OPEN_READONLY);
    nativeDrained(saved,from);
    std::vector<std::string> tables{"tickets","events","legacy","permits","sqlite_sequence"};
    const auto hasObservations="SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='vortex_observations'";
    const auto observed=scalar(db,hasObservations);
    require(observed==scalar(saved,hasObservations),"nativeBackupMismatch");
    if(observed=="1") tables.emplace_back("vortex_observations");
    for(const auto& table:tables) {
        const auto query=std::string("SELECT * FROM ")+table+" ORDER BY rowid";
        Statement a(db,query.c_str()),b(saved,query.c_str());
        const int columns=sqlite3_column_count(a.stmt);
        require(columns==sqlite3_column_count(b.stmt),"nativeBackupMismatch");
        while(a.next()) {
            require(b.next(),"nativeBackupMismatch");
            for(int i=0;i<columns;++i)
                require(sqlite3_column_type(a.stmt,i)==sqlite3_column_type(b.stmt,i) &&
                        (sqlite3_column_type(a.stmt,i)==SQLITE_NULL || a.text(i)==b.text(i)),
                        "nativeBackupMismatch");
        }
        require(!b.next(),"nativeBackupMismatch");
    }
    if(back) {
        db.exec("DROP TABLE reservations; CREATE UNIQUE INDEX grant_one ON tickets((1)) "
                "WHERE state IN ('acquired','returning','recovery'); PRAGMA user_version=1;");
    } else {
        db.exec("DROP INDEX grant_one");
        db.exec(createReservations);
    }
    nativeDrained(db,to);
    quiescent(provider);
    tx.commit();
    requirePrepared(layout,to);
    return {{"ok",true},{"active",back?"0.7.0":"0.8.0"},{"backup",launch::utf8(backup.filename().native())}};
}

Json transition(const Layout& layout,Provider& provider,bool rollback) {
    Exclusive only(layout.runtime);
    quiescent(provider);
    fs::create_directories(layout.legacy.parent_path());
    auto path=layout.legacy;
    path+=L".session";
    // Match the OS sidecar used by the outgoing runner.
    Connection session(path);
    session.exec("BEGIN EXCLUSIVE");
    const bool newBoard=!fs::exists(layout.legacy);
    require(!rollback || !newBoard,"missingOriginal");
    Connection old(layout.legacy);
    if(newBoard) {
        sql::Transaction tx(old);
        old.exec("CREATE TABLE notices(sequence INTEGER PRIMARY KEY,id TEXT NOT NULL UNIQUE,"
                 "requester TEXT NOT NULL, build TEXT NOT NULL, edition TEXT NOT NULL CHECK(edition IN ('se','vr')),"
                 "closed INTEGER NOT NULL DEFAULT 0 CHECK(closed IN (0,1))); PRAGMA user_version=1");
        auto pragma=std::string("PRAGMA application_id=")+std::to_string(boardId);
        old.exec(pragma.c_str());
        tx.commit();
    }
    check(old,rollback?disabled:1);
    if (!rollback) copyBoard(layout.backup(),old);
    Connection backup(layout.backup(),SQLITE_OPEN_READONLY);
    check(backup,1);
    // Any intervening legacy request prevents migration, including one which
    // was opened and closed after the backup. No old ticket is erased.
    old.exec("BEGIN EXCLUSIVE");
    check(old,rollback?disabled:1);
    const auto count=compare(old,backup,false);
    if(!fs::exists(layout.db())) {
        require(!rollback,"missingNativeStore");
        Scheduler initialize(layout.db(),provider);
    }
    Connection current(layout.db(),SQLITE_OPEN_READWRITE);
    nativeDrained(current);
    sql::Transaction tx(current);
    if (!rollback && scalar(current,"SELECT COUNT(*) FROM legacy")=="0") {
        Statement from(old,original);
        while(from.next()) {
            Statement insert(current,"INSERT INTO legacy(seq,id,requester,build,edition) VALUES(?,?,?,?,?)",
                             {from.text(0),from.text(1),from.text(2),from.text(3),from.text(4)});
            insert.next();
        }
    }
    compare(old,current,true);
    quiescent(provider);
    tx.commit();
    // Mark the prior board incompatible last. 0.6 refuses this schema even
    // after a broker crash. Rollback requires a drained, stopped 0.7 broker.
    old.exec(rollback?"PRAGMA user_version=1":"PRAGMA user_version=7");
    old.exec("COMMIT");
    if (!rollback) requirePrepared(layout);
    else check(old,1);
    return {{"ok",true},{"imported",count},{"active",rollback?"0.6.0":"0.8.0"}};
}
} // namespace queue
