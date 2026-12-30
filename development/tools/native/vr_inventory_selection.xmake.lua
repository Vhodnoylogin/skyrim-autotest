set_xmakever("3.1.1")
set_project("autotest-vr-inventory-selection")
set_allowedplats("windows")
set_allowedarchs("x64")
set_languages("c++23")
set_encodings("utf-8")
set_runtimes("MD")
add_rules("mode.releasedbg")
set_defaultmode("releasedbg")
set_policy("package.requires_lock", true)

local function input(key)
    return os.getenv("AUTOTEST_INVENTORY_" .. key)
end

target("AutotestVRInventorySelection")
    set_kind("shared")
    add_files("src/InventorySelection.cpp", "sdk/DevBenchAPI.cpp")
    add_includedirs("src", "sdk")
    add_includedirs(
        input("COMMONLIB_HEADERS"), input("OPENVR_HEADERS"), input("DIRECTXMATH_HEADERS"),
        input("DIRECTXTK_HEADERS"), input("SPDLOG_HEADERS"), input("SIMPLEINI_HEADERS"),
        input("XBYAK_HEADERS"), input("RAPIDCSV_HEADERS"), input("JSON_HEADERS")
    )
    add_defines(
        "DEVBENCHAPI_GAME_SKYRIM=1",
        "ENABLE_SKYRIM_SE=1", "ENABLE_SKYRIM_AE=1", "ENABLE_SKYRIM_VR=1",
        "SKSE_SUPPORT_PATCH_SAFETY=1", "SKSE_SUPPORT_XBYAK=1", "REX_OPTION_INI=1",
        "SPDLOG_COMPILED_LIB", "SPDLOG_USE_STD_FORMAT", "SPDLOG_WCHAR_TO_UTF8_SUPPORT",
        "_WINSOCKAPI_", "NOMINMAX"
    )
    add_cxflags("/EHsc", "/permissive-", "/Zc:preprocessor", { force = true })
    add_linkdirs(input("COMMONLIB_LIBDIR"), input("DIRECTXTK_LIBDIR"), input("SPDLOG_LIBDIR"))
    add_links("commonlibsse-ng", "DirectXTK", "spdlog")
    add_syslinks("advapi32", "bcrypt", "d3d11", "d3dcompiler", "dbghelp", "dxgi", "ole32", "shell32", "shlwapi", "user32", "version")
target_end()

target("AutotestVRInventorySelectionTests")
    set_kind("binary")
    add_files("tests/InventorySelectionTest.cpp")
    add_includedirs("src")
target_end()
