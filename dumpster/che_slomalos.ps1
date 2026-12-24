#Requires -Version 7.0
<#
.SYNOPSIS
    Pulls Android crash artifacts (tombstones, DropBox, ANR, panic logs)
    from a rooted device into a structured local directory.

.DESCRIPTION
    Output layout:
        <OutputRoot>/<serial>/<UTC-timestamp>/
            manifest.json
            metadata/        getprop, id, uname, ls /data, df
            data/            mirrors /data (extracted from on-device tar)
            logcat.txt       only with -IncludeLogcat
            crashdump.tar    only with -KeepTar
#>
[CmdletBinding()]
param(
    [string]   $Adb        = 'adb',
    [string]   $OutputRoot = (Join-Path (Get-Location) 'android-crash-dump'),
    [string[]] $Paths = @(
       '/proc/last_kmsg',                # Kernel log (older devices)
        '/sys/fs/pstore',                 # Kernel & pmsg logs (modern devices)
        '/data/misc/recovery',            # Rotated last_log & last_kmsg
        '/data/misc/logd'                 # Persistent logd files (some OEMs)
        '/data/tombstones',
        '/data/misc/tombstones',
        '/data/system/dropbox',
        '/data/anr',
        '/data/misc/anr',
        '/data/dontpanic',
        '/data/logs',
        '/data/vendor/logs',
        '/data/kernelpanics',
        '/data/panicreports',
        '/data/vendor/dropbox'
    ),
    [switch] $IncludeLogcat,
    [switch] $KeepTar
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- helpers

function Invoke-AdbShell {
    param([Parameter(Mandatory)][string]$Command)
    $out = & $Adb shell "$Command" 2>&1
    [pscustomobject]@{
        ExitCode = $LASTEXITCODE
        Output   = ($out | Out-String)
    }
}

function Invoke-RootShell {
    param(
        [Parameter(Mandatory)][string]$Command,
        [Parameter(Mandatory)][string]$RootMode
    )
    if ($RootMode -eq 'su') {
        # Device sh runs:  su -c "tar -cf /tmp/x.tar -C / data/tombstones ..."
        # All our commands avoid " $ ` \, so double-quote wrapping is safe.
        $Command = 'su -c "' + $Command + '"'
    }
    Invoke-AdbShell -Command $Command
}

function Resolve-RootMode {
    $uid = (Invoke-AdbShell -Command 'id -u').Output.Trim()
    if ($uid -eq '0') { return 'shell' }
    $uid2 = (Invoke-AdbShell -Command 'su -c "id -u"').Output.Trim()
    if ($uid2 -eq '0') { return 'su' }
    throw 'adb shell is not root and `su` is unavailable. Try `adb root` first.'
}

# ---------------------------------------------------------------- preflight

$adbVersion = (& $Adb version 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $adbVersion) {
    throw "adb not found or failed to run: '$Adb'"
}

$serial = (& $Adb get-serialno 2>$null | Out-String).Trim()
if (-not $serial -or $serial -eq 'unknown') {
    throw 'No adb device connected (check `adb devices`).'
}

$rootMode = Resolve-RootMode
Write-Host "Device: $serial   root via: $rootMode"

# ---------------------------------------------------------------- output dirs

$ts      = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH-mm-ss-fffZ')
$runDir  = Join-Path $OutputRoot (Join-Path $serial $ts)
$metaDir = Join-Path $runDir 'metadata'
$dataDir = Join-Path $runDir 'data'
New-Item -ItemType Directory -Force -Path $metaDir, $dataDir | Out-Null

# ---------------------------------------------------------------- probe paths

$probe = 'for d in ' + ($Paths -join ' ') + '; do [ -d "$d" ] && echo "$d"; done'
$existing = (Invoke-RootShell -Command $probe -RootMode $rootMode).Output `
    -split "`r?`n" | Where-Object { $_ } | ForEach-Object { $_.Trim() }

if (-not $existing) {
    Write-Warning 'No crash directories found on the device.'
}

# ---------------------------------------------------------------- metadata

$metaCommands = [ordered]@{
    'getprop.txt' = 'getprop'
    'id.txt'      = 'id'
    'uname.txt'   = 'uname -a'
    'ls-data.txt' = 'ls -la /data'
    'df.txt'      = 'df -h /data /data/local/tmp'
    'build.txt'   = 'getprop ro.build.fingerprint'
}
foreach ($kv in $metaCommands.GetEnumerator()) {
    $res = Invoke-RootShell -Command $kv.Value -RootMode $rootMode
    Set-Content -Path (Join-Path $metaDir $kv.Key) -Value $res.Output -Encoding utf8
}

# ---------------------------------------------------------------- bulk pull

$tarExe  = Get-Command tar -ErrorAction SilentlyContinue
$tarUsed = $false

if ($existing -and $tarExe) {
    $relPaths = $existing | ForEach-Object { $_.TrimStart('/') }
    $tarPath  = "/data/local/tmp/crashdump-$ts.tar"
    $tarCmd   = "tar -cf $tarPath -C / $($relPaths -join ' ')"

    $res = Invoke-RootShell -Command $tarCmd -RootMode $rootMode
    if ($res.ExitCode -eq 0) {
        $localTar = Join-Path $runDir 'crashdump.tar'
        & $Adb pull $tarPath $localTar | Out-Null
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $localTar)) {
            & $tarExe.Source -xf $localTar -C $runDir
            if ($LASTEXITCODE -eq 0) {
                $tarUsed = $true
                if (-not $KeepTar) { Remove-Item -LiteralPath $localTar -Force }
            }
        }
        Invoke-RootShell -Command "rm -f $tarPath" -RootMode $rootMode | Out-Null
    } else {
        Write-Warning "On-device tar failed: $($res.Output.Trim())"
    }
}

# ---------------------------------------------------------------- fallback

if ($existing -and -not $tarUsed) {
    Write-Host 'Falling back to per-file adb pull...'
    $findCmd = "find $($existing -join ' ') -type f 2>/dev/null"
    $files = (Invoke-RootShell -Command $findCmd -RootMode $rootMode).Output `
        -split "`r?`n" | Where-Object { $_ } | ForEach-Object { $_.Trim() }

    foreach ($f in $files) {
        $rel  = ($f.TrimStart('/')) -replace '/', [IO.Path]::DirectorySeparatorChar
        $dest = Join-Path $dataDir $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
        & $Adb pull $f $dest 2>&1 | Out-Null
    }
}

