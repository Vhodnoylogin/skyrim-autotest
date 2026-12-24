#include "InventoryMenuReadback.h"

#include "InventoryFocusEvidence.h"
#include "InventoryListEvidence.h"
#include "MainThread.h"
#include "ToolRegistry.h"

#include <RE/A/AlchemyItem.h>
#include <RE/B/BSResourceNiBinaryStream.h>
#include <RE/C/ControlMap.h>
#include <RE/G/GFxMovieDef.h>
#include <RE/G/GFxMovieView.h>
#include <RE/I/InventoryEntryData.h>
#include <RE/I/InventoryMenu.h>
#include <RE/I/ItemList.h>
#include <RE/P/PlayerCharacter.h>
#include <RE/T/TESBoundObject.h>
#include <RE/T/TESObjectCELL.h>
#include <RE/U/UI.h>
#include <RE/U/UserEvents.h>

#include <Windows.h>
#include <bcrypt.h>

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cmath>
#include <format>
#include <limits>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#pragma comment(lib, "bcrypt.lib")

namespace dvb::InventoryMenuReadback {
namespace {
constexpr std::int64_t kMaxCategories = 32;
constexpr std::int64_t kMaxRows = 64;
constexpr std::int64_t kEnterScanCode = 0x1C;
constexpr std::string_view kSkyUiVersion = "6.11 SE";
constexpr char kInventoryAsset[] = "Interface\\InventoryMenu.swf";
constexpr std::string_view kSkyUiMovieSha = "9225ed93e1589e69f6d5305299e8e6847aaaea1323a3c39ba88360803c3d49a6";
constexpr std::uint32_t kMaxMovieBytes = 8u << 20;
constexpr std::size_t kMaxMovieUrl = 256;

std::optional<std::string> MovieUrl(const RE::InventoryMenu& menu) {
    const auto* definition = menu.uiMovie ? menu.uiMovie->GetMovieDef() : nullptr;
    const auto* url = definition ? definition->GetFileURL() : nullptr;
    if (!url) {
        return std::nullopt;
    }
    for (std::size_t length = 0; length <= kMaxMovieUrl; ++length) {
        const auto ch = static_cast<unsigned char>(url[length]);
        if (ch == 0 && length != 0) {
            return std::string(url, length);
        }
        if (ch < 32 || ch >= 127) {
            break;
        }
    }
    return std::nullopt;
}

std::optional<std::string> Sha256(std::vector<unsigned char>& bytes) {
    BCRYPT_ALG_HANDLE algorithm{};
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) {
        return std::nullopt;
    }
    std::array<unsigned char, 32> digest{};
    const auto status = BCryptHash(algorithm, nullptr, 0, bytes.data(), static_cast<ULONG>(bytes.size()),
                                   digest.data(), static_cast<ULONG>(digest.size()));
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) {
        return std::nullopt;
    }
    constexpr std::string_view hexadecimal = "0123456789abcdef";
    std::string text;
    text.reserve(digest.size() * 2);
    for (const auto byte : digest) {
        text.push_back(hexadecimal[byte >> 4]);
        text.push_back(hexadecimal[byte & 0x0f]);
    }
    return text;
}

void ObserveResolvedAsset(const char* path, json& observation) {
    // The resolved resource may differ from bytes retained in a cached Scaleform movie.
    RE::BSResourceNiBinaryStream resource(path);
    if (!resource.good()) {
        observation["reason"] = "resource_unavailable";
        return;
    }
    const auto requiredBytes = resource.stream->totalSize;
    if (requiredBytes == 0 || requiredBytes > kMaxMovieBytes) {
        observation["reason"] = "resource_size_unavailable";
        return;
    }
    std::vector<unsigned char> bytes(requiredBytes);
    if (!resource.read(bytes.data(), requiredBytes)) {
        observation["reason"] = "resource_read_incomplete";
        return;
    }
    const auto digest = Sha256(bytes);
    if (!digest) {
        observation["reason"] = "hash_unavailable";
        return;
    }
    observation["status"] = "available";
    observation["sha256"] = *digest;
    observation["bytes"] = requiredBytes;
}

json ObserveInventoryAsset(const RE::InventoryMenu* openMenu) {
    json observation{{"status", "unavailable"}, {"resourcePath", "Interface/InventoryMenu.swf"},
                     {"source", "bethesda-resource-stream"}, {"movieUrl", nullptr}};
    if (openMenu) {
        const auto url = MovieUrl(*openMenu);
        if (!url) {
            observation["reason"] = "movie_url_unavailable";
            return observation;
        }
        observation["movieUrl"] = *url;
    }
    ObserveResolvedAsset(kInventoryAsset, observation);
    return observation;
}

bool PinKeyboardRouteAssets(const json& inventory, json& imports) {
    if (!inventory.is_object() || inventory.value("status", std::string{}) != "available" ||
        inventory.value("sha256", std::string{}) != kSkyUiMovieSha ||
        !inventory.contains("movieUrl") || !inventory["movieUrl"].is_string()) {
        return false;
    }
    auto url = inventory["movieUrl"].get<std::string>();
    for (auto& ch : url) {
        if (ch == '\\') {
            ch = '/';
        } else if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch + ('a' - 'A'));
        }
    }
    if (url != "interface/inventorymenu.swf" && url != "data/interface/inventorymenu.swf") {
        return false;
    }
    struct ImportedMovie {
        const char* path;
        const char* logicalPath;
        std::string_view sha256;
    };
    constexpr ImportedMovie expected[] = {
        {"Interface\\skyui\\InventoryLists.swf", "Interface/skyui/InventoryLists.swf",
         "6a762b62dbc58d8ea871620e181b1e950abd32b0cfd726ed44d1aba350469061"},
        {"Interface\\skyui\\ItemCard.swf", "Interface/skyui/ItemCard.swf",
         "fbec6dd67ff3811579503ddcc37f7a10d198b6897e911430de70ca26481bb77f"},
        {"Interface\\skyui\\BottomBar.swf", "Interface/skyui/BottomBar.swf",
         "78efbcd3f610f812afc7a657e2c7cea8a37e01ebb93e7669348c43c1dbd0543f"},
    };
    bool all = true;
    for (const auto& expectedMovie : expected) {
        json observation = json::object();
        ObserveResolvedAsset(expectedMovie.path, observation);
        if (const auto hash = observation.find("sha256"); hash != observation.end()) {
            imports[expectedMovie.logicalPath] = *hash;
            all = all && hash->get_ref<const std::string&>() == expectedMovie.sha256;
        } else {
            imports[expectedMovie.logicalPath] = observation.value("reason", std::string("unavailable"));
            all = false;
        }
    }
    return all;
}

