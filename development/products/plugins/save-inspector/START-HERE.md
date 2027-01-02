# Skyrim Autotest Save Inspector 0.1.0

Which SKSE plugin accounts for the extra bytes in a save? Compare two completed
co-saves and look at the largest positive change in each plugin's total bytes.
The tool runs locally on Windows x64 and needs no game, SKSE installation,
mod manager, Autotest core or Python. Extract it to a tools folder outside Data.

## First comparison

1. Wait for saving to finish. Keep the original .ess and .skse pair together.
   Copy the .skse files from two saves into the tools folder and name the copies
   before.skse and after.skse. The tool only reads the copies you name.
2. Open PowerShell in that folder. Run the following commands.

```powershell
$report = .\AutotestSaveInspector.exe compare .\before.skse .\after.skse | ConvertFrom-Json
if (!$report.ok) {
    $report | Format-List
    throw "Comparison failed"
}
$report.delta.plugins | Sort-Object totalBytes -Descending |
    Format-Table serializationIdHex, status, records, payloadBytes, headerBytes, totalBytes
```

For example, 100 new records containing 80 bytes each in an existing block
add 8,000 payload bytes and 1,200 header bytes. The total change is 9,200.
A new plugin block adds another 12 bytes. A negative change means fewer bytes.

To see record types and versions for one plugin, substitute its serialization ID.

```powershell
($report.delta.plugins | Where-Object serializationIdHex -eq '0x444C5743').groups |
    Format-Table typeHex, version, status, records, payloadBytes, totalBytes
```

To inspect one copy or save the full JSON to a **new report file**, use

```powershell
.\AutotestSaveInspector.exe inspect .\after.skse
.\AutotestSaveInspector.exe compare .\before.skse .\after.skse | Out-File -Encoding utf8 .\comparison.json -NoClobber
```

## Interpreting the report

* Each command returns one JSON object on stdout, schema autotest-cosave/1.
  Exit 0 means success. Exit 2 means failure. Check ok before using any numbers.
  A parse error identifies the affected input and a zero-based byte offset.
  An access error can mean the game is still writing the file.
* Inspect returns file. Compare returns before, after and delta (after minus before).
  Each full inventory includes a SHA-256, the raw SKSE and runtime version words,
  and the byte totals. File headers use 20 bytes. Each block and each record
  has its own 12-byte header. Each group aggregates one record type and version.
  IDs are unsigned numbers with exact hexadecimal labels, including ID zero.
  The same ID in multiple blocks is combined, retaining the block count.
* Delta includes only changed counts or byte sizes. Status grew or shrank refers
  to the total including headers. Inspect payloadBytes for data alone.
  sameStructure compares group counts, sizes and block counts. Different payloads
  can have the same size. sameBytes compares whole-file SHA-256 values.
* A serialization ID is assigned by the plugin author. It is independent of the
  plugin's position in the load order. A record can contain many actors or none.
  An increase alone cannot establish a leak. Compare repeated saves with no
  changes first, then repeat the same route with a single mod change.
* This tool reads SKSE co-save format 1. It leaves .ess contents and mod-specific
  payloads uninterpreted. It does not repair, rewrite, clean or upload anything.
  Truncation, invalid sizes and trailing bytes fail the whole command. To bound
  report memory, more than 65,536 distinct plugin and record-group rows return
  tooManyGroups. A single large record is read in 64 KiB buffers.
* Share just the relevant report lines when asking for help. There is no need to
  post a private save or its location. Delete the extracted folder to uninstall.
