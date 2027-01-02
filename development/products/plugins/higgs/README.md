# HIGGS event observer for Skyrim VR

This optional test plugin reads the public HIGGS 001 API and Skyrim events.
It has no dependency on Body Slots, VRIF, a particular inventory mod or PLANCK.
It registers callbacks once per process and issues no grab, equip or input commands.
It is separate from the two Skyrim Autotest cores.

## Status

This source is kept for the HIGGS integration. The previous Python builder
and scenario runner were retired. Consult the [earlier SDK contract](../../../docs/history/plugin-api.md)
for the original callback layout. A new release needs native adapter tests.

## Sample an interaction

Reuse the generated scenario's test-extension step with a different name
at each checkpoint. For one specific base form, use this request.

```json
{"targetFormId":20,"selection":{"baseFormId":256733}}
```

Send a baseline sample before moving either hand. Read again after grab,
movement and release. Start a new baseline after loading a save. With
`refFormId` the result also describes a particular world reference. A
failed lookup is inconclusive. No lookup proves that a world reference
still owns an item in the inventory.

- Use `result.lifecycleEpoch` and `result.producerFrame` for the sample.
  Require a nonzero frame, `result.higgs.coherent` and an unchanged epoch.
  An event carries its own engine frame and monotonic timestamp. These
  are callback observations, not physics substeps or GPU draw IDs.
- Both physical hands report `holding`, `held` and `identityKnown`.
  Compare the reference form, handle and base form as a tuple. A newly
  spawned item can legitimately have a new identity.
- The journal retains 64 events. `lastSeq` starts at zero for each epoch.
  Optional `afterSeq` is exclusive. Reject a cursor from another epoch,
  an uncovered cursor, invalid events or `complete=false`. `overflow`
  counts displaced events. Callbacks before the first sample are outside
  the observation window.
- `grabbed` and `dropped` identify a physical hand. `containerChanged`
  reports transfers involving the player when `containerEvents` is true.
  An event with `identityKnown=false` cannot identify a particular
  instance. The observer never infers a container event from a drop.
- Require `inventoryStatus=available` before using `count` or
  `countByBase` (decimal form ID keys). A base count is not an observed
  stack size in a hand. Match an exact transfer before claiming instance
  custody. Keep the result inconclusive when there is only a count delta.
  Equipment fields contain base IDs or zero for an empty slot.

A consumer mod owns its fixture layout, slot assignments and verdicts.
Check normal game exit and restoration separately from scenario assertions.