std::string FormIdText(RE::FormID id) {
    return std::format("0x{:08X}", id);
}

RE::FormID ItemFormId(const RE::ItemList::Item* item) {
    const auto* entry = item ? item->data.objDesc : nullptr;
    const auto* object = entry ? entry->object : nullptr;
    return object ? object->GetFormID() : 0;
}

std::optional<std::int64_t> ReadInteger(const RE::GFxValue& scope, const char* name,
                                        std::int64_t low, std::int64_t high) {
    RE::GFxValue value;
    if (!scope.GetMember(name, &value) || !value.IsNumber()) {
        return std::nullopt;
    }
    const auto number = value.GetNumber();
    if (!std::isfinite(number) || std::trunc(number) != number ||
        number < static_cast<double>(low) || number > static_cast<double>(high)) {
        return std::nullopt;
    }
    return static_cast<std::int64_t>(number);
}

std::optional<std::uint32_t> ReadUnsignedBits(const RE::GFxValue& scope, const char* name) {
    // AS2 bit operations can expose a 32-bit mask as either a signed or unsigned Number.
    const auto value = ReadInteger(scope, name, std::numeric_limits<std::int32_t>::min(),
                                   std::numeric_limits<std::uint32_t>::max());
    return value ? std::optional{static_cast<std::uint32_t>(*value)} : std::nullopt;
}

std::optional<bool> ReadBool(const RE::GFxValue& scope, const char* name) {
    RE::GFxValue value;
    if (!scope.GetMember(name, &value) || !value.IsBool()) {
        return std::nullopt;
    }
    return value.GetBool();
}

bool ReadObject(const RE::GFxValue& scope, const char* name, RE::GFxValue& out) {
    return scope.GetMember(name, &out) && out.IsObject();
}

json Unavailable(const char* reason) {
    return {{"status", "unavailable"}, {"reason", reason}};
}

inventory_list::Timer ReadTimer(const RE::GFxValue& list, const char* key) {
    using inventory_list::Timer;
    RE::GFxValue value;
    if (!list.GetMember(key, &value)) {
        return list.HasMember(key) ? Timer::unknown : Timer::absent;
    }
    if (value.IsUndefined()) {
        return Timer::absent;
    }
    if (value.IsNumber()) {
        const auto number = value.GetNumber();
        if (std::isfinite(number) && std::trunc(number) == number &&
            number >= std::numeric_limits<std::int32_t>::min() && number <= std::numeric_limits<std::int32_t>::max()) {
            return Timer::present;
        }
    }
    return Timer::unknown;
}

inventory_list::Readings ReadListEvidence(const RE::GFxValue& list) {
    return {ReadBool(list, "_bRequestInvalidate"), ReadBool(list, "_bRequestUpdate"),
            ReadBool(list, "suspended"), ReadTimer(list, "_invalidateRequestID"), ReadTimer(list, "_updateRequestID")};
}

json ListEvidenceJson(const inventory_list::Readings& list) {
    using inventory_list::Timer;
    const auto flag = [](std::optional<bool> value) { return value ? json(*value) : json(nullptr); };
    const auto timer = [](Timer value) {
        return value == Timer::absent ? "absent" : value == Timer::present ? "present" : "unknown";
    };
    return {{"invalidate", flag(list.invalidate)}, {"update", flag(list.update)}, {"suspended", flag(list.suspended)},
            {"invalidateTimer", timer(list.invalidateTimer)}, {"updateTimer", timer(list.updateTimer)}};
}

bool ListControlsReady(const RE::GFxValue& list) {
    return ReadBool(list, "disableInput") == false &&
           ReadBool(list, "disableSelection") == false && ReadBool(list, "isListAnimating") == false;
}

using inventory_focus::Probe;
using inventory_focus::Admission;

const char* FocusProbeName(Probe probe) {
    switch (probe) {
    case Probe::missingPath: return "missing_path";
    case Probe::invalidPath: return "invalid_path";
    case Probe::notArray: return "not_array";
    case Probe::missingGroup: return "missing_group";
    case Probe::unreadableGroup: return "unreadable_group";
    case Probe::unsupportedValue: return "unsupported_value";
    case Probe::differentObject: return "different_object";
    case Probe::itemList: return "item_list";
    }
    return "unknown";
}

Probe ProbeFocusArray(const RE::GFxValue& array, std::uint32_t group, const RE::GFxValue& itemList) {
    if (!array.IsArray()) {
        return Probe::notArray;
    }
    RE::GFxValue selected;
    if (group >= array.GetArraySize()) {
        return Probe::missingGroup;
    }
    if (!array.GetElement(group, &selected)) {
        return Probe::unreadableGroup;
    }
    if (!selected.IsObject()) {
        return Probe::unsupportedValue;
    }
    return selected == itemList ? Probe::itemList : Probe::differentObject;
}

Probe ProbeCompoundFocus(const RE::GFxMovieView& movie, const char* path, std::uint32_t group,
                         const RE::GFxValue& itemList) {
    RE::GFxValue array;
    return movie.GetVariable(&array, path) ? ProbeFocusArray(array, group, itemList) : Probe::missingPath;
}

Probe ProbeSegmentedFocus(const RE::GFxMovieView& movie, const char* lookup, std::uint32_t group,
                          const RE::GFxValue& itemList) {
    RE::GFxValue scope;
    if (!movie.GetVariable(&scope, "_global")) {
        return Probe::missingPath;
    }
    for (const auto* field : {"gfx", "managers", "FocusHandler", "_instance", lookup}) {
        if (!scope.IsObject()) {
            return Probe::invalidPath;
        }
        RE::GFxValue member;
        if (!scope.GetMember(field, &member)) {
            return Probe::missingPath;
        }
        scope = std::move(member);
    }
    return ProbeFocusArray(scope, group, itemList);
}

