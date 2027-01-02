#pragma once
#include "Queue.h"
#include <array>
#include <vector>
namespace queue {
struct Display {
    std::wstring title;
    std::vector<std::array<std::wstring,5>> lines;
};
Display format(const Json& status);
} // namespace queue
