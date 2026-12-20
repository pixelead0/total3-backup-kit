package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;

import com.clip.postest.display.PanelFormat;
import com.clip.postest.util.Bg;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Ui;

import java.io.BufferedReader;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Front (customer) sub-display, AOSP variant: writes the panel node DIRECTLY (no OEM ComponentService).
 * Panel = ST77921, native 172x378 portrait, physically mounted landscape (rot 270). We draw landscape
 * content, rotate -90 into the 172x378 buffer, pack BIG-endian RGB565 (PanelFormat, verified in June 2026)
 * and write all 130032 bytes in one write(). Every drawing path (solid, text, RGB test) goes through
 * {@link #writePanel}.
 *
 * Power / backlight: /sys/class/sublcm/screen_on ("0"/"1") and /sys/class/sublcm/brightness (0..100),
 * plain ASCII without newline; each write is read back. Never touches /sys/class/sublcm/rgb.
 * Needs SELinux/DAC for pos_client_app on /dev/xcspilcm and the two sysfs nodes (image side).
 */
public class FrontDisplayController {
    private static final String TAG = "FDCtl";
    private static final String NODE = "/dev/xcspilcm";
    private static final String BRIGHTNESS = "/sys/class/sublcm/brightness";
    private static final String SCREEN_ON = "/sys/class/sublcm/screen_on";
    private static final int PW = PanelFormat.PW, PH = PanelFormat.PH;
    private static final int LW = PanelFormat.LW, LH = PanelFormat.LH;

    private final Activity act;
    private LogView log;
    private TextView summary;
    private SeekBar bright;

    public FrontDisplayController(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        LinearLayout root = Ui.col(ctx);
        root.addView(Ui.label(ctx, "FRONT DISPLAY  -  direct " + NODE + " (RGB565 big-endian, 270 deg)"));

        root.addView(Ui.weighted(ctx,
                Ui.button(ctx, "Red", v -> showSolid(Color.RED, "red")),
                Ui.button(ctx, "Green", v -> showSolid(Color.GREEN, "green")),
                Ui.button(ctx, "Blue", v -> showSolid(Color.BLUE, "blue")),
                Ui.button(ctx, "Clear", v -> showSolid(Color.BLACK, "black"))));
        root.addView(Ui.weighted(ctx,
                Ui.button(ctx, "Show Text", v -> showText("CLIP TOTAL3")),
                Ui.button(ctx, "RGB test", v -> showRgbTest()),
                Ui.button(ctx, "White", v -> showSolid(Color.WHITE, "white"))));
        root.addView(Ui.weighted(ctx,
                Ui.button(ctx, "Power Off", v -> setScreenOn(false)),
                Ui.button(ctx, "Power On", v -> setScreenOn(true)),
                Ui.button(ctx, "Read status", v -> Bg.run(this::readStatus))));

        root.addView(Ui.label(ctx, "Backlight brightness (0-" + PanelFormat.BRIGHTNESS_MAX + ")"));
        bright = new SeekBar(ctx);
        bright.setMax(PanelFormat.BRIGHTNESS_MAX);
        bright.setProgress(80);
        bright.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean u) {}
            @Override public void onStartTrackingTouch(SeekBar s) {}
            @Override public void onStopTrackingTouch(SeekBar s) { setBrightness(s.getProgress()); }
        });
        root.addView(bright);

        summary = Ui.summary(ctx);
        summary.setText("screen_on: ?   brightness: ?   (Read status)");
        root.addView(summary);

        log = new LogView(ctx, TAG);
        Ui.addLog(root, ctx, log);
        Bg.run(this::readStatus);          // initialise the slider from the node if readable
        return root;
    }

    // ------------------------------------------------------------------ drawing

    private interface Draw { void draw(Canvas c); }

    private void showSolid(int color, String name) {
        Bg.run(() -> {
            Bitmap panel = Bitmap.createBitmap(PW, PH, Bitmap.Config.ARGB_8888);
            panel.eraseColor(color);
            byte[] px = PanelFormat.pixelBytes(color);
            writePanel(panel, "solid " + name + " (panel bytes " + String.format("%02X %02X", px[0] & 0xff, px[1] & 0xff) + ")");
        });
    }

    private void showText(String text) {
        Bg.run(() -> render(c -> {
            c.drawColor(Color.BLACK);
            Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
            p.setColor(Color.WHITE);
            p.setTextSize(44f);
            p.setTextAlign(Paint.Align.CENTER);
            c.drawText(text, LW / 2f, LH / 2f + 16, p);
        }, "text(" + text + ")"));
    }

    /** Landscape test pattern: R | G | B bars, labelled, plus a white strip - checks colour order + rotation. */
    private void showRgbTest() {
        Bg.run(() -> render(c -> {
            int[] cols = {Color.RED, Color.GREEN, Color.BLUE};
            String[] names = {"R", "G", "B"};
            float w = LW / 3f, barH = LH - 30;
            Paint f = new Paint();
            Paint t = new Paint(Paint.ANTI_ALIAS_FLAG);
            t.setTextSize(48f);
            t.setTextAlign(Paint.Align.CENTER);
            t.setColor(Color.WHITE);
            for (int i = 0; i < 3; i++) {
                f.setColor(cols[i]);
                c.drawRect(i * w, 0, (i + 1) * w, barH, f);
                c.drawText(names[i], i * w + w / 2f, barH / 2f + 16, t);
            }
            f.setColor(Color.WHITE);
            c.drawRect(0, barH, LW, LH, f);
            t.setColor(Color.BLACK);
            t.setTextSize(22f);
            c.drawText("RGB TEST  R | G | B", LW / 2f, LH - 8, t);
        }, "RGB test (left->right: red, green, blue; white strip at the bottom)"));
    }

    /** Draw into the landscape space, rotate into the panel buffer, write. */
    private void render(Draw d, String label) {
        Bitmap panel = Bitmap.createBitmap(PW, PH, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(panel);
        c.save();
        c.translate(0, PH);   // rotate landscape (378x172) -> portrait (172x378)
        c.rotate(-90);
        d.draw(c);
        c.restore();
        writePanel(panel, label);
    }

    /** The ONLY path to the panel: big-endian RGB565, one 130032-byte write(). */
    private void writePanel(Bitmap panel, String label) {
        try {
            int[] px = new int[PW * PH];
            panel.getPixels(px, 0, PW, 0, 0, PW, PH);
            panel.recycle();
            byte[] buf = PanelFormat.packFrame(px);
            try (OutputStream o = new FileOutputStream(NODE)) {
                o.write(buf);   // single write() - a split write paints garbage
                o.flush();
            }
            log.log(label + " -> ok (" + buf.length + " bytes)");
        } catch (Throwable t) {
            log.log(label + " FAILED: " + PanelFormat.explainIoError(t.getMessage()) + "  [" + t + "]");
        }
    }

    // ------------------------------------------------------------------ power / backlight

    private void setScreenOn(boolean on) {
        Bg.run(() -> writeSysfs(SCREEN_ON, PanelFormat.screenOnValue(on), on ? "power on" : "power off"));
    }

    private void setBrightness(int level) {
        Bg.run(() -> writeSysfs(BRIGHTNESS, PanelFormat.brightnessValue(level), "brightness"));
    }

    /** Writes plain ASCII (no newline, as the verified June code), then reads the node back. */
    private void writeSysfs(String path, String val, String what) {
        try (OutputStream o = new FileOutputStream(path)) {
            o.write(val.getBytes(StandardCharsets.US_ASCII));
            o.flush();
        } catch (Throwable t) {
            String why = PanelFormat.explainIoError(t.getMessage());
            log.log(what + ": write '" + val + "' to " + path + " FAILED - " + why + "  [" + t + "]");
            setSummary(what + " FAILED: " + why);
            return;
        }
        String back = readNode(path);
        log.log(what + ": " + path + " <- '" + val + "' ok; reads back " + back);
        readStatus();
    }

    private void readStatus() {
        String on = readNode(SCREEN_ON);
        String br = readNode(BRIGHTNESS);
        int[] b = PanelFormat.parseBrightness(br.startsWith("'") ? br.substring(1, br.length() - 1) : null);
        setSummary("screen_on: " + on + "\nbrightness: " + br + (b[1] > 0 ? "  (max " + b[1] + ")" : ""));
        if (b[0] >= 0) Bg.post(() -> { if (bright != null) bright.setProgress(Math.min(PanelFormat.BRIGHTNESS_MAX, b[0])); });
    }

    /** Returns the node content quoted, or "(unreadable: reason)". */
    private static String readNode(String path) {
        try (BufferedReader r = new BufferedReader(new FileReader(path))) {
            String s = r.readLine();
            return "'" + (s == null ? "" : s.trim()) + "'";
        } catch (Throwable t) {
            return "(unreadable: " + PanelFormat.explainIoError(t.getMessage()) + ")";
        }
    }

    private void setSummary(String s) { Bg.post(() -> { if (summary != null) summary.setText(s); }); }

    public void destroy() {}
}