bool SameMember(const RE::GFxValue& scope, const char* key, const RE::GFxValue& target) {
    RE::GFxValue value;
    return ReadObject(scope, key, value) && value == target;
}

bool MemberIsUndefined(const RE::GFxValue& scope, const char* key) {
    RE::GFxValue value;
    return scope.GetMember(key, &value) ? value.IsUndefined() : !scope.HasMember(key);
}

bool MemberIsString(const RE::GFxValue& scope, const char* key, std::string_view expected) {
    RE::GFxValue value;
    return scope.GetMember(key, &value) && value.IsString() &&
           value.GetString() && std::string_view(value.GetString()) == expected;
}

bool SamePrototypeMember(const RE::GFxMovieView& movie, const char* path,
                         const RE::GFxValue& instance, const char* key) {
    RE::GFxValue prototype, expected;
    return movie.GetVariable(&prototype, path) && prototype.IsObject() &&
           ReadObject(prototype, key, expected) && SameMember(instance, key, expected);
}

bool RegisteredKeyboardHandler(const RE::GFxMovieView& movie) {
    RE::GFxValue handler, delegate, listeners, input, all, entry;
    if (!movie.GetVariable(&handler, "_global.gfx.managers.FocusHandler._instance") ||
        !handler.IsObject() || ReadBool(handler, "inited") != true ||
        !movie.GetVariable(&delegate, "_global.gfx.managers.InputDelegate._instance") ||
        !delegate.IsObject() || !SameMember(handler, "inputDelegate", delegate) ||
        ReadBool(delegate, "isGamepad") != false ||
        !ReadObject(delegate, "_listeners", listeners) ||
        !listeners.GetMember("input", &input) || !input.IsArray() || input.GetArraySize() != 1 ||
        !input.GetElement(0, &entry) || !entry.IsObject() ||
        !SameMember(entry, "listenerObject", handler) || !MemberIsString(entry, "listenerFunction", "handleInput")) {
        return false;
    }
    if (listeners.GetMember("all", &all) ? !all.IsUndefined() && (!all.IsArray() || all.GetArraySize() != 0)
                                        : listeners.HasMember("all")) {
        return false;
    }
    return SamePrototypeMember(movie, "_global.gfx.managers.FocusHandler.prototype", handler, "handleInput") &&
           SamePrototypeMember(movie, "_global.gfx.managers.FocusHandler.prototype", handler, "getPathToFocus") &&
           SamePrototypeMember(movie, "_global.gfx.managers.InputDelegate.prototype", delegate, "onKeyDown") &&
           SamePrototypeMember(movie, "_global.gfx.managers.InputDelegate.prototype", delegate, "onKeyUp") &&
           SamePrototypeMember(movie, "_global.gfx.managers.InputDelegate.prototype", delegate, "handleKeyPress") &&
           SamePrototypeMember(movie, "_global.gfx.events.EventDispatcher.prototype", delegate, "dispatchEvent") &&
           SamePrototypeMember(movie, "_global.gfx.events.EventDispatcher.prototype", delegate, "dispatchQueue");
}

bool KeyboardItemPath(const RE::GFxMovieView& movie, const RE::GFxValue& root, const RE::GFxValue& panel,
                      const RE::GFxValue& categories, const RE::GFxValue& items, RE::GFxValue& container) {
    RE::GFxValue timeline;
    return ReadObject(panel, "panelContainer", container) && container.IsDisplayObject() &&
           SameMember(container, "itemList", items) && SameMember(items, "_parent", container) &&
           SameMember(container, "categoryList", categories) && SameMember(categories, "_parent", container) &&
           SameMember(container, "_parent", panel) && SameMember(panel, "_parent", root) &&
           movie.GetVariable(&timeline, "_root") && timeline.IsDisplayObject() &&
           SameMember(timeline, "Menu_mc", root) && SameMember(root, "_parent", timeline) &&
           MemberIsUndefined(timeline, "handleInput") && MemberIsUndefined(container, "handleInput") &&
           SamePrototypeMember(movie, "_global.InventoryMenu.prototype", root, "handleInput") &&
           SamePrototypeMember(movie, "_global.InventoryLists.prototype", panel, "handleInput") &&
           SamePrototypeMember(movie, "_global.CategoryList.prototype", categories, "handleInput") &&
           SamePrototypeMember(movie, "_global.skyui.components.list.TabularList.prototype", items, "handleInput");
}

bool SearchInactive(const RE::GFxValue& panel, const RE::GFxValue& container) {
    RE::GFxValue search, text;
    return ReadObject(panel, "searchWidget", search) && SameMember(container, "searchWidget", search) &&
           SameMember(search, "_parent", container) &&
           (ReadBool(search, "_bActive") == false || MemberIsUndefined(search, "_bActive")) &&
           ReadObject(search, "textField", text) && MemberIsString(text, "type", "dynamic");
}

