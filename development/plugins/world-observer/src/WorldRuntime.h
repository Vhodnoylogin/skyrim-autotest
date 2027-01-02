#pragma once
#include "WorldSchema.h"
#ifdef OBSERVER_SE104
#include "SEContract.h"
#endif
#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

namespace observer::world {
#ifdef OBSERVER_SE104
using Query = SERequest;
inline constexpr auto Target = Edition::se;
inline constexpr auto ParseQuery = ParseSE;
#else
using Query = Request;
inline constexpr auto Target = Edition::vr;
inline constexpr auto ParseQuery = Parse;
#endif

// Each DLL links exactly one edition. No VR layout is read by the SE build.
extern std::string session;
extern std::atomic<std::uint64_t> generation;
extern std::atomic<bool> loading;
std::int64_t Now();
bool Load(const SKSE::LoadInterface* skse);
// Called only from an SKSE task. A failed load must never be promoted.
bool TryInitialWorld(std::int64_t deadline);
json Snapshot(const Query& request, std::uint64_t gen, std::int64_t deadline);
std::string Hex(std::uint32_t id);
RE::TESObjectREFR* Ref(std::uint32_t id);
json Identity(RE::TESObjectREFR* ref, std::uint64_t gen);
json Vec(const RE::NiPoint3& point);
json Transform(const RE::NiTransform& transform);

// These functions belong to the edition adapter.
extern const char* const Version;
void Prepare(std::uint32_t message);
void WorldChanged(std::uint32_t message, bool initial);
struct InitialScene { bool player3D; bool playroom; };
InitialScene StartScene(RE::PlayerCharacter* player, RE::TESObjectCELL* cell);
json Capabilities();
json Frame();
RE::NiAVObject* ReadRoot(RE::TESObjectREFR* ref, bool first, std::uint64_t gen, json& out);
void ReadActorFields(RE::TESObjectREFR* ref, const Query& request, json& out);
bool ReadDomains(const Query& request, std::uint64_t gen, std::int64_t deadline, json& out);
}
