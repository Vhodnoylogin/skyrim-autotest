# Distribution snapshot verification

Original bytes from Skyrim Modding Journal commit 86429109a2cf0f90bdb57077c290d083ad23fb6b
under projects/skyrim-modding/knowledge/ with the same relative names.
The product implementation was 7fd4c0c4e4f008cb74e10cd9443e67e6c346285d.
See [the graph fragment](../../graph/sa-package-w4.json) for traceability.
Paths and hashes in historical records describe the tree at that revision.

The proofs file contains Lean terms for the accompanying model, not a standalone
Lean module. The two SMT expressions use the assumptions in functional/sa-package-w4.json.
The negative control omits the cache check. The proof covers inclusion flags only.
Read counts and byte equivalence are historical measurements on fixed inputs.