Admission ObserveFocus(const RE::GFxMovieView& movie, const RE::GFxValue& root, const RE::GFxValue& panel,
                       const RE::GFxValue& categories, const RE::GFxValue& itemList, const json& asset,
                       json& evidence) {
    // Native keyboard events use controller zero. SkyUI indexes its focus
    // arrays by the movie's group for that controller, which can differ.
    constexpr std::uint32_t keyboardController = 0;
    const auto group = movie.GetControllerFocusGroup(keyboardController);
    const auto currentCompound = ProbeCompoundFocus(movie,
        "_global.gfx.managers.FocusHandler._instance.currentFocusLookup", group, itemList);
    const auto currentSegmented = ProbeSegmentedFocus(movie, "currentFocusLookup", group, itemList);
    const auto actualCompound = ProbeCompoundFocus(movie,
        "_global.gfx.managers.FocusHandler._instance.actualFocusLookup", group, itemList);
    const auto actualSegmented = ProbeSegmentedFocus(movie, "actualFocusLookup", group, itemList);
    inventory_focus::RouteEvidence route;
    const bool needsKeyboardRoute = currentCompound == Probe::itemList && currentSegmented == Probe::itemList &&
                                    actualCompound == Probe::missingGroup && actualSegmented == Probe::missingGroup;
    json imports = json::object();
    if (needsKeyboardRoute) {
        route.pinnedMovie = PinKeyboardRouteAssets(asset, imports);
        if (route.pinnedMovie) {
            route.movieFocused = movie.IsMovieFocused();
            route.registeredHandler = RegisteredKeyboardHandler(movie);
            RE::GFxValue container;
            route.itemPath = KeyboardItemPath(movie, root, panel, categories, itemList, container);
            route.searchInactive = container.IsDisplayObject() && SearchInactive(panel, container);
        }
    }
    const auto groupAfter = movie.GetControllerFocusGroup(keyboardController);
    const auto admission = inventory_focus::Admit(group < 16 && group == groupAfter, currentCompound,
                                                   currentSegmented, actualCompound, actualSegmented, route);
    evidence = {{"schemaVersion", 1}, {"keyboardController", keyboardController},
                {"group", group}, {"groupAfter", groupAfter},
                {"logical", {{"compound", FocusProbeName(currentCompound)},
                             {"segmented", FocusProbeName(currentSegmented)}}},
                {"actual", {{"compound", FocusProbeName(actualCompound)},
                             {"segmented", FocusProbeName(actualSegmented)}}},
                {"admission", admission == Admission::actualCache ? "actual-cache" :
                              admission == Admission::logicalRoute ? "clik-keyboard" : "refused"}};
    if (needsKeyboardRoute) {
        evidence["routeAssets"] = std::move(imports);
        evidence["keyboardRoute"] = {{"pinnedMovie", route.pinnedMovie}, {"movieFocused", route.movieFocused},
                                     {"registeredHandler", route.registeredHandler}, {"itemPath", route.itemPath},
                                     {"searchInactive", route.searchInactive}};
    }
    return admission;
}

std::optional<json> ReadCategory(const RE::GFxValue& categories) {
    const auto offset = ReadInteger(categories, "_segmentOffset", 0, kMaxCategories - 1);
    const auto count = ReadInteger(categories, "_segmentLength", 1, kMaxCategories);
    const auto index = ReadInteger(categories, "selectedIndex", 0, kMaxCategories - 1);
    RE::GFxValue entries, selected;
    if (!offset || !count || !index || *index < *offset || *index >= *offset + *count ||
        !categories.GetMember("entryList", &entries) || !entries.IsArray() ||
        entries.GetArraySize() > kMaxCategories || *offset + *count > entries.GetArraySize() ||
        !ReadObject(categories, "selectedEntry", selected)) {
        return std::nullopt;
    }
    json observed = json::array();
    std::optional<std::uint32_t> selectedFlag;
    for (auto rawIndex = *offset; rawIndex < *offset + *count; ++rawIndex) {
        RE::GFxValue entry;
        if (!entries.GetElement(static_cast<std::uint32_t>(rawIndex), &entry) || !entry.IsObject()) {
            return std::nullopt;
        }
        const auto flag = ReadUnsignedBits(entry, "flag");
        const auto filterFlag = ReadInteger(entry, "filterFlag", 0, 1);
        const auto dontHide = ReadBool(entry, "bDontHide");
        if (!flag || !filterFlag || !dontHide) {
            return std::nullopt;
        }
        const bool selectable = *filterFlag == 1 || *dontHide;
        if (rawIndex == *index && selectable && entry == selected) {
            selectedFlag = *flag;
        }
        observed.push_back({{"index", rawIndex}, {"flag", *flag}, {"selectable", selectable}});
    }
    if (!selectedFlag) {
        return std::nullopt;
    }
    return json{{"index", *index}, {"flag", *selectedFlag}, {"count", *count}, {"entries", std::move(observed)}};
}

json ObserveRows(const RE::GFxValue& items, const RE::ItemList& nativeList, RE::FormID nativeSelection) {
    RE::GFxValue enumeration, filtered, selected;
    const auto count = ReadInteger(items, "itemCount", 0, kMaxRows);
    const auto rawSelected = ReadInteger(items, "selectedIndex", -1, kMaxRows - 1);
    if (!count || !rawSelected || nativeList.items.size() > kMaxRows ||
        !ReadObject(items, "listEnumeration", enumeration) ||
        !enumeration.GetMember("_filteredData", &filtered) || !filtered.IsArray() ||
        filtered.GetArraySize() != *count) {
        return Unavailable("rows_unavailable");
    }
    if ((*rawSelected == -1) != (nativeSelection == 0) ||
        (*rawSelected >= 0 && !ReadObject(items, "selectedEntry", selected))) {
        return Unavailable("selection_mismatch");
    }
    json firstVisibleOrdinal = nullptr;
    if (*count > 0) {
        const auto firstVisible = ReadInteger(items, "scrollPosition", 0, *count - 1);
        const auto visibleCount = ReadInteger(items, "_listIndex", 1, *count);
        if (!firstVisible || !visibleCount || *firstVisible + *visibleCount > *count) {
            return Unavailable("rows_unavailable");
        }
        firstVisibleOrdinal = *firstVisible;
    }
    std::array<bool, kMaxRows> seen{};
    json rows = json::array();
    json selectedOrdinal = nullptr;
    for (std::int64_t ordinal = 0; ordinal < *count; ++ordinal) {
        RE::GFxValue row;
        if (!filtered.GetElement(static_cast<std::uint32_t>(ordinal), &row) || !row.IsObject()) {
            return Unavailable("rows_unavailable");
        }
        const auto rawIndex = ReadInteger(row, "itemIndex", 0, kMaxRows - 1);
        const auto filteredIndex = ReadInteger(row, "filteredIndex", 0, kMaxRows - 1);
        const auto rowForm = ReadUnsignedBits(row, "formId");
        const auto enabled = ReadBool(row, "enabled");
        if (!rawIndex || !filteredIndex || *filteredIndex != ordinal || !rowForm || !*rowForm || !enabled) {
            return Unavailable("rows_unavailable");
        }
        const auto raw = static_cast<std::uint32_t>(*rawIndex);
        if (raw >= nativeList.items.size() || seen[raw] || ItemFormId(nativeList.items[raw]) != *rowForm) {
            return Unavailable("rows_unavailable");
        }
        seen[raw] = true;
        if (*rawIndex == *rawSelected && *rowForm == nativeSelection && row == selected) {
            selectedOrdinal = ordinal;
        }
        rows.push_back({{"formId", FormIdText(*rowForm)}, {"rawIndex", *rawIndex}, {"enabled", *enabled}});
    }
    if (*rawSelected >= 0 && selectedOrdinal.is_null()) {
        return Unavailable("selection_mismatch");
    }
    return {{"status", "ready"}, {"rows", std::move(rows)}, {"selectedOrdinal", selectedOrdinal},
            {"firstVisibleOrdinal", firstVisibleOrdinal}};
}

