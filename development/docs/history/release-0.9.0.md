> Historical reference. For current commands see the [native guide](../native-actions.md).

## Skyrim Autotest 0.9.0 · SE/AE and VR

- Both editions now ship together. Install the core matching your game and use DevBench 1.44.0.
- SE/AE discovery accepts more runtime versions. CommonLib handles basic world reads. Features that depend on a specific engine build report availability separately. Older runtimes still require compatible SKSE, Address Library and DevBench builds.
- Record the game window with frame markers and compare frame times along a repeatable route through Riften. VR sampling now checks for gaps in the frame sequence.
- VR includes the BSD-licensed virtual headset and controller adapter from 0.8.0 and can recover once from an early startup stall before the scenario starts.

## Skyrim Autotest Physics 0.7.1

Rebuilt Geometry 1.1.4, Havok 1.2.3, CBPC 1.1.3 and FSMP 1.1.3 for both editions. VR observers now wait for a complete input cycle before sampling. On SE, unsupported native hooks remain inactive. Select the matching edition in the installer.

## Verification

Three queued game sessions on SE and VR passed 88 checks, including five consecutive samples per observer in VR. Older SE builds were checked offline only. Launch Queue 0.6.0 is unchanged.
