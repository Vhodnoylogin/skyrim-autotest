// No game headers or installed files. Compile with /std:c++20 and native/wait on the include path.
#include "WaitScope.h"
#include <cstddef>
#include <cstdlib>
#include <cstdio>
#include <source_location>
using namespace autotest::wait;

namespace {
void require(bool condition, const std::source_location& caller = std::source_location::current())
{
    if (!condition) {
        std::fprintf(stderr, "Invalid native wait transition at %u\n", caller.line());
        std::exit(1);
    }
}

struct Fixture {
    Scope scope;
    Page page{1, 101, 1234567, 55, arm, 1000};
    bool frozen{};

    void tick(State expected, bool owned, bool sleeping = false, bool eligible = true, Word ms = 10,
              const std::source_location& caller = std::source_location::current())
    {
        scope.step(page, 55, frozen, eligible, sleeping, ms);
        require(scope.state == expected && page.state == expected && frozen == owned, caller);
    }
};
}

int main()
{
    static_assert(offsetof(Page, request) == 20 && offsetof(Page, budgetMs) == 24 &&
                  offsetof(Page, sequence) == 28 && offsetof(Page, state) == 32 &&
                  offsetof(Page, startThread) == 36 && offsetof(Page, stopThread) == 40);
    Fixture regular;
    for (auto i = 1u; i <= 25; ++i) {
        regular.page.request = arm;
        regular.tick(armed, true);
        require(regular.page.sequence == i && !regular.page.startThread && !regular.page.stopThread);
        regular.scope.events.begin(55);
        if (i % 2) regular.tick(started, true, true);
        regular.scope.events.end(55, false);
        regular.tick(finished, false);
        require(regular.page.startThread == 55 && regular.page.stopThread == 55);
        regular.tick(finished, false);  // not a new request
        regular.page.request = clear;
        regular.tick(idle, false);
    }

    Fixture preexisting;
    preexisting.frozen = true;
    preexisting.tick(rejected, true);
    preexisting.page.request = clear;
    preexisting.tick(idle, true);
    Fixture busy;
    busy.tick(rejected, false, true);
    Fixture unready;
    unready.tick(rejected, false, false, false);
    Fixture wrongThread;
    ++wrongThread.page.owner;
    wrongThread.tick(rejected, false);
    Fixture noTime;
    noTime.page.budgetMs = 0;
    noTime.tick(rejected, false);
    Fixture expired;
    expired.tick(armed, true);
    expired.tick(fault, false, false, true, 1010);
    Fixture lost;
    lost.tick(armed, true);
    lost.frozen = false;
    lost.tick(fault, false);
    Fixture refused;
    refused.tick(armed, true);
    refused.page.request = cancel;
    refused.tick(cancelled, false);
    refused.page.request = clear;
    refused.tick(idle, false);
    Fixture stopped;
    stopped.tick(armed, true);
    stopped.scope.events.begin(55);
    stopped.scope.events.end(55, true);
    stopped.tick(interrupted, false);

    for (int mode = 0; mode < 10; ++mode) {
        Fixture f;
        f.tick(armed, true);
        if (mode != 0) f.scope.events.begin(mode == 1 ? 56 : 55);
        if (mode == 2) f.scope.events.begin(55);
        if (mode == 3) f.page.request = cancel;
        if (mode == 4) f.page.request = clear;
        if (mode == 5) f.page.owner = 56;
        f.tick(mode == 0 ? armed : started, true, true, mode != 6, mode == 7 ? 2000 : 20);
        f.scope.events.end(mode == 8 ? 56 : 55, false);
        if (mode == 9) f.scope.events.end(55, false);
        f.tick(fault, false, false, true, mode == 7 ? 2010 : 110);
    }
}
