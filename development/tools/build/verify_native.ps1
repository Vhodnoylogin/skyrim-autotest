#requires -Version 7.3
# Independent offline checks. Only the verified Queue binary is invoked,
# and only in version and check-config modes. The game DLLs are never loaded.
param(
    [Parameter(Mandatory)] [string] $Packages,
    [Parameter(Mandatory)] [string] $SeBuild,
    [Parameter(Mandatory)] [string] $VrBuild,
    [Parameter(Mandatory)] [string] $QueueBuild,
    [Parameter(Mandatory)] [string] $Scratch
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-PreviewCondition ([bool]$Condition, [string]$Reason) {
    if (-not $Condition) { throw $Reason }
}
function Get-PreviewHash ([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Test-PreviewCommands ($Root) {
    $schema = Get-Content -LiteralPath (Join-Path $Root 'actions.schema.json') -Raw
    $guide = Get-Content -LiteralPath (Join-Path $Root 'START-HERE.md') -Raw
    $examples = [regex]::Matches($guide,'(?s)```json\s*(\{.*?\})\s*```')
    Assert-PreviewCondition ($examples.Count -eq 4) 'Expected four JSON command examples'
    foreach ($entry in $examples) {
        Assert-PreviewCondition (Test-Json -Json $entry.Groups[1].Value -Schema $schema) 'Invalid documented request'
    }
    $one = ConvertFrom-Json $examples[2].Groups[1].Value -AsHashtable
    $one.steps += $one.steps[0]
    $tests = @(
        ($one | ConvertTo-Json -Depth 12 -Compress)
        '{"protocol":"autotest-actions/1","operation":"catalog","id":"noise"}'
        '{"protocol":"autotest-actions/1","operation":"agent","steps":[]}'
        '{"protocol":"autotest-actions/1","operation":"receipt","session":"s","run":"r","id":"i","generation":2}'
        '{"protocol":"autotest-actions/1","operation":"script","session":"s","run":"r","id":"i","generation":2,"steps":[{"action":"unknown","args":{}}]}'
        '{"protocol":"autotest-actions/1","operation":"script","session":"s","run":"r","id":"i","generation":2,"steps":[{"action":"inventory.add","args":{"item":"0xF","quantity":101}}]}'
    )
    foreach ($invalid in $tests) {
        Assert-PreviewCondition (-not (Test-Json -Json $invalid -Schema $schema -ErrorAction SilentlyContinue)) 'Accepted an invalid request'
    }
    return Get-PreviewHash (Join-Path $Root 'actions.schema.json')
}

$report = Get-Content -LiteralPath (Join-Path $Packages 'build.json') -Raw | ConvertFrom-Json -AsHashtable
$sums = Get-Content -LiteralPath (Join-Path $Packages 'SHA256SUMS.txt')
$parent = (Resolve-Path -LiteralPath $Scratch).Path
$folder = Join-Path $parent ('native-preview-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $folder
$summary = [ordered]@{}
try {
    $targets = [ordered]@{se=$SeBuild; vr=$VrBuild; queue=$QueueBuild}
    $names = @{se='Skyrim-Autotest-SE-AE-0.10.0.zip'; vr='Skyrim-Autotest-VR-0.10.0.zip'; queue='Skyrim-Launch-Queue-0.7.0.zip'}
    Assert-PreviewCondition ($report.packages.Count -eq 3 -and $sums.Count -eq 3) 'Expected three packages'
    $schemas = @()
    foreach ($part in $targets.Keys) {
        $name = $names[$part]
        $zip = Join-Path $Packages $name
        $hash = Get-PreviewHash $zip
        $info = $report.packages[$name]
        Assert-PreviewCondition ($sums -ccontains "$hash  $name" -and $info.sha256 -ceq $hash) 'ZIP hash differs'
        $dest = Join-Path $folder $part
        Expand-Archive -LiteralPath $zip -DestinationPath $dest
        $queue = $part -eq 'queue'
        $root = if ($queue) { $dest } else { Join-Path $dest 'SKSE/SkyrimAutotest' }
        $index = Get-Content -LiteralPath (Join-Path $root 'native-manifest.json') -Raw | ConvertFrom-Json -AsHashtable
        $files = @(Get-ChildItem -LiteralPath $dest -Recurse -File -Force)
        $expected = if ($queue) { '0.7.0' } else { '0.10.0' }
        Assert-PreviewCondition ($index.component -ceq $part -and $index.version -ceq $expected -and !$index.gameQualified) 'Incorrect preview status'
        Assert-PreviewCondition ($files.Count -eq $info.fileCount -and $index.files.Count + 1 -eq $files.Count) 'Unexpected file count'
        foreach ($relative in $index.files.Keys) {
            Assert-PreviewCondition ((Get-PreviewHash (Join-Path $dest $relative)) -ceq $index.files[$relative]) "Changed archive entry $relative"
        }
        $forbidden = @($files | Where-Object Extension -in '.py','.pyw','.pyc','.bat','.cmd','.ps1','.pdb','.log','.sqlite3')
        Assert-PreviewCondition ($forbidden.Count -eq 0) 'Developer files in preview'
        $images = @($files | Where-Object Extension -in '.exe','.dll')
        $count = if ($part -eq 'vr') {2} else {1}
        Assert-PreviewCondition ($images.Count -eq $count) 'Unexpected binary in archive'
        $program = if ($queue) { 'SkyrimLaunchQueue.exe' } else { 'SKSE/Plugins/SkyrimWorldObserver.dll' }
        $binary = Join-Path $dest $program
        $fileName = Split-Path $binary -Leaf
        $source = Join-Path $targets[$part] "Release/$fileName"
        Assert-PreviewCondition ((Get-PreviewHash $binary) -ceq (Get-PreviewHash $source)) 'Wrong local build'
        $version = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($binary)
        Assert-PreviewCondition ($version.ProductVersion -ceq $expected -and $version.FileVersion -ceq $expected) 'Version mismatch'
        if ($queue) {
            $data = & $binary version | ConvertFrom-Json
            Assert-PreviewCondition ($LASTEXITCODE -eq 0 -and $data.version -ceq $expected -and $data.protocol -ceq 'launch-queue/1') 'Queue protocol'
            $data = & $binary check-config (Join-Path $dest 'targets.example.json') | ConvertFrom-Json
            Assert-PreviewCondition ($LASTEXITCODE -eq 0 -and $data.targets -eq 3) 'Invalid targets example'
        } else {
            $schemas += Test-PreviewCommands $root
            if ($part -eq 'vr') {
                $driver = Join-Path $root 'skyrim_autotest/virtual-vr/bin/win64/driver_null.dll'
                Assert-PreviewCondition ((Get-PreviewHash $driver) -ceq '111b19e74d370f23945316fc650b06f1e60d77252001b0a084b2e3bf7d0d6201') 'Wrong VR driver'
            }
        }
        $summary[$part] = @{version=$expected; files=$files.Count; sha256=$hash; binarySha256=Get-PreviewHash $binary}
    }
    Assert-PreviewCondition ($schemas.Count -eq 2 -and $schemas[0] -ceq $schemas[1]) 'Inconsistent command schemas'
    $summary.schemaSha256 = $schemas[0]
    $summary | ConvertTo-Json -Depth 4
} finally {
    $resolved = (Resolve-Path -LiteralPath $folder).Path
    if ((Split-Path $resolved -Parent) -ceq $parent -and (Split-Path $resolved -Leaf) -cmatch '^native-preview-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
