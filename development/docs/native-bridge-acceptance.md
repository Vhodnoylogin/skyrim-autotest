# Native Bridge joint acceptance, 2027-01-02

Internal build 1b66537d50 from dev/bridge-integration retained the 0.9.0
package label. Do not identify it by version alone. Bridge 3.0.0 358ecf1,
DevBench 1.44.0, shared Launch Queue 0.6.0. Existing test installations
and dedicated Skyrim Autotest SE and VR donor profiles were reused.
The temporary candidate replaced the original core under a separate
reservation per edition. These were integration checks, not clean release
installations. No observer plugin or diagnostic override was added.

| Edition | ZIP SHA-256 | Managed run | Observed player |
| --- | --- | --- | --- |
| SE | a242b44179b6b0c07aab6281a6d7dcc6cc6ab39df6d706a0f44d500135c79d45 | 20270102-003119-538aaf | loaded in QASmoke 00032AE7 |
| VR virtual | 4cc2fa128ddee6f9bccd9b055e606773e2732ffd3bdce612d71c51e684d6b386 | 20270102-003629-13f3e1 | New Game transition, loaded in RealmLorkhan 0601A5C6 |

Both scripts used inspect.scene and asserted playerLoaded and cell.editorId.
Both exited normally, returned restored=true with no restore errors,
reported unchanged original saves and closed their notices. After removing
the registrations the original cores matched 214/214 and 237/237 files.

On the earlier SE trial a matching VFS pin did not prevent DevBench from
rewriting its own settings. It added four defaults and wrote CRLF. Recovery
of that file required a separate reservation. The final trials registered
the original digest even when the staged digest matched. Observed SHA-256
prefixes before, during and after the final runs were b049fd9a, 765b5cdc,
b049fd9a on SE and 0bbeeac7, 2cd3667f, 0bbeeac7 on VR. Full hashes were
checked on return. MO2 changed window state and a disabled mod entry in a different VR
profile. After coordinated cleanup the original SE ModOrganizer.ini hash
matched and the added entry was gone. VRIK rewrote its diagnostic log.
The original log was not recovered by Autotest. Bridge confirmed the return
of the main VR deployment with OpenComposite (110 files).

The executor suite ran 2172 tests with three skips. Checkpoint replay,
a lost response, registry receipts, screenshots and hand settings were
exercised offline. The live scope excludes restarts, owned save/load,
physical VR, agent control, and other games or runtime versions.

## Follow-up with protected sources and client-owned results

The smoke runs above predate the new guard and save protocols. They do not
qualify the follow-up builds. On the development branch, 73760f3 moved
source order, DevBench discovery, activation requirements, VFS evidence,
configuration protection and physical save checks into the native contract.
cf77a03 also binds the built-in world reader to the provider reported by
Bridge. The executor suite at that point ran 2,184 tests with three skips.

Generate each scenario with `python development/tools/bridge_scenario.py <se|vr> <script|agent>`.
The test setup uses QASmoke in SE and a new game with Realm of Lorkhan at
index 06 in virtual VR. Pin activated mods, plugins and providers from the
fresh installation. Use the shared Launch Queue and separate runtime folders.
The script needs owned saves enabled and the devbench-files mapping in VR.

The two save tags carry one and two firewood items respectively. The first
load must keep the process, the second must replace it, and the item count
must change at each load. Review both loads at steps 5 and 7 with verify-load
and compare the two VFS receipts with compare-vfs. The agent scenario ends
its scripted part after the initial scene check. Request an observation,
repeat its event ID, choose a follow-up from the observed world, then finish.
Require one execution per event, a normal exit, original save integrity and
restored profiles.

## Restart, save and agent qualification on 2027-01-02

The internal candidate is `8a3b60de46` on `dev/bridge-integration`. Both
packages retain the development baseline label 0.9.0. Identify them by
the digests below. This record grants no publication approval.

