#requires -Version 7.3
# Independent offline checks. Only the verified Queue binary is invoked,
# and only in version and check-config modes. The game DLLs are never loaded.
param(
    [Parameter(Mandatory)] [string] $Packages,
    [switch] $QueueOnly,
    [string] $SeBuild,
    [string] $VrBuild,
    [Parameter(Mandatory)] [string] $QueueBuild,
    [Parameter(Mandatory)] [string] $Scratch
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-PackageCondition ([bool]$Condition, [string]$Reason) {
    if (-not $Condition) { throw $Reason }
}
function Get-PackageHash ([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Test-PackageCommands ($Root) {
    $schema = Get-Content -LiteralPath (Join-Path $Root 'actions.schema.json') -Raw
    $guide = Get-Content -LiteralPath (Join-Path $Root 'START-HERE.md') -Raw
    $examples = [regex]::Matches($guide,'(?s)```json\s*(\{.*?\})\s*```')
    Assert-PackageCondition ($examples.Count -eq 4) 'Expected four JSON command examples'
    foreach ($entry in $examples) {
        Assert-PackageCondition (Test-Json -Json $entry.Groups[1].Value -Schema $schema) 'Invalid documented request'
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
        Assert-PackageCondition (-not (Test-Json -Json $invalid -Schema $schema -ErrorAction SilentlyContinue)) 'Accepted an invalid request'
    }
    return Get-PackageHash (Join-Path $Root 'actions.schema.json')
}

$report = Get-Content -LiteralPath (Join-Path $Packages 'build.json') -Raw | ConvertFrom-Json -AsHashtable
$sums = Get-Content -LiteralPath (Join-Path $Packages 'SHA256SUMS.txt')
$parent = (Resolve-Path -LiteralPath $Scratch).Path
$folder = Join-Path $parent ('native-package-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $folder
$summary = [ordered]@{}
try {
    $targets = [ordered]@{se=$SeBuild; vr=$VrBuild; queue=$QueueBuild}
    $names = @{se='Skyrim-Autotest-SE-AE-0.10.0.zip'; vr='Skyrim-Autotest-VR-0.10.0.zip'; queue='Skyrim-Launch-Queue-0.8.0.zip'}
    if ($QueueOnly) {
        $targets = [ordered]@{queue=$QueueBuild}
    } else {
        Assert-PackageCondition ($SeBuild -and $VrBuild) 'Provide both game builds or use -QueueOnly'
    }
    Assert-PackageCondition ($report.packages.Count -eq $targets.Count -and @($sums).Count -eq $targets.Count) 'Unexpected packages'
    $schemas = @()
    foreach ($part in $targets.Keys) {
        $name = $names[$part]
        $zip = Join-Path $Packages $name
        $hash = Get-PackageHash $zip
        $info = $report.packages[$name]
        Assert-PackageCondition ($sums -ccontains "$hash  $name" -and $info.sha256 -ceq $hash) 'ZIP hash differs'
        $dest = Join-Path $folder $part
        Expand-Archive -LiteralPath $zip -DestinationPath $dest
        $queue = $part -eq 'queue'
        $root = if ($queue) { $dest } else { Join-Path $dest 'SKSE/SkyrimAutotest' }
        $index = Get-Content -LiteralPath (Join-Path $root 'native-manifest.json') -Raw | ConvertFrom-Json -AsHashtable
        $files = @(Get-ChildItem -LiteralPath $dest -Recurse -File -Force)
        $utf8 = [Text.UTF8Encoding]::new($false, $true)
        foreach ($doc in $files.Where({ $_.Extension -eq '.md' })) {
            $body = $utf8.GetString([IO.File]::ReadAllBytes($doc.FullName))
            Assert-PackageCondition (!$body.Contains([char]0xfffd)) "Invalid text in $($doc.Name)"
        }
        $expected = if ($queue) { '0.8.0' } else { '0.10.0' }
        Assert-PackageCondition ($index.component -ceq $part -and $index.version -ceq $expected) 'Wrong package identity'
        Assert-PackageCondition ($index.schema -ceq 'autotest-native-package/1' -and $index.queueVersion -ceq '0.8.0' -and $index.queueProtocol -ceq 'launch-queue/1') 'Incorrect Queue requirements'
        if (!$queue) {
            Assert-PackageCondition ($index.actionsProtocol -ceq 'autotest-actions/1' -and $index.bridgeVersion -ceq '3.0.0' -and $index.devBenchReference -ceq '1.46.0') 'Incorrect game adapter requirements'
        }
        $guide = Get-Content -LiteralPath (Join-Path $root 'START-HERE.md') -Raw
        Assert-PackageCondition ($guide.Contains($expected) -and !$guide.Contains('private native preview') -and !$guide.Contains('Private development build')) 'Outdated startup instructions'
        Assert-PackageCondition ($files.Count -eq $info.fileCount -and $index.files.Count + 1 -eq $files.Count) 'Unexpected file count'
        foreach ($relative in $index.files.Keys) {
            Assert-PackageCondition ((Get-PackageHash (Join-Path $dest $relative)) -ceq $index.files[$relative]) "Changed archive entry $relative"
        }
        $forbidden = @($files | Where-Object Extension -in '.py','.pyw','.pyc','.bat','.cmd','.ps1','.pdb','.log','.sqlite3')
        Assert-PackageCondition ($forbidden.Count -eq 0) 'Developer files in package'
        $images = @($files | Where-Object Extension -in '.exe','.dll')
        $count = if ($part -eq 'vr') {2} else {1}
        Assert-PackageCondition ($images.Count -eq $count) 'Unexpected binary in archive'
        $program = if ($queue) { 'SkyrimLaunchQueue.exe' } else { 'SKSE/Plugins/SkyrimWorldObserver.dll' }
        $binary = Join-Path $dest $program
        $fileName = Split-Path $binary -Leaf
        $source = Join-Path $targets[$part] "Release/$fileName"
        Assert-PackageCondition ((Get-PackageHash $binary) -ceq (Get-PackageHash $source)) 'Wrong local build'
        $version = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($binary)
        Assert-PackageCondition ($version.ProductVersion -ceq $expected -and $version.FileVersion -ceq $expected) 'Version mismatch'
        if ($queue) {
            $data = & $binary version | ConvertFrom-Json
            Assert-PackageCondition ($LASTEXITCODE -eq 0 -and $data.version -ceq $expected -and $data.protocol -ceq 'launch-queue/1') 'Queue protocol'
            $data = & $binary check-config (Join-Path $dest 'targets.example.json') | ConvertFrom-Json
            Assert-PackageCondition ($LASTEXITCODE -eq 0 -and $data.targets -eq 3) 'Invalid targets example'
        } else {
            $schemas += Test-PackageCommands $root
            if ($part -eq 'vr') {
                Assert-PackageCondition ($index.files.Contains('SKSE/SkyrimAutotest/driver-protocol.md')) 'Missing virtual input protocol'
                $driver = Join-Path $root 'skyrim_autotest/virtual-vr/bin/win64/driver_null.dll'
                Assert-PackageCondition ((Get-PackageHash $driver) -ceq '111b19e74d370f23945316fc650b06f1e60d77252001b0a084b2e3bf7d0d6201') 'Wrong VR driver'
            }
        }
        $summary[$part] = @{version=$expected; files=$files.Count; sha256=$hash; binarySha256=Get-PackageHash $binary}
    }
    if (!$QueueOnly) {
        Assert-PackageCondition ($schemas.Count -eq 2 -and $schemas[0] -ceq $schemas[1]) 'Inconsistent command schemas'
        $summary.schemaSha256 = $schemas[0]
    }
    $summary | ConvertTo-Json -Depth 4
} finally {
    $resolved = (Resolve-Path -LiteralPath $folder).Path
    if ((Split-Path $resolved -Parent) -ceq $parent -and (Split-Path $resolved -Leaf) -cmatch '^native-package-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