bool ReadArray(const RE::GFxValue& scope, const char* key, RE::GFxValue& value) {
    return scope.GetMember(key, &value) && value.IsArray();
}

bool ReadFilterChain(const RE::GFxMovieView& movie, const RE::GFxValue& panel, const RE::GFxValue& typeFilter,
                     const RE::GFxValue& nameFilter, const RE::GFxValue& enumeration) {
    RE::GFxValue chain, sortFilter, typeClass, matcher;
    if (!ReadArray(enumeration, "_filterChain", chain) || chain.GetArraySize() != 3 ||
        !ReadObject(panel, "_sortFilter", sortFilter) || !MemberIsUndefined(nameFilter, "_debounceID") ||
        !movie.GetVariable(&typeClass, "_global.skyui.filter.ItemTypeFilter") || !typeClass.IsObject() ||
        !ReadObject(typeClass, "entryMatchesFilter", matcher) || !SameMember(typeFilter, "_matcherFunc", matcher)) {
        return false;
    }
    const std::array<const RE::GFxValue*, 3> expected{&typeFilter, &nameFilter, &sortFilter};
    for (std::uint32_t i = 0; i < expected.size(); ++i) {
        RE::GFxValue active;
        if (!chain.GetElement(i, &active) || !active.IsObject() || active != *expected[i]) {
            return false;
        }
    }
    return true;
}

bool FilteredRowsMatch(const RE::GFxValue& raw, const RE::GFxValue& filtered, std::uint32_t flag,
                       const RE::ItemList& nativeList) {
    const auto count = raw.GetArraySize();
    if (count > kMaxRows || count != nativeList.items.size() || filtered.GetArraySize() > count) {
        return false;
    }
    // Compare membership separately from order. The pinned sort filter can
    // reorder rows after applying the category mask.
    std::array<bool, kMaxRows> expected{};
    for (std::uint32_t index = 0; index < count; ++index) {
        RE::GFxValue row;
        if (!raw.GetElement(index, &row) || !row.IsObject() ||
            ReadInteger(row, "itemIndex", 0, kMaxRows - 1) != index) {
            return false;
        }
        const auto form = ReadUnsignedBits(row, "formId");
        const auto mask = ReadUnsignedBits(row, "filterFlag");
        if (!form || !*form || ItemFormId(nativeList.items[index]) != *form ||
            (!mask && !MemberIsUndefined(row, "filterFlag"))) {
            return false;
        }
        expected[index] = !mask || (*mask & flag) != 0;
    }
    for (std::uint32_t ordinal = 0; ordinal < filtered.GetArraySize(); ++ordinal) {
        RE::GFxValue row, original;
        if (!filtered.GetElement(ordinal, &row) || !row.IsObject()) {
            return false;
        }
        const auto index = ReadInteger(row, "itemIndex", 0, kMaxRows - 1);
        if (!index || *index >= count || !expected[*index] ||
            !raw.GetElement(static_cast<std::uint32_t>(*index), &original) || original != row) {
            return false;
        }
        expected[*index] = false;
    }
    return std::ranges::none_of(expected, [](bool present) { return present; });
}

bool VisibleBindingsMatch(const RE::GFxValue& items, const RE::GFxValue& filtered) {
    const auto count = static_cast<std::int64_t>(filtered.GetArraySize());
    if (count > kMaxRows) {
        return false;
    }
    const auto scroll = ReadInteger(items, "scrollPosition", 0, std::max<std::int64_t>(0, count - 1));
    const auto maximum = ReadInteger(items, "_maxListIndex", 1, kMaxRows);
    const auto visible = ReadInteger(items, "_listIndex", 0, count);
    RE::GFxValue manager, pool;
    if (!scroll || !maximum || !visible || *visible != std::min(count - *scroll, *maximum) ||
        !ReadObject(items, "_entryClipManager", manager) || !SameMember(manager, "_list", items) ||
        ReadInteger(manager, "_clipCount", 1, kMaxRows) != *maximum ||
        !ReadArray(manager, "_clipPool", pool) || pool.GetArraySize() < *maximum || pool.GetArraySize() > kMaxRows) {
        return false;
    }
    for (std::uint32_t slot = 0; slot < pool.GetArraySize(); ++slot) {
        RE::GFxValue clip;
        if (!pool.GetElement(slot, &clip) || !clip.IsDisplayObject() || !SameMember(clip, "_parent", items) ||
            ReadBool(clip, "_visible") != (slot < *visible)) {
            return false;
        }
        if (slot >= *visible) {
            if (!MemberIsUndefined(clip, "itemIndex")) {
                return false;
            }
            continue;
        }
        RE::GFxValue row;
        if (!filtered.GetElement(static_cast<std::uint32_t>(*scroll + slot), &row) || !row.IsObject()) {
            return false;
        }
        const auto rawIndex = ReadInteger(row, "itemIndex", 0, kMaxRows - 1);
        if (!rawIndex || ReadInteger(clip, "itemIndex", 0, kMaxRows - 1) != *rawIndex ||
            ReadInteger(row, "clipIndex", 0, kMaxRows - 1) != slot) {
            return false;
        }
    }
    return true;
}

