#pragma once
#include <chrono>
#include <cstdint>
#include <span>
#include <string>
#include <string_view>
#include <nlohmann/json.hpp>

namespace autotest {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
using Deadline = Clock::time_point;

enum class Action {
    scene, pose, node, menu, count, add, snapshot, mainMenu, selectNew, confirmNew,
    selectQuit, confirmQuit, listSaves, openLoad, showAll, selectLoad, loadSave, selectContinue, resumeLatest, toMenu,
    intro, skipIntro, resetIntro, character, editorControls, race, slider, finishEditor, showName, nameEditor,
    dialog, answer, surface, framework, frameworkToggle,
    list, choose, leaveDialogue, journal, mcm, notifications, dismissTutorial
};
enum class ArgumentType { text, flag, quantity, index, row, numeric, stem, path };

struct Argument {
    std::string_view name;
    ArgumentType type;
    bool required = true;
};
struct Description {
    Action id;
    std::string_view name;
    std::string_view summary;
    std::span<const Argument> arguments;
    bool modifies = false;
};
std::span<const Description> actions();
const Description& describe(std::string_view name);
const Description& describe(Action id);
void validate(const Description&, const Json& args);
Json resultSchema(Action, std::string_view distanceUnit);
bool resultMatches(Action, const Json& args, const Json& value);

// No engine pointers or borrowed storage can cross a task or load boundary.
struct Epoch {
    std::string session;
    std::uint64_t generation;
    bool operator==(const Epoch&) const = default;
};

struct Sample {
    Json value;
    Json raw;
    std::string error;
    // May be true only for a mutation which might already have taken effect.
    bool uncertain = false;
    static Sample failed(std::string reason, bool unknown = false) {
        return {nullptr, nullptr, std::move(reason), unknown};
    }
};

class Game {
public:
    virtual ~Game() = default;
    virtual Epoch epoch() const = 0;
    virtual Json identity() const = 0;
    // Empty means supported. Report implementation/version gaps per feature.
    virtual std::string unavailable(Action) const = 0;
    // No game access or side effects here. Check identifiers and option syntax.
    virtual void check(Action, const Json& arguments) const = 0;
    // Marshal to the game's thread. Recheck epoch and deadline there, including
    // immediately before any write. Return plain, owning values only.
    virtual Sample perform(Action, Json arguments, Epoch expected, Deadline end) = 0;
};

class Authority {
public:
    virtual ~Authority() = default;
    // A successful check binds the current command to one external owner.
    virtual std::string deny(const Epoch&, const Json& command, std::size_t index,
                             bool modifies, Deadline end) = 0;
};
}  // namespace autotest
