#!/usr/bin/env pwsh
#requires -Version 7.0
<#
.SYNOPSIS
    Capture an Android device's radio/telephony/modem/IMS/RIL state into ONE JSON file.

.DESCRIPTION
    Uses ADB to gather everything needed to reconstruct the launch-daemon hierarchy for
    the phone/modem stack, and to design a lower-level air-gap.

    Sections collected (parsed + raw):
      - All system properties, plus a telephony-filtered view
      - init.svc.* service states + PIDs
      - Process tree (PID, PPID, USER, NAME)
      - Binder service list (service list)
      - HAL service list (lshal)
      - init RC files that mention radio/ril/gsm/volte/ims/ccci/modem (with ###FILE### markers)
      - VINTF manifest XMLs
      - Permission XMLs (telephony/radio/ims/euicc/nfc)
      - Package list, telephony-filtered view
      - dumpsys telephony.registry / phone / isub / carrier_config / bluetooth_manager
      - dumpsys connectivity (active default network)
      - dumpsys audio telephony lines
      - Kernel modules (lsmod)
      - Device nodes (/dev/ccci*, ttyC*, mux*, smd*, modem*)
      - Vendor hw bin/lib listings matching radio patterns
      - build.prop files, telephony-relevant lines
      - SELinux AVC denials
      - Optionally: filtered logcat

.PARAMETER OutFile
    Output JSON path. Default: radio-airgap-snapshot-<timestamp>.json in current dir.

.PARAMETER TimeoutSec
    Per-command timeout, seconds. Default 30. Use 60+ on slow devices.

.PARAMETER IncludeLogcat
    Also capture a filtered logcat snapshot.

.PARAMETER NoSu
    Skip su wrapping (device unrooted, or su misbehaving).

.EXAMPLE
    pwsh -File .\collect-radio-airgap.ps1
    pwsh -File .\collect-radio-airgap.ps1 -IncludeLogcat -TimeoutSec 60
#>

[CmdletBinding()]
param(
    [string]$OutFile,
    [int]$TimeoutSec = 30,
    [switch]$IncludeLogcat,
    [switch]$NoSu
)

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'

if (-not (Get-Command adb -ErrorAction SilentlyContinue)) {
    Write-Error "adb.exe not found on PATH."
    exit 1
}

$devicesOut = (& adb devices 2>&1 | Out-String)
if ($devicesOut -notmatch '(?m)^\S+\s+device\b') {
    Write-Error "No authorized ADB device. Current state:`n$devicesOut"
    exit 1
}

$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
if (-not $OutFile) {
    $OutFile = Join-Path (Get-Location).Path "radio-airgap-snapshot-$timestamp.json"
} else {
    $OutFile = [System.IO.Path]::GetFullPath($OutFile)
}

# ---------------------------------------------------------------------------
# adb helpers
# ---------------------------------------------------------------------------

function Invoke-Adb {
    param(
        [Parameter(Mandatory)][string[]]$ArgList,
        [int]$Timeout = $TimeoutSec
    )
    $rec = [ordered]@{
        adb_args  = $ArgList
        exit_code = $null
        output    = ''
        error     = $null
        elapsed_s = $null
    }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = 'adb'
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError  = $true
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow  = $true
        foreach ($a in $ArgList) { [void]$psi.ArgumentList.Add($a) }

        $p = [System.Diagnostics.Process]::Start($psi)
        $outTask = $p.StandardOutput.ReadToEndAsync()
        $errTask = $p.StandardError.ReadToEndAsync()

        if (-not $p.WaitForExit($Timeout * 1000)) {
            try { $p.Kill($true) } catch {}
            $rec.error = "timeout after ${Timeout}s"
            [void]$p.WaitForExit(2000)
        }

        try { $rec.output = $outTask.Result } catch { $rec.output = '' }
        try {
            $e = $errTask.Result
            if ($e) { $rec.error = (($rec.error, $e) | Where-Object { $_ }) -join "`n" }
        } catch {}

        $rec.exit_code = $p.ExitCode
        $p.Dispose()
    } catch {
        $rec.error = $_.Exception.Message
    } finally {
        $sw.Stop()
        $rec.elapsed_s = [math]::Round($sw.Elapsed.TotalSeconds, 3)
    }
    return $rec
}

# Detect su once (KernelSU)
$useSu = $false
if (-not $NoSu) {
    $suTest = Invoke-Adb -ArgList @('shell', 'su -c id') -Timeout 5
    if ($suTest.output -match 'uid=0') { $useSu = $true }
}

function Invoke-AdbShell {
    param(
        [Parameter(Mandatory)][string]$Script,
        [int]$Timeout = $TimeoutSec
    )
    # If the whole script has no shell metacharacters, pass directly.
    if ($Script -match '^[a-zA-Z0-9_./-]+$') {
        return Invoke-Adb -ArgList @('shell', $Script) -Timeout $Timeout
    }
    # Otherwise base64-pipe it: avoids all Windows quoting issues and su wrapping.
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Script))
    if ($useSu) {
        $cmd = "echo $b64 | base64 -d | su -c sh"
    } else {
        $cmd = "echo $b64 | base64 -d | sh"
    }
    return Invoke-Adb -ArgList @('shell', $cmd) -Timeout $Timeout
}

# ---------------------------------------------------------------------------
# Command plan (all multi-line scripts)
# ---------------------------------------------------------------------------

$plan = [ordered]@{}

$plan['uname']              = 'uname -a'
$plan['getprop_all']        = 'getprop'
$plan['ps_tree']            = 'ps -A -o PID,PPID,USER,NAME'
$plan['ps_tree_selinux']    = 'ps -A -Z'
$plan['service_list']       = 'service list'
$plan['lshal_all']          = 'lshal'
$plan['lshal_radio_hal']    = 'lshal --types=android.hardware.radio 2>/dev/null; echo "---TELEPHONY---"; lshal --types=android.hardware.telephony 2>/dev/null'
$plan['getenforce']         = 'getenforce