void ObserveCategoryFields(const RE::GFxValue& panel, const RE::GFxValue& items, RE::GFxValue& typeFilter,
                           json& evidence) {
    RE::GFxValue layout;
    const auto categoryIndex = ReadInteger(panel, "_currCategoryIndex", 0, kMaxCategories - 1);
    const auto filter = ReadObject(panel, "_typeFilter", typeFilter) ? ReadUnsignedBits(typeFilter, "_itemFilter")
                                                                   : std::nullopt;
    const auto layoutFlag = ReadObject(items, "layout", layout) ? ReadUnsignedBits(layout, "_lastFilterFlag")
                                                                : std::nullopt;
    evidence["categoryIndex"] = categoryIndex ? json(*categoryIndex) : json(nullptr);
    evidence["filterFlag"] = filter ? json(*filter) : json(nullptr);
    evidence["layoutFlag"] = layoutFlag ? json(*layoutFlag) : json(nullptr);
}

void ObservePendingCategory(const RE::GFxValue& panel, const RE::GFxValue& categories,
                            const RE::GFxValue& items, json& evidence) {
    RE::GFxValue typeFilter, selected;
    ObserveCategoryFields(panel, items, typeFilter, evidence);
    const auto index = ReadInteger(categories, "selectedIndex", 0, kMaxCategories - 1);
    const auto flag = ReadObject(categories, "selectedEntry", selected) ? ReadUnsignedBits(selected, "flag")
                                                                       : std::nullopt;
    evidence["selectedIndex"] = index ? json(*index) : json(nullptr);
    evidence["selectedFlag"] = flag ? json(*flag) : json(nullptr);
}

bool ObserveCoalescedUpdate(const RE::GFxMovieView& movie, const RE::GFxValue& panel, const RE::GFxValue& items,
                            const RE::GFxValue& nameFilter, const RE::ItemList& nativeList, const json& category,
                            inventory_list::State categoryState, inventory_list::State itemState,
                            const json& asset, const json& focus, json& evidence) {
    json imports = json::object();
    const auto route = focus.find("keyboardRoute");
    const bool existingPin = route != focus.end() && route->at("pinnedMovie") == true;
    bool exactAssets = existingPin;
    if (existingPin) {
        imports = focus.at("routeAssets");
    } else {
        exactAssets = PinKeyboardRouteAssets(asset, imports);
    }
    evidence["routeAssets"] = std::move(imports);
    RE::GFxValue typeFilter, enumeration, raw, filtered;
    ObserveCategoryFields(panel, items, typeFilter, evidence);
    const auto& filter = evidence.at("filterFlag");
    const bool categoryAndFilterAgree = category.at("index") == evidence.at("categoryIndex") &&
                                        category.at("flag") == filter && filter == evidence.at("layoutFlag");
    const bool listsBound = exactAssets && categoryAndFilterAgree && ReadObject(items, "listEnumeration", enumeration) &&
                            ReadArray(enumeration, "_entryData", raw) && SameMember(items, "entryList", raw) &&
                            ReadArray(enumeration, "_filteredData", filtered);
    const bool rawRowsMatch = listsBound && ReadFilterChain(movie, panel, typeFilter, nameFilter, enumeration) &&
                              FilteredRowsMatch(raw, filtered, filter.get<std::uint32_t>(), nativeList);
    const bool visibleBindings = listsBound && VisibleBindingsMatch(items, filtered);
    evidence["rawRowsMatch"] = rawRowsMatch;
    evidence["visibleBindings"] = visibleBindings;
    return inventory_list::CanCoalesce(categoryState, itemState, exactAssets, categoryAndFilterAgree,
                                       rawRowsMatch, visibleBindings);
}

json ObserveSkyUi(const RE::InventoryMenu& menu, const RE::ItemList& nativeList, RE::FormID nativeSelection,
                  const json& asset, json& focusEvidence, json& settleEvidence) {
    // This is a layout probe. The declared version cannot replace a pinned winning movie and live qualification.
    const auto& root = menu.GetRuntimeData().root;
    const auto* movie = menu.uiMovie.get();
    RE::GFxValue version, panel, categories, items, nameFilter;
    if (!movie || !root.IsObject() ||
        !movie->GetVariable(&version, "_global.InventoryLists.SKYUI_VERSION_STRING") || !version.IsString() ||
        !version.GetString() || std::string_view(version.GetString()) != kSkyUiVersion ||
        !ReadObject(root, "inventoryLists", panel) || !ReadObject(panel, "categoryList", categories) ||
        !ReadObject(panel, "itemList", items) || items != nativeList.root ||
        !ReadObject(panel, "_nameFilter", nameFilter)) {
        return Unavailable("unsupported_layout");
    }
    const auto state = ReadInteger(panel, "currentState", 0, 3);
    const auto categoryList = ReadListEvidence(categories);
    const auto itemList = ReadListEvidence(items);
    const auto categoryState = inventory_list::Classify(categoryList);
    const auto itemState = inventory_list::Classify(itemList);
    using inventory_list::State;
    settleEvidence = {{"schemaVersion", 1}, {"mode", "unavailable"},
                      {"panelState", state ? json(*state) : json(nullptr)},
                      {"category", ListEvidenceJson(categoryList)}, {"items", ListEvidenceJson(itemList)}};
    if (state == 3 || categoryState == State::pending || categoryState == State::updateOnly ||
        itemState == State::pending) {
        settleEvidence["mode"] = "updating";
        ObservePendingCategory(panel, categories, items, settleEvidence);
        return Unavailable("updating");
    }
    const auto search = ReadInteger(panel, "_searchKey", -1, 255);
    const auto switchTab = ReadInteger(root, "_switchTabKey", -1, 255);
    if (state != 1 || ReadBool(root, "bFadedIn") != true || ReadBool(root, "bPCControlsReady") != true ||
        categoryState != State::idle || itemState == State::unavailable ||
        ReadInteger(items, "platform", 0, 0) != 0 || ReadInteger(categories, "platform", 0, 0) != 0 ||
        ReadInteger(nameFilter, "_filterLength", 0, 0) != 0 || !search || *search == kEnterScanCode ||
        !switchTab || *switchTab == kEnterScanCode || !ListControlsReady(categories) || !ListControlsReady(items) ||
        ReadInteger(items, "scrollDelta", 1, 1) != 1 || ReadBool(items, "isPressOnMove") != false) {
        return Unavailable("controls_unavailable");
    }
    const auto admission = ObserveFocus(*movie, root, panel, categories, items, asset, focusEvidence);
    if (admission == Admission::refused) {
        return Unavailable("focus_unavailable");
    }
    auto category = ReadCategory(categories);
    if (!category) {
        return Unavailable("category_unavailable");
    }
    const bool coalesced = itemState == State::updateOnly;
    if (coalesced && !ObserveCoalescedUpdate(*movie, panel, items, nameFilter, nativeList, *category,
                                            categoryState, itemState, asset, focusEvidence, settleEvidence)) {
        settleEvidence["mode"] = "updating";
        return Unavailable("updating");
    }
    auto navigation = ObserveRows(items, nativeList, nativeSelection);
    if (navigation["status"] == "ready") {
        settleEvidence["mode"] = coalesced ? "coalesced-item-update" : "normal";
        if (coalesced) {
            navigation["listSettle"] = "coalesced-item-update";
        }
        navigation["layout"] = "skyui-pc";
        navigation["reportedMovieVersion"] = kSkyUiVersion;
        navigation["focus"] = "items";
        if (admission == Admission::logicalRoute) {
            navigation["focusRoute"] = "clik-keyboard";
        }
        navigation["category"] = std::move(*category);
        // The audited PC movie maps raw arrow/Return keys. MenuMode Accept may be a different key.
        navigation["scancodes"] = {{"left", 0xCB}, {"right", 0xCD}, {"up", 0xC8}, {"down", 0xD0},
                                    {"accept", kEnterScanCode}};
    }
    return navigation;
}

