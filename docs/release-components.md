# Release components

Skyrim Autotest has a common executor and three selectable components.

| Pack | Contents | Dependency |
| --- | --- | --- |
| `common` | Executor, session ownership, MO2 and DevBench transport, observation, save custody, recovery, ABI and evidence. Shared provider build resources stay here. | None |
| `se` | Flat-game examples, SE configuration, keyboard/mouse qualification and SE provider recipes. | `common` |
| `vr` | VR examples, SteamVR/driver setup, controller and world observation scenarios. | `common` |
| `semi-test` | Owner session setup, external text and speech integration, handoff and original capture workflows. | `common` and at least one of `se`, `vr` |

The common archive retains the entire pinned Python executor. Some provider
recipes and code depend on both editions' validation or evidence schemas.
Each role installs only its selected resources while preserving exact
executor source identity. The canonical portable, wheel and agent kit
remain available for Polygon and historical archive replay.

## Build and install

Produce the usual release first. Build the four archives under a separate
output folder from its verified canonical manifest.

```text
python tools/build_distribution.py --output <canonical-directory>
python tools/release_components.py build --distribution <canonical-directory> --manifest-sha256 <canonical-manifest-sha256> --output <component-directory>
python tools/release_components.py verify --directory <component-directory> --manifest-sha256 <components-json-sha256>
```

Keep the trusted hash of `components.json` with the release. An SE-only
installation downloads the manifest, `common` and `se`. For VR, download
`common` and `vr`. Add the `semi-test` archive for owner interaction.
The complete tool set can be assembled in a single directory by selecting
all three functional roles.

```text
python tools/release_components.py install --directory <download-directory> --manifest-sha256 <components-json-sha256> --output <new-executor-directory> --with vr --with semi-test
python <new-executor-directory>/run.py init --directory <new-configuration-directory>
```

Assembly checks the selected archives and writes their installed selection
only after verifying every projected file. Install each revision into a
fresh directory. Configure game files, MO2, SKSE, DevBench, drivers, the
operator endpoint and runtime paths separately. Version and hash those
inputs in the normal setup. An assembled directory grants no game launch
authority.

## Acceptance by role

- **SE** exercises an isolated native cycle, input, observed effects, saves,
  exit and restoration. Qualify the exact release executor with the SE
  Polygon scenario.
- **VR** uses its own runtime and input routes. Qualify the timed cycle and
  verify physical devices separately. Virtual controller events are valid
  only for the virtual route.
- **Semi-test** adds a supervised mode to the chosen game. Verify the
  owner handoff, strict capture, actual text and speech delivery, observed
  action and appropriate cleanup with a live operator. Routed VR
  `ownerScene` handoff currently needs the virtual file input route.
  External callbacks and audibility need their own evidence.

The installation receipt records the selected resources and common executor
hash. Native qualification records the tested edition, assets and delivery.
[Edition qualification](executor-qualification.md)