# ---------------------------------------------------------------- logcat (opt)

if ($IncludeLogcat) {
    $log = Invoke-AdbShell -Command 'logcat -b all -d -v threadtime'
    if ($log.Output.Length -lt 16) {
        $log = Invoke-AdbShell -Command 'logcat -d -v threadtime'
    }
    Set-Content -Path (Join-Path $runDir 'logcat.txt') `
        -Value $log.Output -Encoding utf8
}

# ---------------------------------------------------------------- manifest

$fileCount = 0
if (Test-Path -LiteralPath $dataDir) {
    $fileCount = @(
        Get-ChildItem -LiteralPath $dataDir -Recurse -File -ErrorAction SilentlyContinue
    ).Count
}

[ordered]@{
    serial         = $serial
    timestamp_utc  = $ts
    adb_version    = ($adbVersion -split "`r?`n")[0]
    root_mode      = $rootMode
    paths_found    = @($existing)
    paths_missing  = @($Paths | Where-Object { $_ -notin $existing })
    tar_used       = $tarUsed
    include_logcat = [bool]$IncludeLogcat
    file_count     = $fileCount
} | ConvertTo-Json -Depth 5 |
    Set-Content -Path (Join-Path $runDir 'manifest.json') -Encoding utf8

Write-Host "Done. Artifacts in: $runDir"