#pragma once
#include "Admission.h"
#include <winsqlite/winsqlite3.h>
#include <vector>

namespace queue {
namespace sql {
inline void ok(int code) {
    if (code!=SQLITE_OK) throw Refusal("queueStorage");
}
struct Connection {
    sqlite3* db=nullptr;
    explicit Connection(const std::filesystem::path& path,int flags=SQLITE_OPEN_READWRITE|SQLITE_OPEN_CREATE) {
        const auto status=sqlite3_open_v2(launch::utf8(path.native()).c_str(),&db,flags,nullptr);
        if (status!=SQLITE_OK) {
            if(db) sqlite3_close(db);
            throw Refusal("queueUnavailable");
        }
        sqlite3_busy_timeout(db,1500);
    }
    Connection(const Connection&)=delete;
    ~Connection(){ sqlite3_close(db); }
    void exec(const char* sql) {ok(sqlite3_exec(db,sql,nullptr,nullptr,nullptr));}
};
struct Statement {
    sqlite3_stmt* stmt=nullptr;
    Statement(Connection& db,const char* sql,std::initializer_list<std::string> values={}) {
        ok(sqlite3_prepare_v2(db.db,sql,-1,&stmt,nullptr));
        int pos=1;
        for (const auto& s:values) {
            const auto rc=sqlite3_bind_text(stmt,pos++,s.c_str(),static_cast<int>(s.size()),SQLITE_TRANSIENT);
            if (rc!=SQLITE_OK) {sqlite3_finalize(stmt); throw Refusal("bindFailed");}
        }
    }
    Statement(const Statement&)=delete;
    ~Statement(){sqlite3_finalize(stmt);}
    bool next() {
        const auto rc=sqlite3_step(stmt);
        if (rc==SQLITE_ROW) return true;
        if (rc!=SQLITE_DONE) throw Refusal("queueTransaction");
        return false;
    }
    std::string text(int column) const {
        const auto s=sqlite3_column_text(stmt,column);
        require(s!=nullptr,"missingValue");
        return {reinterpret_cast<const char*>(s),static_cast<std::size_t>(sqlite3_column_bytes(stmt,column))};
    }
};
struct Transaction {
    Connection& connection;
    bool committed=false;
    explicit Transaction(Connection& db):connection(db) {connection.exec("BEGIN IMMEDIATE");}
    ~Transaction(){if(!committed) sqlite3_exec(connection.db,"ROLLBACK",nullptr,nullptr,nullptr);}
    void commit(){connection.exec("COMMIT");committed=true;}
};
} // namespace sql

// Retain a database-enforced exclusion per edition even across target aliases.
inline constexpr const char* createReservations=
    "CREATE TABLE reservations(edition TEXT PRIMARY KEY CHECK(edition IN ('se','vr')),"
    "ticket TEXT UNIQUE NOT NULL); PRAGMA user_version=2;";

// Only the serial broker opens this database. Authentication material never
// appears in a ticket, status row or event. It is supplied on stdin by the owner.
struct Scheduler::Store {
    sql::Connection db;
    explicit Store(const std::filesystem::path& path):db(path) {
        sql::Statement tag(db,"PRAGMA application_id"),ver(db,"PRAGMA user_version");
        require(tag.next() && ver.next(),"databaseIdentity");
        const bool fresh=tag.text(0)=="0" && ver.text(0)=="0";
        if(fresh) {
            sql::Statement tables(db,"SELECT COUNT(*) FROM sqlite_master");
            require(tables.next() && tables.text(0)=="0","foreignDatabase");
        } else require(tag.text(0)=="1397836849" && ver.text(0)=="2","foreignDatabase");
        tag.next();ver.next();
        db.exec("PRAGMA synchronous=FULL");
        sql::Transaction tx(db);
        if (fresh) db.exec(
            "CREATE TABLE tickets(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,"
            "owner TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('queued','acquired','returning','recovery','closed')),"
            "body TEXT NOT NULL);"
            "CREATE TABLE events(seq INTEGER PRIMARY KEY,id TEXT NOT NULL,ticks TEXT NOT NULL,event TEXT NOT NULL);"
            "CREATE TABLE permits(ticket TEXT,launch TEXT,command TEXT,digest TEXT,issued TEXT,lastStep INTEGER,"
            "PRIMARY KEY(ticket,launch,command));"
            "CREATE TABLE legacy(seq INTEGER PRIMARY KEY,id TEXT NOT NULL UNIQUE,requester TEXT,build TEXT,edition TEXT);"
            "PRAGMA application_id=1397836849;");
        if(fresh) db.exec(createReservations);
        // Optional diagnostic history. It is independent of ticket ownership and
        // remains readable after a drained downgrade and subsequent upgrade.
        db.exec("CREATE TABLE IF NOT EXISTS vortex_observations("
                "seq INTEGER PRIMARY KEY, identity TEXT NOT NULL UNIQUE, detail TEXT NOT NULL,"
                "first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,missing_since TEXT);"
                "CREATE INDEX IF NOT EXISTS vortex_open ON vortex_observations(missing_since);");
        {
            sql::Statement slots(db,"SELECT r.edition,t.body FROM reservations r LEFT JOIN tickets t ON "
                                    "t.id=r.ticket AND t.state IN ('acquired','returning','recovery')");
            while(slots.next()) require(parse(slots.text(1)).at("spec").at("edition")==slots.text(0),"invalidReservation");
            sql::Statement missing(db,"SELECT 1 FROM tickets WHERE state IN ('acquired','returning','recovery') "
                                      "AND id NOT IN (SELECT ticket FROM reservations) LIMIT 1");
            require(!missing.next(),"missingReservation");
        }
        // A broker restart does not prove that the client or the game exited.
        for(auto& ticket:owners()) {
            require(ticket.contains("registration"),"drainPreviousPrototype");
            if(ticket.at("state")=="recovery") continue;
            interrupt(ticket,"brokerRestarted");
            save(ticket,now(),"brokerRestarted");
        }
        for(const auto& item:pending()) require(item.contains("registration"),"drainPreviousPrototype");
        tx.commit();
    }

