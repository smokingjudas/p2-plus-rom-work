#Requires -Version 7.0
<#
.SYNOPSIS
    Walk a directory tree, concatenate every file into a single data.txt
    in the parent directory with full-path headers.

.DESCRIPTION
    Text files are copied byte-for-byte (no re-encoding).
    Binary files are dumped in hexdump -C format.
    Binary detection: presence of a NUL byte in the first 8 KiB
    (same heuristic file(1) uses on its first pass).

.PARAMETER Source
    Directory to walk. Defaults to the current directory.

.PARAMETER OutFile
    Output file. Defaults to ..\data.txt (parent of current directory).

.PARAMETER HexTool
    auto     - use busybox hexdump if found on PATH, else internal dump
    internal - built-in hexdump -C style (default, no dependencies)
    busybox  - force busybox hexdump (fails if not found)
    hexdump  - force GNU/BSD hexdump (fails if not found)

.PARAMETER MaxBinaryBytes
    Truncate hexdump at N bytes per file (0 = no limit).
#>
[CmdletBinding()]
param(
    [string]   $Source         = '.',
    [string]   $OutFile        = (Join-Path '..' 'data.txt'),
    [int]      $SampleBytes    = 8192,
    [long]     $MaxBinaryBytes = 0,
    [ValidateSet('auto','internal','busybox','hexdump')]
    [string]   $HexTool        = 'auto'
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- resolve paths

if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
    throw "Source directory not found: $Source"
}
$sourceDir = (Resolve-Path -LiteralPath $Source).Path
$outPath   = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutFile)
$outDir    = Split-Path -Parent $outPath
if ($outDir -and -not (Test-Path -LiteralPath $outDir)) {
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
}

# ---------------------------------------------------------------- pick hex tool

$hexExe  = $null
$hexArgs = $null

function Resolve-HexTool {
    param([string]$Mode, [string]$Probe)
    $try = {
        param([string]$name, [string[]]$args)
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { return $null }
        & $cmd.Source @args $Probe *> $null
        if ($LASTEXITCODE -eq 0) { return @{ Exe = $cmd.Source; Args = $args } }
        return $null
    }
    $probePath = $PSCommandPath
    if (-not $probePath -or -not (Test-Path -LiteralPath $probePath)) {
        $probePath = $Probe
    }

    switch ($Mode) {
        'internal' { return $null }
        'busybox'  { $r = & $try 'busybox' @('hexdump','-C'); if ($r) { return $r } else { throw 'busybox not found on PATH' } }
        'hexdump'  { $r = & $try 'hexdump' @('-C');           if ($r) { return $r } else { throw 'hexdump not found on PATH' } }
        'auto'     {
            $r = & $try 'busybox' @('hexdump','-C')
            if ($r) { return $r }
            $r = & $try 'hexdump' @('-C')
            if ($r) { return $r }
            return $null
        }
    }
}

$resolved = Resolve-HexTool -Mode $HexTool -Probe $sourceDir
if ($resolved) {
    $hexExe  = $resolved.Exe
    $hexArgs = $resolved.Args
    Write-Host "Hex tool: $hexExe $($hexArgs -join ' ')"
} else {
    Write-Host 'Hex tool: internal (hexdump -C format)'
}

# ---------------------------------------------------------------- enumerate

$files = @(
    Get-ChildItem -LiteralPath $sourceDir -File -Recurse -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -ne $outPath } |
        Sort-Object FullName
)
if ($files.Count -eq 0) {
    Write-Warning "No files under $sourceDir"
    return
}

# ---------------------------------------------------------------- streaming helpers

$utf8 = [System.Text.UTF8Encoding]::new($false)
$fs   = [System.IO.File]::Create($outPath)

function Write-Text {
    param([string]$Text)
    $b = $utf8.GetBytes($Text)
    $fs.Write($b, 0, $b.Length)
}
function Write-Line { param([string]$Text) Write-Text ($Text + "`n") }

function Test-Binary {
    param([string]$Path)
    $s = [System.IO.File]::OpenRead($Path)
    try {
        $buf = [byte[]]::new($SampleBytes)
        $n   = $s.Read($buf, 0, $SampleBytes)
        for ($i = 0; $i -lt $n; $i++) {
            if ($buf[$i] -eq 0) { return $true }
        }
        return $false
    } finally { $s.Dispose() }
}

function Write-HexDump-Internal {
    param([string]$Path)
    $s = [System.IO.File]::OpenRead($Path)
    try {
        $buf    = [byte[]]::new(16)
        $offset = [long]0
        $total  = [long]0
        while (($n = $s.Read($buf, 0, 16)) -gt 0) {
            if ($MaxBinaryBytes -gt 0 -and ($total + $n) -gt $MaxBinaryBytes) {
                $n = [int]($MaxBinaryBytes - $total)
            }
            $slice = if ($n -eq 16) { $buf } else { $buf[0..($n - 1)] }
            $hex   = ($slice | ForEach-Object { $_.ToString('x2') }) -join ' '
            $ascii = -join ($slice | ForEach-Object {
                if ($_ -ge 0x20 -and $_ -lt 0x7f) { [char]$_ } else { '.' }
            })
            # 0x00000000  00 11 22 ...                     |ascii...|
            Write-Line ('{0:x8}  {1,-47}  |{2}|' -f $offset, $hex, $ascii)
            $offset += $n
            $total  += $n
            if ($MaxBinaryBytes -gt 0 -and $total -ge $MaxBinaryBytes) {
                Write-Line "... truncated at $MaxBinaryBytes bytes ..."
                break
            }
        }
    } finally { $s.Dispose() }
}

function Write-HexDump-External {
    param([string]$Path)
    $out = & $hexExe @($hexArgs + $Path) 2>&1
    foreach ($line in $out) { Write-Line ([string]$line) }
}

function Write-Binary {
    param([string]$Path)
    if ($hexExe) { Write-HexDump-External -Path $Path }
    else         { Write-HexDump-Internal -Path $Path }
}

# ---------------------------------------------------------------- main loop

try {
    Write-Line '===== COLLECTION HEADER ====='
    Write-Line "Source:    $sourceDir"
    Write-Line "Timestamp: $((Get-Date).ToString('o'))"
    Write-Line "Files:     $($files.Count)"
    Write-Line "HexTool:   $(if ($hexExe) { "$hexExe $($hexArgs -join ' ')" } else { 'internal' })"
    Write-Line ''
    Write-Line ''

    $i = 0
    foreach ($f in $files) {
        $i++
        $rel = [System.IO.Path]::GetRelativePath($sourceDir, $f.FullName)
        Write-Host ("[{0,4}/{1}] {2}" -f $i, $files.Count, $rel)

        if ($f.Length -eq 0) {
            Write-Line "===== EMPTY: $rel ====="
            Write-Line ''
            continue
        }

        if (Test-Binary -Path $f.FullName) {
            Write-Line "===== BIN: $rel ($($f.Length) bytes) ====="
            Write-Binary -Path $f.FullName
        } else {
            Write-Line "===== TXT: $rel ($($f.Length) bytes) ====="
            $s = [System.IO.File]::OpenRead($f.FullName)
            try { $s.CopyTo($fs) } finally { $s.Dispose() }
        }
        Write-Line ''
        Write-Line ''
    }
} finally {
    $fs.Dispose()
}

Write-Host ''
Write-Host "Done. Wrote $($files.Count) files to $outPath"