void ObserveBinding(json& result, const char* name, const RE::ControlMap& controls,
                    const RE::BSFixedString& event, RE::UserEvents::INPUT_CONTEXT_ID context,
                    const char* contextName) {
    const auto key = controls.GetMappedKey(event, RE::INPUT_DEVICE::kKeyboard, context);
    if (key > 0 && key < 255) {
        result[name] = {{"event", event.c_str()}, {"context", contextName},
                        {"device", "keyboard"}, {"scancode", key}};
    }
}

std::optional<RE::FormID> RequestedItem(const json& args) {
    if (!args.contains("itemFormId")) {
        return std::nullopt;
    }
    const auto& value = args["itemFormId"];
    if (!value.is_string()) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    const auto& text = value.get_ref<const std::string&>();
    RE::FormID id{};
    if (text.size() != 10 || !text.starts_with("0x")) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    const auto* end = text.data() + text.size();
    const auto parsed = std::from_chars(text.data() + 2, end, id, 16);
    if (parsed.ec != std::errc{} || parsed.ptr != end || id == 0 || text != FormIdText(id)) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    return id;
}

json EquippedFormId(const RE::TESForm* equipped) {
    if (!equipped) {
        return nullptr;
    }
    const auto id = equipped->GetFormID();
    if (!id || RE::TESForm::LookupByID(id) != equipped) {
        throw ToolError(409, "Native equipped form identity is unavailable");
    }
    return FormIdText(id);
}

json ObserveItem(RE::FormID itemId, bool wantsEquipment) {
    auto* player = RE::PlayerCharacter::GetSingleton();
    auto* item = RE::TESForm::LookupByID<RE::TESBoundObject>(itemId);
    if (!player || player->GetFormID() != 0x14 || !player->GetParentCell() || !item ||
        !player->GetInventoryChanges(true)) {
        throw ToolError(409, "Native player inventory or exact item is unavailable");
    }

    const auto matchesItem = [item](RE::TESBoundObject& candidate) { return &candidate == item; };
    std::int32_t count = 0;
    json equipment;
    // Use existing inventory data only. Never initialize inventory here.
    if (wantsEquipment) {
        const auto type = item->GetFormType();
        if (type != RE::FormType::Weapon && type != RE::FormType::Armor) {
            throw ToolError(400, "Native equipment observations require a weapon or armor form");
        }
        if (!player->Get3D(false) || !player->GetActorRuntimeData().currentProcess) {
            throw ToolError(409, "Native player equipment process is unavailable");
        }
        const auto items = player->GetInventory(matchesItem, true);
        const auto found = items.find(item);
        if (found == items.end() || !found->second.second ||
            found->second.second->object != item || found->second.first <= 0) {
            throw ToolError(409, "Native exact equipment inventory entry is unavailable");
        }
        count = found->second.first;
        equipment = {
            {"worn", found->second.second->IsWorn()},
            {"rightHandFormId", EquippedFormId(player->GetEquippedObject(false))},
            {"leftHandFormId", EquippedFormId(player->GetEquippedObject(true))}
        };
    } else {
        const auto counts = player->GetInventoryCounts(matchesItem, true);
        const auto found = counts.find(item);
        count = found == counts.end() ? 0 : found->second;
    }
    if (count < 0) {
        throw ToolError(409, "Native exact inventory count is invalid");
    }
    json result{{"formId", FormIdText(item->GetFormID())},
                {"formType", std::string(RE::FormTypeToString(item->GetFormType()))},
                {"count", count}, {"ownerFormId", "0x00000014"}};
    if (const auto* alchemy = item->As<RE::AlchemyItem>()) {
        result["food"] = alchemy->IsFood();
        result["poison"] = alchemy->IsPoison();
    }
    if (wantsEquipment) {
        result["equipment"] = std::move(equipment);
    }
    return result;
}

