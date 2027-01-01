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
restored profiles. Keep the live checks open until both editions pass.