    static Json row(const sql::Statement& st) {
        Json result=parse(st.text(3));
        result.update({{"id",st.text(1)},{"sequence",std::stoull(st.text(0))},{"state",st.text(2)}});
        return result;
    }
    Json lookup(const std::string& id,const std::string& owner) {
        sql::Statement st(db,"SELECT seq,id,state,body FROM tickets WHERE id=? AND owner=?",
                          {id,launch::sha256(owner)});
        return st.next() ? row(st) : Json(nullptr);
    }
    // Only the transport-authenticated Bridge path may use a public ticket ID.
    Json delegated(const std::string& id) {
        sql::Statement st(db,"SELECT seq,id,state,body FROM tickets WHERE id=?",{id});
        require(st.next(),"admissionUnavailable");
        return row(st);
    }
    std::vector<Json> owners() {
        sql::Statement st(db,"SELECT seq,id,state,body FROM reservations JOIN tickets ON id=ticket ORDER BY seq");
        std::vector<Json> list;
        while(st.next()) list.push_back(row(st));
        return list;
    }
    std::vector<Json> pending(std::size_t limit=128) {
        sql::Statement st(db,"SELECT seq,id,state,body FROM tickets WHERE state!='closed' ORDER BY seq LIMIT ?",
                          {std::to_string(limit)});
        std::vector<Json> list;
        while(st.next()) list.push_back(row(st));
        return list;
    }
    void insert(const std::string& id,const std::string& owner,const Json& details) {
        sql::Statement st(db,"INSERT INTO tickets(id,owner,state,body) VALUES(?,?,'queued',?)",
                          {id,launch::sha256(owner),details.dump()});
        st.next();
    }
    void save(Json row,Tick tick,const std::string& event) {
        const auto id=field(row,"id"), state=field(row,"state");
        if (state=="closed") {
            sql::Statement release(db,"DELETE FROM reservations WHERE ticket=?",{id});
            release.next();
        } else if (event=="acquired") {
            sql::Statement reserve(db,"INSERT INTO reservations VALUES(?,?)",{field(row.at("spec"),"edition"),id});
            reserve.next();
        }
        row.erase("id");row.erase("sequence");row.erase("state");
        sql::Statement st(db,"UPDATE tickets SET state=?,body=? WHERE id=?",{state,row.dump(),id});
        st.next();
        require(sqlite3_changes(db.db)==1,"missingTicket");
        if (!event.empty()) log(id,tick,event);
    }
    void log(const std::string& id,Tick tick,const std::string& event) {
        sql::Statement st(db,"INSERT INTO events(id,ticks,event) VALUES(?,?,?)",{id,std::to_string(tick),event});
        st.next();
    }
    void issue(const Json& ticket,const std::string& command,const std::string& digest,Tick tick) {
        const auto id=field(ticket,"id"), launch=field(ticket.at("bound"),"launchKey");
        sql::Statement old(db,"SELECT digest FROM permits WHERE ticket=? AND launch=? AND command=?",{id,launch,command});
        if(old.next()) { require(old.text(0)==digest,"commandConflict"); return; }
        sql::Statement st(db,"INSERT INTO permits VALUES(?,?,?,?,?,-1)",{id,launch,command,digest,std::to_string(tick)});
        st.next();
        log(id,tick,"permit");
    }
    void consume(const Json& ticket,const Json& message,Tick tick) {
        const auto id=field(ticket,"id"), launch=field(ticket.at("bound"),"launchKey");
        const auto command=field(message,"commandId"), digest=key(message,"digest",64);
        const auto index=message.at("index").get<unsigned>();
        sql::Statement st(db,"SELECT issued,lastStep FROM permits WHERE ticket=? AND launch=? AND command=? AND digest=?",
                          {id,launch,command,digest});
        require(st.next(),"writeNotPermitted");
        const Tick issued=std::stoull(st.text(0));
        require(tick>=issued && tick-issued<=60*second,"permissionExpired");
        require(std::stoi(st.text(1))<static_cast<int>(index),"permissionConsumed");
        sql::Statement update(db,"UPDATE permits SET lastStep=? WHERE ticket=? AND launch=? AND command=?",
                              {std::to_string(index),id,launch,command});
        update.next();
        log(id,tick,"writeStep");
    }
};
} // namespace queue