json ObserveInventory(const json& args, const ToolContext&) {
    const auto requestedItem = RequestedItem(args);
    const auto assetArg = args.find("assetIdentity");
    if (assetArg != args.end() && !assetArg->is_boolean()) {
        throw ToolError(400, "Inventory asset identity must be a boolean");
    }
    const bool wantsAsset = assetArg != args.end() && assetArg->get<bool>();
    const auto navigationArg = args.find("navigation");
    if (navigationArg != args.end() && !navigationArg->is_boolean()) {
        throw ToolError(400, "Inventory navigation must be a boolean");
    }
    const bool wantsNavigation = navigationArg != args.end() && navigationArg->get<bool>();
    const auto equipmentArg = args.find("equipment");
    if (equipmentArg != args.end() && !equipmentArg->is_boolean()) {
        throw ToolError(400, "Inventory equipment must be a boolean");
    }
    const bool wantsEquipment = equipmentArg != args.end() && equipmentArg->get<bool>();
    if (wantsEquipment && !requestedItem) {
        throw ToolError(400, "Inventory equipment observations require itemFormId");
    }
    return MainThread::RunAndWait([requestedItem, wantsNavigation, wantsEquipment, wantsAsset]() -> json {
        static std::uint64_t sampleId = 0;  // Accessed only on the UI task queue.
        auto* ui = RE::UI::GetSingleton();
        if (!ui) {
            throw ToolError(503, "Native UI state is unavailable");
        }

        const auto menu = ui->GetMenu<RE::InventoryMenu>();
        const bool open = menu && menu->OnStack();
        const bool worldPaused = ui->GameIsPaused();
        json observation{
            {"contract", "devbench.inventory_menu"}, {"schemaVersion", 1},
            {"phase", "skse_ui_task"}, {"sampleId", ++sampleId}, {"worldPaused", worldPaused},
            {"inventory", {{"open", open}, {"selection", {{"status", "closed"}}}}}
        };
        if (wantsAsset) {
            observation["assetIdentity"] = ObserveInventoryAsset(open ? menu.get() : nullptr);
        }
        const auto* player = RE::PlayerCharacter::GetSingleton();
        if (const auto* cell = player && player->GetFormID() == 0x14 ? player->GetParentCell() : nullptr;
            cell && cell->GetFormID() != 0) {
            observation["worldCellFormId"] = FormIdText(cell->GetFormID());
        }
        if (requestedItem) {
            observation["item"] = ObserveItem(*requestedItem, wantsEquipment);
        }
        auto& inventory = observation["inventory"];
        const bool inputBlocked = !ui->IsShowingMenus() || ui->IsModalMenuOpen() ||
            ui->IsMenuOpen("Console") || std::ranges::any_of(ui->menuStack, [&](const auto& other) {
                return other && other.get() != menu.get() && other->OnStack() &&
                    (other->PausesGame() || other->FreezeFramePause() || other->Modal() ||
                     (!other->AlwaysOpen() && (other->UsesCursor() || other->UsesMenuContext())));
            });
        inventory["inputBlocked"] = inputBlocked;
        const auto* controls = RE::ControlMap::GetSingleton();
        const auto* events = RE::UserEvents::GetSingleton();
        if (controls && events) {
            auto& transition = inventory["transitionControls"] = json::object();
            ObserveBinding(transition, "open", *controls, events->quickInventory,
                           RE::UserEvents::INPUT_CONTEXT_ID::kGameplay, "Gameplay");
            ObserveBinding(transition, "close", *controls, events->cancel,
                           RE::UserEvents::INPUT_CONTEXT_ID::kMenuMode, "MenuMode");
            if (open) {
                ObserveBinding(inventory, "activation", *controls, events->accept,
                               RE::UserEvents::INPUT_CONTEXT_ID::kMenuMode, "MenuMode");
            }
        }
        if (!open) {
            if (wantsNavigation) {
                inventory["navigation"] = Unavailable("closed");
            }
            return observation;
        }

        inventory["pausesGame"] = menu->PausesGame();
        inventory["freezeFramePause"] = menu->FreezeFramePause();
        const bool canObserveNavigation = wantsNavigation && !inputBlocked && worldPaused && menu->PausesGame();
        if (wantsNavigation && !canObserveNavigation) {
            inventory["navigation"] = Unavailable(inputBlocked ? "input_blocked" : "world_not_paused");
        }
        auto& selection = inventory["selection"];
        selection["status"] = "unavailable";

        auto* list = menu->GetRuntimeData().itemList;
        if (!list || list->updatePending || !list->root.IsObject()) {
            selection["reason"] = "item_list_unavailable_or_updating";
            if (canObserveNavigation) {
                inventory["navigation"] = Unavailable(list && list->updatePending ? "updating" : "rows_unavailable");
            }
            return observation;
        }
        // Guard the engine helper's conversion from an arbitrary ActionScript Number to int32.
        const auto selectedIndex = ReadInteger(list->root, "selectedIndex", 0, std::numeric_limits<std::int32_t>::max());
        const auto formId = selectedIndex ? ItemFormId(list->GetSelectedItem()) : 0;
        if (!formId) {
            selection["reason"] = "selected_form_unavailable";
        } else {
            selection = {{"status", "selected"}, {"formId", FormIdText(formId)}};
        }
        if (canObserveNavigation) {
            json focusEvidence, settleEvidence;
            const json noAsset;
            const auto asset = observation.find("assetIdentity");
            inventory["navigation"] = ObserveSkyUi(*menu, *list, formId,
                                                   asset != observation.end() ? *asset : noAsset,
                                                   focusEvidence, settleEvidence);
            if (!focusEvidence.is_null()) {
                inventory["navigationFocus"] = std::move(focusEvidence);
            }
            if (!settleEvidence.is_null()) {
                inventory["navigationSettle"] = std::move(settleEvidence);
            }
        }
        return observation;
    }, std::chrono::milliseconds(1500), nullptr, MainThread::Queue::kUi);
}
}

void Register(ToolRegistry& registry) {
    ToolDescriptor descriptor;
    descriptor.name = "inventory_menu";
    descriptor.readOnly = true;
    descriptor.description = "Read native InventoryMenu state, control mappings, selection and optional SkyUI navigation, exact player item count, equipment, or resolved menu resource identity in one UI task.";
    descriptor.inputSchema = {{"type", "object"}, {"properties", {{"itemFormId", {{"type", "string"}}},
                                                                 {"assetIdentity", {{"type", "boolean"}}},
                                                                 {"navigation", {{"type", "boolean"}}},
                                                                 {"equipment", {{"type", "boolean"}}}}}};
    registry.Register(std::move(descriptor), &ObserveInventory);
}
}
