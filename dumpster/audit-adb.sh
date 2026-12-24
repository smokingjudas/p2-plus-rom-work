#!/system/bin/sh
O=/data/local/tmp/audit
rm -rf $O; mkdir -p $O/pkg $O/appops

getprop                         > $O/getprop.txt
getenforce                      > $O/selinux.txt
for ns in system secure global; do settings list $ns > $O/settings_$ns.txt; done

pm list packages -f -U -u --show-versioncode > $O/pkgs_all.txt
pm list packages -s -f   > $O/pkgs_system.txt
pm list packages -3 -f   > $O/pkgs_user.txt
pm list packages -d      > $O/pkgs_disabled.txt
pm list packages -i      > $O/pkgs_installer.txt
pm list permissions -g -f > $O/perms_defined.txt
pm list features         > $O/features.txt
pm list libraries        > $O/libraries.txt
cmd overlay list         > $O/overlays.txt 2>&1

# Каталоги прошивки
for d in /system/app /system/priv-app /system_ext/app /system_ext/priv-app \
         /product/app /product/priv-app /vendor/app /vendor/priv-app /odm/app /odm/priv-app; do
  echo "== $d"; ls -l $d 2>/dev/null
done > $O/dirs_apk.txt

# Роли, умолчания, привилегии
dumpsys role                         > $O/roles.txt 2>&1
cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME > $O/home.txt 2>&1
cp -r /system/etc/permissions /product/etc/permissions $O/ 2>/dev/null
ls -l /system/etc/default-permissions /product/etc/default-permissions /product/etc/sysconfig /system/etc/sysconfig 2>/dev/null > $O/sysconfig_ls.txt

# Службы init и процессы
getprop | grep 'init.svc' > $O/init_svc.txt
ps -A -Z                 > $O/ps.txt
cat /vendor/etc/init/*.rc /system/etc/init/*.rc 2>/dev/null > $O/init_rc.txt
ss -tunap 2>/dev/null || netstat -tunap > $O/net.txt

# По каждому пакету: права, активности, сервисы, appops
for p in $(pm list packages -u | cut -d: -f2); do
  dumpsys package $p > $O/pkg/$p.txt 2>&1
  cmd appops get $p  > $O/appops/$p.txt 2>&1
done

dumpsys activity services  > $O/running_services.txt 2>&1
dumpsys jobscheduler       > $O/jobs.txt 2>&1
dumpsys location           > $O/location.txt 2>&1
dumpsys notification       > $O/notif.txt 2>&1
dumpsys netstats           > $O/netstats.txt 2>&1
dumpsys device_config      > $O/device_config.txt 2>&1
dumpsys deviceidle whitelist > $O/doze_wl.txt 2>&1
echo done
