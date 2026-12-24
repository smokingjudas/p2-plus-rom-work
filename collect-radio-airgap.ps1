[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Serial,
    [string]$OutFile,
    [int]$TimeoutSec = 30,
    [switch]$IncludeLogcat,
    [switch]$UseSu
)

$ErrorActionPreference = 'Stop'
if ($TimeoutSec -lt 1) { throw 'TimeoutSec must be at least 1' }
if (-not (Get-Command adb -ErrorAction SilentlyContinue)) { throw 'adb is not on PATH' }
$adb = 'adb'

function Invoke-Adb {
    param([string[]]$ArgumentList, [int]$Timeout = $TimeoutSec)
    $record = [ordered]@{ adb_args = $ArgumentList; exit_code = $null; output = ''; error = $null; elapsed_s = $null }
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $adb
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($argument in $ArgumentList) { [void]$psi.ArgumentList.Add($argument) }
    try {
        $process = [System.Diagnostics.Process]::Start($psi)
        $outputTask = $process.StandardOutput.ReadToEndAsync()
        $errorTask = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($Timeout * 1000)) {
            $process.Kill($true)
            [void]$process.WaitForExit(2000)
            $record.error = "timeout after ${Timeout}s"
        }
        try { $record.output = $outputTask.Result } catch { $record.error = $_.Exception.Message }
        try {
            $errorOutput = $errorTask.Result
            if ($errorOutput) { $record.error = (($record.error, $errorOutput) | Where-Object { $_ }) -join "`n" }
        } catch { $record.error = $_.Exception.Message }
        $record.exit_code = $process.ExitCode
        $process.Dispose()
    } catch {
        $record.error = $_.Exception.Message
    } finally {
        $stopwatch.Stop()
        $record.elapsed_s = [math]::Round($stopwatch.Elapsed.TotalSeconds, 3)
    }
    return $record
}

$state = Invoke-Adb -ArgumentList @('-s', $Serial, 'get-state') -Timeout 10
if ($state.exit_code -ne 0 -or $state.output.Trim() -ne 'device') { throw "ADB device is not authorized: $Serial" }

function Invoke-AdbShell {
    param([string]$Script, [int]$Timeout = $TimeoutSec)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Script)
    $encoded = [Convert]::ToBase64String($bytes)
    $command = "echo $encoded | base64 -d | sh"
    if ($UseSu) { $command = "echo $encoded | base64 -d | su -c sh" }
    return Invoke-Adb -ArgumentList @('-s', $Serial, 'shell', $command) -Timeout $Timeout
}

$plan = [ordered]@{
    getprop_all = 'getprop'
    ps_tree = 'ps -A -o PID,PPID,USER,NAME'
    service_list = 'service list'
    lshal_all = 'lshal'
    getenforce = 'getenforce'
    lsmod = 'lsmod'
    dumpsys_telephony = 'dumpsys telephony.registry'
    dumpsys_phone = 'dumpsys phone'
    dumpsys_isub = 'dumpsys isub'
    dumpsys_carrier_cfg = 'dumpsys carrier_config'
    pm_packages = 'pm list packages'
    rc_telephony = "grep -r -l -E 'ril|ccci|gsm|volte|ims|radio|modem|mdinit|mux|telephony' /vendor/etc/init /system/etc/init /system_ext/etc/init /odm/etc/init /product/etc/init 2>/dev/null | sort | while IFS= read -r f; do echo \"###FILE### $f\"; cat \"$f\"; echo '###ENDFILE###'; done"
    perm_telephony = "find /vendor/etc/permissions /system/etc/permissions /product/etc/permissions /system_ext/etc/permissions -name '*.xml' 2>/dev/null | grep -iE 'telephony|radio|ims|euicc|sim|nfc' | sort | while IFS= read -r f; do echo \"###FILE### $f\"; cat \"$f\"; echo '###ENDFILE###'; done"
    device_nodes = 'ls -lZ /dev/ccci* /dev/ttyC* /dev/mux* /dev/smd* /dev/modem* 2>/dev/null'
    dmesg_avc = "dmesg 2>/dev/null | grep -i 'avc: denied' | tail -200"
}
if ($IncludeLogcat) { $plan['logcat_filtered'] = "logcat -b all -d -t 3000 2>/dev/null | grep -iE 'ccci|ril|volte|ims|gsm|modem|telephony' | tail -500" }

Write-Host "ADB OK. serial=$Serial su=$UseSu. Collecting $($plan.Count) datasets..."
$results = [ordered]@{}
$index = 0
foreach ($key in $plan.Keys) {
    $index++
    Write-Host ([string]::Format('  [{0,2}/{1}] {2}', $index, $plan.Count, $key))
    $results[$key] = Invoke-AdbShell -Script $plan[$key]
}

$properties = [ordered]@{}
foreach ($line in ($results['getprop_all'].output -split '\r?\n')) {
    if ($line -match '^\[([^\]]+)\]: \[(.*)\]$') { $properties[$matches[1]] = $matches[2] }
}
$telephonyPattern = 'gsm|ril|radio|telephony|ims|volte|sim|euicc|esim|modem|ccci|mux|vendor\.ril|vendor\.gsm'
$telephonyProperties = @(
    $properties.GetEnumerator() | Where-Object { $_.Key -match $telephonyPattern } |
        ForEach-Object { [pscustomobject]@{ key = $_.Key; value = $_.Value } } | Sort-Object key
)
$initServices = [ordered]@{}
foreach ($property in $properties.GetEnumerator()) {
    if ($property.Key -like 'init.svc.*' -and $property.Key -notlike 'init.svc_debug_pid.*') {
        $service = $property.Key.Substring('init.svc.'.Length)
        $initServices[$service] = [ordered]@{ state = $property.Value; pid = $properties["init.svc_debug_pid.$service"] }
    }
}
$processes = @(
    $results['ps_tree'].output -split '\r?\n' | Select-Object -Skip 1 | ForEach-Object {
        $fields = $_.Trim() -split '\s+', 4
        if ($fields.Count -ge 4) { [pscustomobject]@{ pid = $fields[0]; ppid = $fields[1]; user = $fields[2]; name = $fields[3] } }
    } | Where-Object { $_.name -match 'ril|ccci|mdinit|mux|volte|ims|modem|telephony|radio|gsm|vtservice' }
)
$snapshot = [ordered]@{
    collected_at = (Get-Date).ToString('o')
    host = $env:COMPUTERNAME
    powershell = $PSVersionTable.PSVersion.ToString()
    adb_serial = $Serial
    adb_su_used = [bool]$UseSu
    parsed = [ordered]@{
        properties_total = $properties.Count
        properties_telephony = $telephonyProperties
        init_services = $initServices
        processes_telephony = $processes
    }
    raw = $results
}
if (-not $OutFile) { $OutFile = Join-Path (Get-Location).Path "radio-airgap-snapshot-$(Get-Date -Format 'yyyyMMdd-HHmmss').json" }
$OutFile = [System.IO.Path]::GetFullPath($OutFile)
[System.IO.File]::WriteAllText($OutFile, ($snapshot | ConvertTo-Json -Depth 100), [System.Text.UTF8Encoding]::new($false))
Write-Host "Saved: $OutFile"
