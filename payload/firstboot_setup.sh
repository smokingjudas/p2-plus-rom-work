#!/system/bin/sh
FLAG="/data/local/tmp/.firstboot_done_v1"
[ -f "$FLAG" ] && exit 0

i=0
while [ "$i" -lt 60 ]; do
    settings get global device_provisioned >/dev/null 2>&1 && break
    sleep 2
    i=$((i + 1))
done

settings put secure secure_frp_mode 0 2>/dev/null || true
settings put global secure_frp_mode 0 2>/dev/null || true
settings put global device_provisioned 1 2>/dev/null || true
settings put secure user_setup_complete 1 2>/dev/null || true
settings put global user_setup_complete 1 2>/dev/null || true
settings put secure do_setup_complete 1 2>/dev/null || true
settings put secure setup_skipped 1 2>/dev/null || true
settings put secure onboarding_finish 1 2>/dev/null || true
settings put global do_setup_complete 1 2>/dev/null || true
settings put global setup_skipped 1 2>/dev/null || true
settings put global onboarding_finish 1 2>/dev/null || true
settings put secure user_setup_personalization_state 10 2>/dev/null || true
settings put system system_locales ru-RU,en-US 2>/dev/null || true
cmd locale set-locales ru-RU,en-US 2>/dev/null || true
setprop persist.sys.locale ru-RU 2>/dev/null || true
setprop persist.sys.timezone Europe/Moscow 2>/dev/null || true
service call alarm 3 s16 "Europe/Moscow" >/dev/null 2>&1 || true
settings put global auto_time_zone 0 2>/dev/null || true
setprop persist.sys.timezone_confidence 100 2>/dev/null || true
settings put global window_animation_scale 0.5 2>/dev/null || true
settings put global transition_animation_scale 0.5 2>/dev/null || true
settings put global animator_duration_scale 0.5 2>/dev/null || true

for p in \
    com.android.chrome com.google.android.apps.messaging \
    com.google.android.contacts com.google.android.dialer \
    com.google.android.googlequicksearchbox com.google.android.inputmethod.latin \
    com.google.android.adservices.api com.google.android.ondevicepersonalization.services \
    com.google.android.federatedcompute com.google.android.sdksandbox \
    com.google.android.gms com.google.android.gsf com.android.vending
do
    pm disable-user --user 0 "$p" 2>/dev/null || true
done

ime enable dev.patrickgold.florisboard/.FlorisImeService 2>/dev/null || true
ime set dev.patrickgold.florisboard/.FlorisImeService 2>/dev/null || true

for home in \
    app.lawnchair/.LawnchairLauncher \
    app.lawnchair/.lawnchair.LawnchairLauncher \
    com.android.launcher3/.Launcher3 \
    com.android.launcher3/.Launcher
do
    cmd package set-home-activity "$home" 2>/dev/null && break
done

cmd role add-role-holder --user 0 android.app.role.HOME app.lawnchair 2>/dev/null || true
cmd role add-role-holder --user 0 android.app.role.DIALER org.fossify.phone 2>/dev/null || true
cmd role add-role-holder --user 0 android.app.role.SMS org.fossify.messages 2>/dev/null || true
cmd role add-role-holder --user 0 android.app.role.BROWSER org.cromite.cromite 2>/dev/null || true

for pkg in \
    org.fossify.phone org.fossify.contacts org.fossify.messages \
    org.fossify.gallery org.fossify.filemanager \
    dev.patrickgold.florisboard org.cromite.cromite
do
    cmd appops set "$pkg" RUN_IN_BACKGROUND allow 2>/dev/null || true
    cmd appops set "$pkg" RUN_ANY_IN_BACKGROUND allow 2>/dev/null || true
done

echo done > "$FLAG"
chmod 0644 "$FLAG"
exit 0
