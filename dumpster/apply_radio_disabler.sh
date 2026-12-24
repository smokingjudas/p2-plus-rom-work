#!/usr/bin/env bash
# apply_radio_disabler.sh
# Bake the radio_disabler changes into an extracted vendor/ image.
#
# Usage:  ./apply_radio_disabler.sh [path-to-vendor-dir]
# Default: ./vendor
#
# Tested against: Android 9+, Unisoc/MTK vendor trees.

set -euo pipefail

VENDOR_DIR="${1:-./vendor}"
if [[ ! -d "$VENDOR_DIR" ]]; then
    echo "error: not a directory: $VENDOR_DIR" >&2
    echo "usage: $0 [path-to-extracted-vendor]" >&2
    exit 1
fi
VENDOR_DIR="$(cd "$VENDOR_DIR" && pwd)"
echo "==> patching $VENDOR_DIR"
echo

# ---------------------------------------------------------------- 1. props
# Vendor-side props go in vendor/build.prop.
# System-side props belong in system/build.prop (see reminder at end).
# ro.boot.product.hardware.sku=wifionly belongs in the boot cmdline.
VENDOR_PROPS=(
  "ro.vendor.radio.hasmodem=no"
  "ro.vendor.mtk_lte_support=0"
  "ro.vendor.mtk_c2k_support=0"
  "persist.vendor.radio.disabled=1"
  "persist.vendor.radio.mtk_ps2_rat="
  "persist.vendor.radio.mtk_ps3_rat="
  "persist.vendor.mtk_sim_switch_policy=0"
)

BP="$VENDOR_DIR/build.prop"
[[ -f "$BP" ]] || { echo "==> creating $BP"; : > "$BP"; }
for p in "${VENDOR_PROPS[@]}"; do
  key="${p%%=*}"
  key_re="$(printf '%s' "$key" | sed 's/\./\\./g')"
  sed -i "/^${key_re}=/d" "$BP"        # remove any previous line
  echo "$p" >> "$BP"                   # append
done
echo "==> props: $BP ($(grep -c '^' "$BP") lines)"

# ---------------------------------------------------------------- 2. rc: add 'disabled'
shopt -s nullglob
RC_FILES=("$VENDOR_DIR"/etc/init/*.rc "$VENDOR_DIR"/etc/init/hw/*.rc)
if [[ ${#RC_FILES[@]} -eq 0 ]]; then
  echo "==> warning: no rc files under $VENDOR_DIR/etc/init"
fi

RADIO_RE='rild|ril-daemon|ccci|gsm0710|mtkfusion|volte|radio'

for f in "${RC_FILES[@]}"; do
  [[ -f "$f" ]] || continue
  tmp="$(mktemp)"
  awk -v radio_re="$RADIO_RE" '
    BEGIN { block=""; radio=0; disabled=0 }
    function flush() {
      if (block != "") {
        if (radio && !disabled) printf "%s    disabled\n", block
        else                     printf "%s", block
      }
      block=""; radio=0; disabled=0
    }
    /^service[[:space:]]/ {
      flush()
      if ($0 ~ radio_re) radio=1
      block = $0 "\n"
      next
    }
    block != "" && /^[[:space:]]*disabled([[:space:]]|$)/ {
      disabled=1; block = block $0 "\n"; next
    }
    block != "" && /^[[:space:]]+/ {
      block = block $0 "\n"; next
    }
    { flush(); print }
    END { flush() }
  ' "$f" > "$tmp"
  if ! diff -q "$f" "$tmp" >/dev/null; then
    echo "==> rc patched: $f"
    cp "$tmp" "$f"
  fi
  rm -f "$tmp"
done

# ---------------------------------------------------------------- 3. modules.load
for ml in "$VENDOR_DIR"/etc/modules.load "$VENDOR_DIR"/lib/modules/modules.load; do
  [[ -f "$ml" ]] || continue
  [[ -f "${ml}.orig" ]] || cp "$ml" "${ml}.orig"
  sed -i -E '/^(ccci|dpmaif|ccmni|mddp|md_cooling_all|mtk_md_power_throttling)/d' "$ml"
  echo "==> modules.load cleaned: $ml"
done

# ---------------------------------------------------------------- 4. safety net
INIT_DIR="$VENDOR_DIR/etc/init"
SCRIPT_DIR="$VENDOR_DIR/etc/radio_disabler"
mkdir -p "$INIT_DIR" "$SCRIPT_DIR"

cat > "$SCRIPT_DIR/disable_radio.sh" <<'EOF'
#!/system/bin/sh
# One-shot kill at boot complete. Should be a no-op if rc + modules.load
# were patched correctly; kept as a safety net.
for p in ccci_mdinit ccci_rpcd gsm0710muxd mtkfusionrild \
         volte_md_status volte_imsm_93 volte_stack volte_ua volte_imcb \
         com.android.phone; do
    killall -9 "$p" 2>/dev/null
done
setprop persist.vendor.radio.disabled 1
pm disable-user --user 0 com.android.phone 2>/dev/null
exit 0
EOF
chmod 0755 "$SCRIPT_DIR/disable_radio.sh"

cat > "$INIT_DIR/radio_disabler.rc" <<'EOF'
service radio_disabler /system/bin/sh /vendor/etc/radio_disabler/disable_radio.sh
    class core
    user root
    group root system
    oneshot
    disabled

on property:sys.boot_completed=1
    start radio_disabler
EOF
echo "==> safety net: $INIT_DIR/radio_disabler.rc + $SCRIPT_DIR/disable_radio.sh"

# ---------------------------------------------------------------- 5. urild dummy
URILD="$VENDOR_DIR/bin/hw/urild"
if [[ -f "$URILD" && ! -f "${URILD}.orig" ]]; then
  cp "$URILD" "${URILD}.orig"
  cat > "$URILD" <<'EOF'
#!/system/bin/sh
while true; do sleep 86400; done
EOF
  chmod 0755 "$URILD"
  echo "==> replaced $URILD (orig kept as .orig)"
fi

# ---------------------------------------------------------------- done
echo
echo "==> done"
echo
echo "Reminders:"
echo "  * system-side props -> system/build.prop:"
echo "      ro.radio.noril=1  ro.carrier=wifi-only  ro.telephony.default_network=0"
echo "      keyguard.no_require_sim=true  ro.radio.nocheck=1"
echo "      persist.radio.noril=1  persist.sys.radio.nocheck=1"
echo "      telephony.lteOnCdmaDevice=0"
echo "  * ro.boot.product.hardware.sku=wifionly -> boot cmdline"
echo "  * persist.* won't take effect if /data/property already has them; wipe /data"
echo "  * SELinux may block 'pm disable-user' from init; harmless if it fails"
echo "  * after this, repack the vendor image (mkfs.erofs / img2simg / etc.)"