#pragma once
#include "Queue.h"

namespace queue {
using Path=std::filesystem::path;

// All three entry points require exclusive ownership of the broker directory.
// No legacy code runs. Only closed history can be imported.
struct Layout {
    Path legacy;
    Path runtime;
    Path db() const { return runtime/"queue.sqlite3"; }
    Path backup() const { return runtime/"board-before-0.7.sqlite3"; }
};
class Exclusive {
public:
    explicit Exclusive(const Path& runtime);
    Exclusive(const Exclusive&)=delete;
    ~Exclusive();
private:
    void* lock_;
};
Json transition(const Layout&,Provider&,bool rollback);
Json changeNative(const Layout&,Provider&,bool back);
void requirePrepared(const Layout&,int version=2);
} // namespace queue
