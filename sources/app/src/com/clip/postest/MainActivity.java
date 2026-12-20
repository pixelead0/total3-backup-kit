package com.clip.postest;

import android.app.Activity;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;

import com.clip.postest.periph.Camera2Controller;
import com.clip.postest.periph.FrontDisplayController;
import com.clip.postest.periph.IccReaderController;
import com.clip.postest.periph.LinkPanel;
import com.clip.postest.periph.MsrReaderController;
import com.clip.postest.periph.NfcReaderController;
import com.clip.postest.periph.PrinterController;
import com.clip.postest.posil.PosLink;
import com.clip.postest.util.Ui;

import java.util.ArrayList;
import java.util.List;

/**
 * Clip Total3 peripheral test app (AOSP GSI, self-contained). One Activity:
 *   top: POSIL link bar (/dev/socket/posrelay status + link actions)
 *   tabs: Display | Camera | Printer | NFC | Chip | Swipe
 * Printer / NFC / Chip / Swipe share one long-lived PosLink connection to the posrelay system relay.
 * Display writes /dev/xcspilcm directly; Camera is plain Camera2.
 */
public class MainActivity extends Activity {

    private FrontDisplayController fd;
    private Camera2Controller cam;
    private PrinterController prn;
    private NfcReaderController nfc;
    private IccReaderController icc;
    private MsrReaderController msr;
    private LinkPanel linkPanel;

    private FrameLayout content;
    private final List<Button> tabButtons = new ArrayList<>();

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);

        // Only standard permissions; peripherals are gated by SELinux + the relay socket, not by
        // com.pos.permission.* (the OEM SDK path is gone).
        requestPermissions(new String[]{
                android.Manifest.permission.CAMERA,
                android.Manifest.permission.WRITE_EXTERNAL_STORAGE
        }, 1);

        PosLink.get().start();

        fd = new FrontDisplayController(this);
        cam = new Camera2Controller(this);
        prn = new PrinterController(this);
        nfc = new NfcReaderController(this);
        icc = new IccReaderController(this);
        msr = new MsrReaderController(this);
        linkPanel = new LinkPanel();

        View pDisplay = fd.createView(this);
        View pCamera = cam.createView(this);
        View pPrinter = prn.createView(this);
        View pNfc = nfc.createView(this);
        View pChip = icc.createView(this);
        View pSwipe = msr.createView(this);

        LinearLayout root = Ui.col(this);
        root.addView(linkPanel.createView(this), new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LinearLayout tabs = Ui.row(this);
        tabs.addView(tabButton("Display", pDisplay));
        tabs.addView(tabButton("Camera", pCamera));
        tabs.addView(tabButton("Printer", pPrinter));
        tabs.addView(tabButton("NFC", pNfc));
        tabs.addView(tabButton("Chip", pChip));
        tabs.addView(tabButton("Swipe", pSwipe));
        root.addView(tabs, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);
        show(pDisplay, tabButtons.get(0));
    }

    private View tabButton(String label, final View panel) {
        final Button[] self = new Button[1];
        Button btn = Ui.small(this, label, v -> show(panel, self[0]));
        self[0] = btn;
        tabButtons.add(btn);
        btn.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        return btn;
    }

    private void show(View panel, Button active) {
        for (Button b : tabButtons) b.setAlpha(b == active ? 1f : 0.6f);
        content.removeAllViews();
        if (panel.getParent() instanceof ViewGroup) ((ViewGroup) panel.getParent()).removeView(panel);
        content.addView(panel, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        super.onRequestPermissionsResult(req, perms, res);
        if (cam != null) cam.onPermissionResult();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (fd != null) fd.destroy();
        if (cam != null) cam.destroy();
        if (prn != null) prn.destroy();
        if (nfc != null) nfc.destroy();
        if (icc != null) icc.destroy();
        if (msr != null) msr.destroy();
        if (linkPanel != null) linkPanel.destroy();
        // configChanges keeps rotation from recreating us; only drop the relay link when really leaving
        if (isFinishing()) PosLink.get().stop();
    }
}
