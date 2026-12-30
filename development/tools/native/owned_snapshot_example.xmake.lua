-- Copy as xmake.lua into the standalone example build directory.
set_xmakever("3.1.1")
set_project("autotest-owned-snapshot-example")
set_languages("c++23")
set_encodings("utf-8")
set_policy("package.requires_lock", true)
add_rules("mode.releasedbg")

local sdk = os.getenv("AUTOTEST_DEV_BENCH_SDK") or "."
includes(path.join(sdk, "lib/commonlibsse-ng"))
add_requires("nlohmann_json")

local function snapshot_target(name, kind, source, direct_pump)
    target(name)
        set_kind(kind)
        set_default(false)
        add_deps("commonlibsse-ng")
        add_packages("nlohmann_json")
        add_defines("_WINSOCKAPI_", "DEVBENCHAPI_GAME_SKYRIM=1")
        add_includedirs(path.join(sdk, "include"), "native/examples")
        add_files(path.join(sdk, "include/DevBenchAPI.cpp"), source)
        if direct_pump or name == "vr-save-mapping-check" then
            add_includedirs("native/observation")
        end
        if direct_pump then
            add_headerfiles("native/observation/SEDirectPump.h", "native/observation/SEDirectPumpImage.h",
                "native/observation/SEPumpPermit.h")
            add_syslinks("advapi32", "user32")
        end
    target_end()
end

snapshot_target("AutotestExampleObserver", "shared", "native/examples/OwnedSnapshotExample.cpp", true)
snapshot_target("AutotestSELocomotionObserver", "shared", "native/observation/SELocomotionObserver.cpp", true)
snapshot_target("AutotestSELookObserver", "shared", "native/observation/SELookObserver.cpp", true)
snapshot_target("AutotestSECameraObserver", "shared", "native/observation/SECameraObserver.cpp", true)
snapshot_target("se-camera-check", "binary", "tests/native/se_camera_observer.cpp", true)
snapshot_target("owned-snapshot-check", "binary", "tests/native/owned_snapshot_example.cpp", true)
snapshot_target("AutotestTimedActionExample", "shared", "native/examples/OwnedTimedActionExample.cpp")
snapshot_target("owned-timed-action-check", "binary", "tests/native/owned_timed_action_example.cpp")

snapshot_target("AutotestVRSaveMapping", "shared", "native/observation/VRSaveMappingObserver.cpp")
snapshot_target("vr-save-mapping-check", "binary", "tests/native/vr_save_mapping_observer.cpp")

target("owned-vr-pump-check")
    set_kind("binary")
    set_default(false)
    add_files("tests/native/owned_vr_pump.cpp")
    add_headerfiles("native/observation/SEDirectPump.h", "native/observation/SEDirectPumpImage.h",
        "native/observation/SEGameWindow.h", "native/observation/SEPumpPermit.h")
    add_syslinks("advapi32", "user32")
target_end()