| Input | SHA-256 |
| --- | --- |
| Autotest SE/AE, 219 files | `235311a5894da6c829544de7c5aa2c898ec8634935bf5be16700ff1836d1bfc4` |
| Autotest VR, 243 files | `3f9cf99cf54e0e69ca659f202523e900ba242583d8c6f5c1154222d8d78de851` |
| Portable verification kit | `c4323e09709408bc6c8c5f767f2dbb5dc96db6a008a6bda6e1e1f47f49ba8853` |
| MO2 API Bridge 3.0.0 e48c353 | `8fe176915983bb54e46a781566201cb3174e014ecd8bd9b1040b4b7092447b00` |
| Research from that build | `3a649a433ee3fb69440059123534a217330f7c26b7e2a089e3ab60e1c96836f7` |
| DevBench 1.44.0 | `b678d84bafbbe13be97ab7c2d490564ca28bbd41237ada6afea8dc7e4ad36b0f` |

The shared Launch Queue 0.6.0 issued separate reservations for temporary
installation, each game session and cleanup. Both test installations used
separate original dependency archives, a clean Overwrite with the initial
DevBench settings, and an isolated profile per run. Bridge registered
the exact settings and the bundled world observer for the agent.
Autotest requested profile creation and removal through Bridge, retained
the test outputs outside MO2 and verified the game identity on each launch.
No live diagnostic override or substitute provider was used.

| Edition | Mode | Run | Cell | Game PID | VFS entries per launch |
| --- | --- | --- | --- | --- | --- |
| SE/AE 1.7.104.0 | script | `20270102-032330-51c987` | QASmoke | 42184 to 40028 | 5 |
| SE/AE 1.7.104.0 | agent | `20270102-032554-34d36f` | QASmoke | 32776 | 6 |
| VR virtual 1.4.15.0 | script | `20270102-031827-77345c` | RealmLorkhan | 45432 to 28844 | 14 |
| VR virtual 1.4.15.0 | agent | `20270102-032056-a634d3` | RealmLorkhan | 12832 | 15 |

The two load events for each edition led back to the expected cell.
The first load restored one firewood item in the same process. The
restart replaced the process and restored two. The inventory trace was
`1, 2, 1, 2`. For each script, two checkpoints and the final client
receipt matched both ESS/SKSE pairs. After removal of the temporary
profile the portable kit verified both loads from the archived results.
The VFS comparison found the same providers and contents across restart.
For each agent session, replaying the scene event returned the original
command ID and result. A live read of player reference 0x14 showed a
loaded 3D model. The next request returned the third-person
`NPC Root [Root]` node at a later sample in the same world. The VR samples
recorded producer frames 1682 and 1942. SE returned null for both
producer frames. Its sample IDs establish order only.

Earlier attempts exposed a partial save observation, a change to the
header and line endings of the temporary plugins.txt by Skyrim, a
localized SE prompt queried too late during restart, and a host binding
that still used unresolved inputs. Fixes included bounded rereads,
the exact rewrite check in Bridge e48c353, reading the localized prompt
before stopping the source world, and using the resolved host in agent
mode. An interrupted pair preserved for recovery did not count as a pass.

With the original VRIK settings, the first-run message blocked owned
loads in virtual VR. The scenario explicitly selected Close only after
matching the full text, ordered choices and save identity. Both closures
were confirmed. The original VRIK INI stayed untouched. Unknown dialogs
still block the test. A later trial exposed two offline verification defects.
The verifier now requires the appropriate edition's execution module
and checks the version proof added after the dispatch reservation.
The final game trials used rebuilt archives.

The executor suite ran 2,200 tests, the SE suite 188 and the VR suite
399. Of these, 2,784 passed and three Windows symlink tests skipped
because the account could not create symlinks. Hardware VR, other game
versions and game launches under RootDNA or File Watchdog were outside
this matrix. The legacy Python Bridge path remains separate.

All six game processes exited with code 0. All four launch notices closed.
Original saves, profiles, settings, Overwrite, logs and Documents matched
the pre-test copies. The original 0.9.0 cores (214 SE files and 237 VR
files) and native Bridge 358ecf1 were restored. Root Builder 5.1.1 returned
the main Skyrim-Foundation deployment with OpenComposite 5.0.6. The 110
files, three shader cache entries, 101 sources and ten backup files matched.

The local acceptance report records per-dependency archive digests,
installer selections, provider receipts, save sizes and checksums.
Its SHA-256 is `f36498a64c91ece387f62fa954527311ada49fbd2ac945ea96cd34f29e5c2f6d`.
