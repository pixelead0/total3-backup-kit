#!/system/bin/sh
# /system/etc/clip_ui_workarounds.sh -- run by /system/etc/init/clip_ui_workarounds.rc (uid shell,
# u:r:shell:s0) after boot_completed. Interim SurfaceFlinger crash mitigation: animation scales -> 0.
# Remove with clip_ui_workarounds.rc once the SurfaceFlinger root fix lands.
for k in window_animation_scale transition_animation_scale animator_duration_scale; do
    cur=$(settings get global "$k" 2>/dev/null)
    case "$cur" in
        0|0.0) ;;
        *) settings put global "$k" 0 || log -p e -t clip_ui_workarounds "settings put global $k 0 failed" ;;
    esac
done
log -p i -t clip_ui_workarounds "animation scales: window=$(settings get global window_animation_scale) transition=$(settings get global transition_animation_scale) animator=$(settings get global animator_duration_scale)"
