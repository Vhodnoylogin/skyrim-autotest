# Skyrim Autotest 0.11.0 candidate verification

On 2027-01-02 both test installations completed the six scenarios below.
The game archives came from `4eddb7bd887151f36d45b94e1bee263121c3a853` on `release_0.11.0`.
The shared Queue archive was byte-identical to the 0.7.0 release.
This record covers the stated builds and scenarios. Publication is pending.

| Archive | Files | SHA-256 |
|---|---:|---|
| Skyrim-Autotest-SE-AE-0.11.0.zip | 16 | `78792e924db63827ef89d6a65fdd4d67dc6670627ab3083f44d361588f4abd14` |
| Skyrim-Autotest-VR-0.11.0.zip | 23 | `9133166d688e59a2e5556a18e10e273ffdd192318f44f2e2eca0544efb20effe` |
| Skyrim-Launch-Queue-0.7.0.zip | 6 | `41f31b527957473e3794ea32ac821825123ee8e49c3170f45bf96f0fa61040df` |

## Real game results

| Game | Scenario | Run | Game PIDs | After restart | VFS checks | Protected configs |
|---|---|---|---|---|---:|---:|
| SE 1.7.104.0 | Interfaces + RaceMenu | `20270102-210628-934192` | 26368 → 11060 | Select first | 16 | 15 |
| SE 1.7.104.0 | Helgen | `20270102-211002-26e731` | 41060 → 30216 | Continue second | 7 | 6 |
| SE 1.7.104.0 | Realm of Lorkhan | `20270102-211248-a89db1` | 32328 → 43384 | Continue second | 7 | 6 |
| VR 1.4.15.0 | Interfaces + stock editor | `20270102-211612-f60ca1` | 14832 → 47188 | Select first | 27 | 34 |
| VR 1.4.15.0 | Helgen | `20270102-211953-524da3` | 34676 → 42228 | Continue second | 16 | 24 |
| VR 1.4.15.0 | Realm of Lorkhan | `20270102-212246-90af23` | 46580 → 49832 | Continue second | 16 | 24 |

Each row used a separate shared Queue 0.7.0 ticket and a temporary MO2
profile. Bridge 3.0.1 (`dd3256e`) retained one environment lease across
two distinct launches. All 12 games exited with code 0. Queue 0.8.0
development was isolated from these tests.

* **Start and controls.** New Game used the quick start only for the
  vanilla provider. Autotest restored MQQuickstart to 0 in the editor.
  HelgenKeep01 was attached and MQ101 reported stage 1000 with the
  completion flag false. The alternate profile followed regular New
  into RealmLorkhan. Movement, looking, activation and fighting readings
  agreed with independent Papyrus queries after creation and both loads.
* **Editor.** The stock editor listed 10 races and 47 sliders. RaceMenu
  Anniversary Edition 0.5.0.0 b6 on SE exposed 194 sliders. Unsupported
  controls remained unavailable. Race, sex, built-in preset, weight 40,
  name and appearance fields survived confirmation, loading and restart.
  Stale controls and invalid slider values were refused. This checks editor
  data only. Rendered vertex positions require separate measurements.
* **Saves.** Each test started at marker count zero and saved counts
  one and two in distinct local ESS/SKSE pairs. Loading the first file
  restored count one and invalidated commands from the old generation.
  After a cold restart Continue restored count two. The other path selected
  the older file by its save number, refused confirmation of the wrong file
  and restored count one. Returning to the menu and quitting were checked
  in both processes. All 12 checkpoints were bound to the relevant launch.
* **Interface.** Both extended scenarios exercised SKSE Menu Framework
  3.24, HUD history, Papyrus, typed SKSE prompts and SkyUI MCM. Selecting
  an option in the 20-row page left values unchanged. The VR run also
  covered tutorial dismissal and a transparent closed panel. A conversation
  with Hulda included selecting an information topic and verifying that
  input paused and resumed before the menu closed. All five options
  stayed the same. Staging commands placed the player near the actor.
  No walking or navigation claim follows.
