# Read-only MO2 save mapping for Skyrim VR and SE

The [full VR qualification scenario](../common/src/main/skyrim_autotest/examples/vr-full-cycle.scenario.json)
starts through New Game and creates its checkpoint inside the run. Before
launch, the executor writes one randomly named `Autotest_Map_*.probe` file
containing 32 random lowercase hexadecimal characters into the disposable MO2
profile's saves directory. At gameplay readiness it verifies that the exact Skyrim VR
process can read those bytes through its default `__MO_Saves` alias. The
challenge requires no existing save or SKSE co-save.

## DevBench files

For a VR profile with the official DevBench files and game listing APIs,
the following PowerShell fragment selects the one-DLL route. Use the path
of the actual winning DevBench binary. This example edits an in-memory
configuration object. Confirm the expected file before using its hash.

```powershell
$config | Add-Member -Force -NotePropertyName allow_owned_save_load -NotePropertyValue $true
$config | Add-Member -Force -NotePropertyName vr_save_mapping -NotePropertyValue @{
    mode = 'devbench-files'
    devbenchSha256 = (Get-FileHash -LiteralPath $devbenchDll -Algorithm SHA256).Hash.ToLowerInvariant()
}
```

The executor checks the loaded DevBench image, the game identity and port,
MO2 local profile settings and the active save alias. It holds a regular
single-link challenge open for reading, rejects a visible shadow copy, checks
the default directory with a filtered `game.list`, then calls `files.read`
under `mygames` with the relative path `__MO_Saves/Autotest_Map_<marker>.probe`.
Only the filename is sent. The reply must identify this root and path and
return exactly the 32 expected ASCII bytes as text. There is no fallback
after a failed read. SE uses this route for a native nonce when advertised,
with a staged, VFS or unique preflight DevBench hash. Pinned ESS mapping
and the legacy SE NPC provider remain available on their original routes.

An owned Skyrim VR 1.4.15.0 run with MO2 2.5.2 and DevBench 1.43.0
verified the nonce through USVFS and completed a disposable save/load
round trip in RealmLorkhan. Other profile layouts require their own check.
The DevBench response cannot attest to the file handle inside the game. Keep the two-DLL route below for that guarantee. An
existing two-pin configuration always requests its original provider.

## Dedicated VR observer

[AutotestVRSaveMapping](../autotest-vr/src/main/native/observation/VRSaveMappingObserver.cpp) is a
standalone SKSE plugin for Skyrim VR 1.4.15. Its legacy SKSEVR interface
reports runtime `0x010400F1` (1.4.15.1). Query checks that value, and Load
also checks the independently identified VR executable version, 1.4.15.0.
At SKSE `kDataLoaded` it registers
`inspect` kind `autotest_vr_save_mapping` through DevBench's public interface
001. It accepts a capabilities read and a bounded mapping read. The mapping
read opens exactly one regular file within the alias and returns the matching
bytes, filename token, virtual directory and process identity. The executor
checks the registration schema, exact loaded DLLs, process creation time, and
its own copy of the challenge. It repeats the mapping read when guarding each
owned save or load. The probe remains in the copied profile for the run and
goes into its archive during ordinary restoration.

## Build the provider

For a portable installation, follow the [standalone observer recipe](owned-snapshot-example.md).
It builds both AutotestExampleObserver.dll and AutotestVRSaveMapping.dll
in the same external build directory. Run the native checks there, then use
the [offline configuration example](standalone.md#check-the-bundled-vr-full-cycle-offline)
with your separately prepared VR DevBench host. The 1.36 SDK supplies build
headers and API code. The game still requires DevBench 1.39 or newer.

### Alternative build inside the SDK checkout

In an external build directory, acquire [official DevBench 1.36](https://github.com/alandtse/devbench/tree/cb0c0a9898f656e6df9697570026e7ef2705c44f)
at commit `cb0c0a9898f656e6df9697570026e7ef2705c44f` and initialize its
recursive submodules. The CommonLibVR source must be pinned to
`abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7`. Use the pinned checkout's
`include/DevBenchAPI.h` and `include/DevBenchAPI.cpp`. Follow the [x64 MSVC,
Xmake and dependency-lock setup](devbench-136-arraydecode.md#explicit-offline-build-and-controls).

Add this opt-in target to the DevBench build checkout's `xmake.lua`. Replace
`<Autotest>` with the path to the exact Autotest source.

```lua
target("AutotestVRSaveMapping")
    set_default(false)
    set_kind("shared")
    add_deps("commonlibsse-ng")
    add_packages("nlohmann_json")
    add_includedirs("include")
    add_files("<Autotest>/native/observation/VRSaveMappingObserver.cpp", "include/DevBenchAPI.cpp")
target_end()
```

Build with `xmake build -y -j 6 AutotestVRSaveMapping`. Record the hashes of the
source, SDK inputs, and output DLL, and keep all external build inputs and DLL
outputs outside the Autotest repository. Use a VR-compatible DevBench DLL
constructed from the reviewed recipe for the intended profile.

## Configure and verify

In the external VR operator configuration, set `allow_owned_save_load` to
`true` and provide the actual lower-case SHA-256 hashes. Stage those exact
DLLs in the disposable run. Merge the fragment with the other VR providers
and settings for the selected profile.

```json
{
  "allow_owned_save_load": true,
  "vr_save_mapping": {
    "devbenchSha256": "<sha256 of devbench.dll>",
    "providerSha256": "<sha256 of AutotestVRSaveMapping.dll>"
  },
  "staged_plugins": [
    {
      "source": "<external build>/devbench.dll",
      "destination": "SKSE/Plugins/devbench.dll",
      "sha256": "<sha256 of devbench.dll>"
    },
    {
      "source": "<external build>/AutotestVRSaveMapping.dll",
      "destination": "SKSE/Plugins/AutotestVRSaveMapping.dll",
      "sha256": "<sha256 of AutotestVRSaveMapping.dll>"
    }
  ]
}
```

Run `config-check` on the final package and operator configuration. In a live
Polygon qualification, verify the exact read-only mapping admission, use
`platform` with `scope: "owned-disposable-profile"` for the new checkpoint,
and retain the ESS and SKSE hashes, native load lifecycle and fresh gameplay
observations. Confirm controlled exit and profile archival. The mapping check
establishes the process's view of the owned directory. The save pair,
post-load inventory count and live ABI read establish the round trip.
