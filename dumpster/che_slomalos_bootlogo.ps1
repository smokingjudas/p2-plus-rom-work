$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$out   = Join-Path (Get-Location) "boot_diag_$stamp"
New-Item -ItemType Directory -Path $out -Force | Out-Null

$remoteCmd = @'
echo "=== PROPS ==="
for p in init.svc.bootanim sys.boot_completed dev.bootcomplete sys.webview.provider_name ro.crypto.state ro.build.type; do
  printf "%s=%s\n" "$p" "$(getprop "$p" 2>/dev/null)"
done
getprop | grep -iE "boot|zygote|system_server|webview|package|apex|vold|sf" | sort

echo "=== RUNNING SVCS ==="
getprop | grep "^\[init\.svc\." | sort

echo "=== TOP / LOAD ==="
uptime
ps -A | grep -E "system_server|zygote|surfaceflinger|webview|installd|bootanim|restore_preloads|apply_foss"
'@

adb shell $remoteCmd *>&1 | Out-File -FilePath (Join-Path $out "state.txt") -Encoding utf8
adb logcat -d -v threadtime *>&1 | Out-File -FilePath (Join-Path $out "logcat_full.txt") -Encoding utf8

$pattern = 'FATAL|AndroidRuntime|PackageManager|privapp|installer|role|webview|dexopt|artd|SELinux|avc: denied|SystemServer|WATCHDOG|ANR|abort|CRASH'
$focusedPath = Join-Path $out "errors_focused.txt"
Select-String -Path (Join-Path $out "logcat_full.txt") -Pattern $pattern -CaseSensitive:$false |
  ForEach-Object { $_.Line } |
  Out-File -FilePath $focusedPath -Encoding utf8

try { adb pull /data/system/dropbox (Join-Path $out "dropbox") *>&1 | Out-Null } catch {}
try { adb pull /data/tombstones (Join-Path $out "tombstones") *>&1 | Out-Null } catch {}

Write-Host "Saved to $out"
Select-String -Path $focusedPath -Pattern 'PackageManager|privapp|installer|WebView|FATAL EXCEPTION|WATCHDOG|init\.svc\.bootanim' -CaseSensitive:$false |
  Select-Object -Last 80 |
  ForEach-Object { $_.Line }