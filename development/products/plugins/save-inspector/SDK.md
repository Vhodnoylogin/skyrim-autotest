# Reusing the reader

The SDK contains the same read-only C++ library used by the console program.
Use its source to link with your own Windows x64 build, including an SKSE plugin.
The Autotest game DLL does not load the console executable. There is no runtime
dependency on the game, nlohmann/json, Python or another add-on.

Build the SDK folder on its own with CMake 3.24+ and MSVC, or add it to a CMake
project as a subdirectory and link the static library.

```cmake
add_subdirectory(sdk)
target_link_libraries(my_tool PRIVATE autotest_cosave)
```

The C++20 interface returns numeric IDs and byte counters. Run it on a worker
thread after a save has finished. Read verified copies in your results folder.

```cpp
#include <autotest/Inventory.h>

auto compare_copies(const std::filesystem::path& first,
                    const std::filesystem::path& second) {
    using namespace autotest::cosave;
    const auto a = inspect(first);
    const auto b = inspect(second);
    return compare(a, b);
}
```

Catch autotest::cosave::Error for an invalid or inaccessible input. Its what()
and offset match the JSON diagnostics. Use Inventory::sha256 for byte equality.
Each returned Change contains the complete before and after counters of a changed
plugin and its changed groups. Missing entries use zero counters. The CLI converts
these counters to signed deltas. There is no mod-specific decoder or mutating API.
The Windows CNG library supplies SHA-256.