* **Origin.** The base record `Skyrim.esm:000947D2` and the winning
  Realm of Lorkhan override were reported separately. A controlled prompt
  resolved to the fixture callback. Its successor had no such attribution.
  The probes recorded `MessageBox.swf`. The in-game adapter leaves
  `uiProvider` and `initiator` null. A manager can identify a file supplier
  separately when it has evidence of the exact resource. The data here
  does not identify the calling Papyrus script. See the
  [procedure and control runs](interaction-tests.md).
* **Control.** Every process exposed 42 actions. After a live observation,
  the operator requested a node measurement in the first game and an
  inventory read in the second. The tests rejected writes without a grant.
  No process change forced a repeated read during these six runs.

## Installation and return

The controller verified the packages and their files before installation.
Each run checked active providers, plugin order and VFS, including expected
absence. The six runs covered 89 VFS checks. SKSE64 2.3.1 and SKSEVR
2.0.12 used DevBench 1.46.0. Root Builder 5.1.1 ran in passive mode on SE
and copy mode on virtual VR. The optional prompt fixture was installed in
its own mod in the interface scenarios only. The VR interface profile also
used Menu Mouse Fix 1.7.1.

The Bridge and Research archive hashes are
`2528220282939f6728fc2da6ce1e66a74f0d49110787d91bcb0ca128cf46c497` and
`6d5e8889cc524380cf58428762d58080ee2ba27cefaf012682fe52077ac73fb6`.
The DevBench archive hash is
`49cbbac596ba1fda8649397b1049d399a357c99137431c54c5b96c41dc71771e`.

The controller copied the confirmed save pairs outside the profiles,
checked all 24 files and obtained receipt acceptance before releasing the
copies. The test instances returned to their original settings, mods,
profiles, logs, Overwrite and save state. Two additional maintenance
tickets covered removal and restoration of the regular VR deployment.
The final inventory matched all 110 root files and three shader cache
files. No physical headset was used.

The optional RaceMenu VR 2 0.1.125 combination remains outside acceptance.
The separate diagnostic control reproduced the exit fault without the
Autotest game DLL. Use the stock VR editor for unattended restart.

The local `acceptance.json` has SHA-256 `0c9d5954f4e3a2e2428b5f2ce83429b28c0f9733fac81e60a0c02ad2d5a00ac1`. It records source
hashes, setup choices, observations and evidence hashes. Keep private run
files and save pairs outside published archives.

## Build verification after the source move

The [reorganized tree](source-tree.md) at `aadceb469ccd6311d24c65599b2cb7e2802585d9` passed the following
offline checks using the development build tools.

* Core and transport passed 334 portable checks and 23 DevBench checks.
* The SE build passed five CTest cases and the VR build passed one.
  The private VR driver protocol test also passed.
* Queue 0.7.0 passed six CTest cases and the 16-client contention test.
  The shared installation remained unchanged.
* Independent extraction verified all three manifests. Repacking the same
  binaries reproduced the ZIP files byte for byte. The action schema matched
  the earlier game build.

| Local build | Files | SHA-256 after the move |
|---|---:|---|
| Skyrim-Autotest-SE-AE-0.11.0.zip | 16 | `3815baf09aec74b298164933bb1b4d370e5ab39add5dca1864ffc77eff16afe3` |
| Skyrim-Autotest-VR-0.11.0.zip | 23 | `f073cf97424d9f5887ca032157a8395e49bfa821742bdf4690f508f4fd166bd9` |
| Skyrim-Launch-Queue-0.7.0.zip | 6 | `4079c04b926a2fcfbca9c046cc5fe02aeb8ecde70d471c536c5893e47a560a9b` |

Compared with the archives at the top of this page, each ZIP differs in
its executable or game DLL and the corresponding manifest. The remaining
files match exactly. These local rebuilds have no in-game qualification.
Keep the previous test results bound to the original archive hashes.

The separate [Save Inspector](../products/plugins/save-inspector/START-HERE.md)
0.1.0 ZIP matched the file supplied to the unpublished Nexus hub. Two
standalone clients, an EXE and a test DLL, linked the extracted SDK and
read synthetic co-saves. The EXE and the CLI reported the same error and
offset on truncated input. The game DLLs do not depend on this add-on.
