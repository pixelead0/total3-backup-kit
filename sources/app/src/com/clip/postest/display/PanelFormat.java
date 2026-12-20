package com.clip.postest.display;

/**
 * Front customer panel (ST77921 behind /dev/xcspilcm) formats, pure Java (host-tested).
 *
 * Frame: 172 x 378 portrait (mounted landscape, the app rotates 270 deg), 130032 bytes written in ONE
 * write(). Pixel = standard RGB565 ((r&F8)<<8 | (g&FC)<<3 | b>>3) in BIG-endian byte order (verified on
 * the panel in June 2026, frontdisplay_research/doom: "standard RGB565 then byte-swapped"). Writing
 * little-endian turns red into blue, green into red and blue into green; white/black hide the bug.
 *
 * Control nodes: /sys/class/sublcm/screen_on ("0"/"1", reads "1") and /sys/class/sublcm/brightness
 * (0..100, reads e.g. "100 MAX:100"). Values are written as plain ASCII without newline, exactly like
 * the verified June code (sysfs_write(path, "1") / "100"). /sys/class/sublcm/rgb is never touched.
 */
public final class PanelFormat {
    private PanelFormat() {}

    public static final int PW = 172, PH = 378;          // panel native (portrait)
    public static final int LW = PH, LH = PW;            // landscape drawing space (378 x 172)
    public static final int FRAME_BYTES = PW * PH * 2;   // 130032
    public static final int BRIGHTNESS_MAX = 100;

    /** Standard RGB565 value of an ARGB pixel (alpha ignored). */
    public static int rgb565(int argb) {
        int r = (argb >> 16) & 0xff, g = (argb >> 8) & 0xff, b = argb & 0xff;
        return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3);
    }

    /** Packs a full PW x PH ARGB frame into the panel's big-endian RGB565 byte stream. */
    public static byte[] packFrame(int[] argb) {
        if (argb.length != PW * PH) throw new IllegalArgumentException("frame must be " + PW + "x" + PH + " pixels, got " + argb.length);
        byte[] buf = new byte[FRAME_BYTES];
        for (int i = 0; i < argb.length; i++) {
            int v = rgb565(argb[i]);
            buf[2 * i] = (byte) (v >>> 8);       // high byte first (big-endian)
            buf[2 * i + 1] = (byte) v;
        }
        return buf;
    }

    /** Two panel bytes for one colour (for tests / diagnostics). */
    public static byte[] pixelBytes(int argb) {
        int v = rgb565(argb);
        return new byte[]{(byte) (v >>> 8), (byte) v};
    }

    // ------------------------------------------------------------------ sysfs control

    public static String screenOnValue(boolean on) { return on ? "1" : "0"; }

    /** Brightness 0..100 as plain decimal text (clamped). */
    public static String brightnessValue(int level) {
        return Integer.toString(Math.max(0, Math.min(BRIGHTNESS_MAX, level)));
    }

    /** Parses the brightness node ("100 MAX:100" or "100"); returns {level, max}, -1 where unknown. */
    public static int[] parseBrightness(String s) {
        int[] r = {-1, -1};
        if (s == null) return r;
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("^\\s*(\\d+)").matcher(s);
        if (m.find()) r[0] = Integer.parseInt(m.group(1));
        java.util.regex.Matcher mx = java.util.regex.Pattern.compile("MAX\\s*:\\s*(\\d+)").matcher(s);
        if (mx.find()) r[1] = Integer.parseInt(mx.group(1));
        return r;
    }

    /** Human explanation of a failed sysfs/dev open or write (exception message from libcore). */
    public static String explainIoError(String msg) {
        String m = msg == null ? "" : msg;
        if (m.contains("EACCES") || m.contains("Permission denied"))
            return "permission denied (EACCES): this app's domain (pos_client_app) needs DAC write + an SELinux label "
                    + "it may write - an image-side change, not an app bug";
        if (m.contains("EPERM")) return "operation not permitted (EPERM): SELinux/capability denial";
        if (m.contains("ENOENT") || m.contains("No such file")) return "node not present (ENOENT): driver not loaded on this image?";
        if (m.contains("EINVAL") || m.contains("Invalid argument")) return "driver rejected the value (EINVAL)";
        if (m.contains("EROFS")) return "read-only file system (EROFS)";
        return "I/O error: " + m;
    }
}
