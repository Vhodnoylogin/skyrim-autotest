> Historical reference. For current commands see the [native guide](../native-actions.md).

# Release components

> This layout describes the Python packages through 0.9.0. For the native
> 0.10.0 archives and Queue 0.7.0 see [migration and contents](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/release-0.10.0.md).

Skyrim Autotest has a common executor and three selectable components.

| Pack | Contents | Dependency |
| --- | --- | --- |
| `common` | Executor, session lifecycle, MO2 and DevBench transport, observation, recovery, extension ABI, local CLI and model integration guide. | None |
| `se` | Flat-game examples, SE configuration, keyboard/mouse qualification and SE provider recipes. | `common` |
| `vr` | VR examples, SteamVR/driver setup, controller and world observation scenarios, optional original PNG add-on source and recipe. | `common` |
| `semi-test` | Owner session setup, terminal text input and replies, external speech, handoff and original capture workflows. | `common` and at least one of `se`, `vr` |

Each installation includes the [same five core capabilities](standalone.md).
Select one or both game editions. The standard SE and VR archives already include
[Polygon player dialogue](player-dialogue.md), text input and the optional
Speech Broker client. Speech models and audio devices are external. The
semi-test pack adds the separate capture and operator workflows. Each role installs its Python implementation and resources with
the common executor. A single-edition install omits the other edition’s code.
[Private mod adapters](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/source-tree.md#private-test-adapters) live in their own repositories. The complete portable ZIP and wheel offer a single
download for a standalone installation. Shared private-test helpers for fixture
settings and VR tracking calibration remain available to developers. Neither
helper is required to run a public observer or included in the Nexus cores.

## Install

Keep the trusted hash of `components.json` with the release. An SE-only
installation downloads the manifest, `common` and `se`. For VR, download
`common` and `vr`. Add `semi-test` for operator and capture tools.
The complete tool set can be assembled in a single directory by selecting
all three functional roles.

Verify the downloaded common ZIP against its published hash, then extract it
into a temporary setup directory. Use the installer from that extraction with
the still-packed downloads. For example, to install VR with human interaction:

```text
python <common-extraction>/tools/release_components.py install --directory <download-directory> --manifest-sha256 <components-json-sha256> --output <new-executor-directory> --with vr --with semi-test
python <new-executor-directory>/run.py init --directory <new-configuration-directory>
```

Assembly checks the selected archives and writes their installed selection
only after verifying every projected file. Install each revision into a
fresh directory. Follow the [standalone guide](standalone.md) to configure your
game dependencies. The human-input channel is configured separately when used.

## Maintainer build and acceptance

Create the canonical release first, then build and verify the four archives.

```text
python tools/build_distribution.py --output <canonical-directory>
python tools/release_components.py build --distribution <canonical-directory> --manifest-sha256 <canonical-manifest-sha256> --output <component-directory>
python tools/release_components.py verify --directory <component-directory> --manifest-sha256 <components-json-sha256>
```

- **SE** exercises an isolated native cycle, input, observed effects, saves,
  exit and restoration. Qualify the exact release executor with the SE
  Polygon scenario.
- **VR** uses its own runtime and input routes. Qualify the timed cycle and
  verify physical devices separately. Virtual controller events are valid
  only for the virtual route.
- **Semi-test** adds a supervised mode to the chosen game. Verify the
  owner handoff, strict capture, actual text and speech delivery, observed
  action and appropriate cleanup with a live operator. Routed VR
  `ownerScene` accepts the installed SteamVR route and the virtual file route.
  VR capture additionally needs a compatible [strict renderer](vr-original-capture.md). External callbacks
  and audibility need their own evidence.

The installation receipt records the selected resources, the full source hash
(`executorSourceSha256`) and the installed runtime hash (`runtimeSourceSha256`). Native qualification records the tested edition, assets and delivery.
[Edition qualification](executor-qualification.md)
