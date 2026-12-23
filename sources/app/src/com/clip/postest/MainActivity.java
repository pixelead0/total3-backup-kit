package com.clip.postest;

import android.app.Activity;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.periph.Camera2Controller;
import com.clip.postest.periph.FrontDisplayController;
import com.clip.postest.periph.IccReaderController;
import com.clip.postest.periph.LinkPanel;
import com.clip.postest.periph.MsrReaderController;
import com.clip.postest.periph.NfcReaderController;
import com.clip.postest.periph.PrinterController;
import com.clip.postest.posil.PosLink;
import com.clip.postest.ui.GuidedTest;
import com.clip.postest.ui.HomeScreen;
import com.clip.postest.ui.Step;
import com.clip.postest.util.I18n;
import com.clip.postest.util.Results;
import com.clip.postest.util.Theme;
import com.clip.postest.util.Ui;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Clip Total3 peripheral test app (AOSP GSI, self-contained). One Activity:
 *   top: POSIL link card (/dev/socket/posrelay status; Tools expands the link actions)
 *   bottom nav: Home | Guided test | Display | Camera | Printer | NFC | Chip | Swipe
 * Printer / NFC / Chip / Swipe share one long-lived PosLink connection to the posrelay system relay.
 * Display writes /dev/xcspilcm directly; Camera is plain Camera2.
 */
public class MainActivity extends Activity {

    private static final String[] TOOL_KEYS = {"display", "camera", "printer", "nfc", "chip", "swipe"};

    private FrontDisplayController fd;
    private Camera2Controller cam;
    private PrinterController prn;
    private NfcReaderController nfc;
    private IccReaderController icc;
    private MsrReaderController msr;
    private LinkPanel linkPanel;
    private HomeScreen home;
    private GuidedTest guided;

    private FrameLayout content;
    private final Map<String, View> panels = new LinkedHashMap<>();       // home, guided, tools
    private final Map<String, View> toolViews = new LinkedHashMap<>();    // the six engineer panels
    private final Map<String, TextView> navButtons = new LinkedHashMap<>();
    private final Map<String, TextView> toolPills = new LinkedHashMap<>();
    private FrameLayout toolContent;
    private String currentTool = "display";
    private boolean fromGuided;     // the tools were opened from a guided step: show the way back
    private TextView backBar;
    private List<Step> stepList;
    private HomeScreen.Nav navRef;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);

        // Only standard permissions; peripherals are gated by SELinux + the relay socket, not by
        // com.pos.permission.* (the OEM SDK path is gone).
        requestPermissions(new String[]{
                android.Manifest.permission.CAMERA,
                android.Manifest.permission.WRITE_EXTERNAL_STORAGE
        }, 1);

        I18n.init(this);
        com.clip.postest.util.Help.init(this);
        Results.init(this);
        PosLink.get().start();

        fd = new FrontDisplayController(this);
        cam = new Camera2Controller(this);
        prn = new PrinterController(this);
        nfc = new NfcReaderController(this);
        icc = new IccReaderController(this);
        msr = new MsrReaderController(this);
        linkPanel = new LinkPanel();

        navRef = new HomeScreen.Nav() {
            @Override public void open(String tab) { fromGuided = false; MainActivity.this.open(tab); }
            @Override public void openFromGuided(String tab) { fromGuided = true; MainActivity.this.open(tab); }
            @Override public void switchLanguage() { I18n.toggle(MainActivity.this); recreate(); }
        };

        List<Step> steps = new ArrayList<>();
        steps.add(new Step("display", Step.L("Pantalla frontal", "Front display"),
                Step.L("Mira la pantalla pequeña que ve el cliente.", "Look at the small customer-facing screen."),
                Step.L("Barras roja, verde y azul, nítidas y sin líneas muertas.", "Red, green and blue bars, sharp, with no dead lines."),
                Step.L("Mostrar barras de color", "Show colour bars"), fd::runDemo, null, null));
        steps.add(new Step("fronttouch", Step.L("Táctil pantalla frontal", "Front screen touch"),
                Step.L("Mira la pantalla pequeña del cliente.", "Look at the small customer screen."),
                Step.L("No tienes que mirar nada más: la app cuenta los cuadros que responden.", "Nothing else to check: the app counts the squares that respond."),
                Step.L("Probar táctil", "Test touch"), fd::runTouchTest, null, null)
                .action(Step.L("Toca los cuadros de la pantalla pequeña en orden, del 1 al 6: el azul es el siguiente.", "Touch the squares on the small screen in order, 1 to 6: the blue one is next."), 30));
        steps.add(new Step("printer", Step.L("Impresora", "Printer"),
                Step.L("Pon papel en la impresora.", "Make sure there is paper in the printer."),
                Step.L("El recibo sale completo y legible, sin líneas faltantes.", "The receipt comes out complete and readable, with no missing lines."),
                Step.L("Revisar impresora", "Check printer"), prn::quickCheck,
                Step.L("Imprimir recibo de prueba", "Print test receipt"), prn::quickPrint));
        steps.add(new Step("nfc", Step.L("Sin contacto (NFC)", "Contactless"),
                Step.L("Ten a la mano una tarjeta sin contacto o un celular.", "Have a contactless card or phone ready."),
                Step.L("No tienes que mirar nada: la app dice si detectó la tarjeta.", "Nothing to check by eye: the app tells you if it detected the card."),
                Step.L("Leer tarjeta", "Read card"), nfc::startRead, null, null)
                .action(Step.L("Acerca la tarjeta al lector ahora.", "Hold the card on the reader now."), 30));
        steps.add(new Step("chip", Step.L("Chip", "Chip"),
                Step.L("Ten a la mano una tarjeta con chip.", "Have a chip card ready."),
                Step.L("No tienes que mirar nada: la app dice si el chip respondió.", "Nothing to check by eye: the app tells you if the chip answered."),
                Step.L("Leer chip", "Read chip"), icc::startRead, null, null)
                .action(Step.L("Inserta la tarjeta en la ranura del cliente, con el chip hacia arriba.", "Insert the card in the customer slot, chip side up."), 30));
        steps.add(new Step("swipe", Step.L("Banda magnética", "Swipe"),
                Step.L("Ten a la mano una tarjeta de banda.", "Have a magstripe card ready."),
                Step.L("No tienes que mirar nada: la app dice si leyó la banda.", "Nothing to check by eye: the app tells you if it read the stripe."),
                Step.L("Deslizar tarjeta", "Swipe card"), msr::startSwipe, null, null)
                .action(Step.L("Desliza la tarjeta ahora, de un solo movimiento.", "Swipe the card now, in one smooth motion."), 30));
        steps.add(new Step("camera", Step.L("Cámara", "Camera"),
                Step.L("Este paso se hace en la pantalla de la cámara.", "This one is done on the camera screen."),
                Step.L("Al abrir, la vista previa muestra imagen en vivo; Capturar guarda una foto.", "Open shows a live preview; Capture saves a photo."),
                null, null, null, null));
        stepList = steps;

        toolViews.put("display", fd.createView(this));
        toolViews.put("camera", cam.createView(this));
        toolViews.put("printer", prn.createView(this));
        toolViews.put("nfc", nfc.createView(this));
        toolViews.put("chip", icc.createView(this));
        toolViews.put("swipe", msr.createView(this));

        buildMainPanels();

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Theme.BG);
        getWindow().setStatusBarColor(Theme.BG);
        getWindow().setNavigationBarColor(Theme.SURFACE);

        root.addView(linkPanel.createView(this));

        backBar = new TextView(this);
        backBar.setTextSize(14f);
        backBar.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        backBar.setTextColor(Theme.ACCENT);
        backBar.setGravity(android.view.Gravity.CENTER);
        backBar.setBackground(Theme.box(this, 0x00000000, 14, Theme.ACCENT));
        backBar.setMinHeight(Theme.dp(this, 52));
        backBar.setVisibility(View.GONE);
        backBar.setOnClickListener(v -> { fromGuided = false; open("guided"); });
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        bp.setMargins(Theme.dp(this, 10), Theme.dp(this, 8), Theme.dp(this, 10), 0);
        root.addView(backBar, bp);

        content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout navRow = Ui.row(this);
        navRow.setBackgroundColor(Theme.SURFACE);
        for (String k : new String[]{"home", "guided", "tools"}) addNav(navRow, k);
        root.addView(navRow, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        setContentView(root);
        open("home");
    }

    /** Home, guided test and the tools container (they depend on the language, so they are rebuilt on a switch). */
    private void buildMainPanels() {
        home = new HomeScreen(stepList);
        guided = new GuidedTest(stepList, navRef);
        panels.put("home", home.createView(this, navRef));
        panels.put("guided", guided.createView(this));
        panels.put("tools", buildTools());
    }

    private View buildTools() {
        toolPills.clear();
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        TextView cap = new TextView(this);
        cap.setText(I18n.t("Herramientas de ingeniería: opciones avanzadas y registro completo de cada periférico.",
                "Engineering tools: advanced options and the full log of each peripheral."));
        cap.setTextColor(Theme.MUTED);
        cap.setTextSize(12f);
        cap.setPadding(Theme.dp(this, 14), Theme.dp(this, 10), Theme.dp(this, 14), 0);
        col.addView(cap);
        HorizontalScrollView hs = new HorizontalScrollView(this);
        hs.setHorizontalScrollBarEnabled(false);
        LinearLayout pills = Ui.row(this);
        pills.setPadding(Theme.dp(this, 10), Theme.dp(this, 8), Theme.dp(this, 10), Theme.dp(this, 4));
        for (final String k : TOOL_KEYS) {
            TextView t = new TextView(this);
            t.setText(toolLabel(k));
            t.setTextSize(13f);
            t.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
            t.setGravity(android.view.Gravity.CENTER);
            t.setMinHeight(Theme.dp(this, 44));
            t.setPadding(Theme.dp(this, 16), 0, Theme.dp(this, 16), 0);
            t.setOnClickListener(v -> { fromGuided = false; open(k); });
            toolPills.put(k, t);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            lp.rightMargin = Theme.dp(this, 6);
            pills.addView(t, lp);
        }
        hs.addView(pills);
        col.addView(hs);
        toolContent = new FrameLayout(this);
        col.addView(toolContent, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
        return col;
    }

    private static String toolLabel(String key) {
        switch (key) {
            case "display": return I18n.t("Pantalla", "Display");
            case "camera": return I18n.t("Cámara", "Camera");
            case "printer": return I18n.t("Impresora", "Printer");
            case "nfc": return "NFC";
            case "chip": return "Chip";
            default: return I18n.t("Banda", "Swipe");
        }
    }

    private static String toolHelpEs(String k) {
        switch (k) {
            case "display": return "Esta pantalla: prueba de colores.";
            case "camera": return "Abre la cámara y mira la imagen en vivo.";
            case "printer": return "Revisa la impresora o imprime un recibo.";
            case "nfc": return "Lector sin contacto: pulsa Leer tarjeta.";
            case "chip": return "Lector de chip: pulsa Leer chip.";
            default: return "Lector de banda: pulsa Deslizar tarjeta.";
        }
    }

    private static String toolHelpEn(String k) {
        switch (k) {
            case "display": return "This screen: colour test.";
            case "camera": return "Open the camera and look at the live image.";
            case "printer": return "Check the printer or print a receipt.";
            case "nfc": return "Contactless reader: press Read card.";
            case "chip": return "Chip reader: press Read chip.";
            default: return "Magstripe reader: press Swipe card.";
        }
    }

    private static String navLabel(String key) {
        switch (key) {
            case "home": return I18n.t("Inicio", "Home");
            case "guided": return I18n.t("Prueba guiada", "Guided test");
            default: return I18n.t("Herramientas", "Tools");
        }
    }

    private void addNav(LinearLayout row, final String key) {
        TextView t = new TextView(this);
        t.setText(navLabel(key));
        t.setTextSize(14f);
        t.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        t.setGravity(android.view.Gravity.CENTER);
        t.setMinHeight(Theme.dp(this, 56));
        t.setOnClickListener(v -> { fromGuided = false; open(key); });
        navButtons.put(key, t);
        row.addView(t, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
    }

    /** Language switch: rebuild the bilingual panels and labels, stay on Home. */
    private void rebuildTexts() {
        home.destroy();
        buildMainPanels();
        for (Map.Entry<String, TextView> e : navButtons.entrySet()) e.getValue().setText(navLabel(e.getKey()));
        open("home");
    }

    /** Opens home / guided / tools, or one of the six tools (which opens the tools screen on that panel). */
    private void open(String key) {
        String main = key;
        boolean tool = false;
        for (String k : TOOL_KEYS) if (k.equals(key)) { tool = true; main = "tools"; }
        if (!panels.containsKey(main)) { main = "home"; key = "home"; }
        if (tool) currentTool = key;

        for (Map.Entry<String, TextView> e : navButtons.entrySet()) {
            boolean on = e.getKey().equals(main);
            e.getValue().setTextColor(on ? Theme.ACCENT : Theme.MUTED);
            e.getValue().setBackground(on ? Theme.box(this, Theme.SURFACE_HI, 0, 0) : null);
        }
        if (tool) {
            for (Map.Entry<String, TextView> e : toolPills.entrySet()) {
                boolean on = e.getKey().equals(currentTool);
                // selected: outlined in the accent colour (a filled blue pill would compete with the panel's one primary button)
                e.getValue().setTextColor(on ? Theme.ACCENT : Theme.MUTED);
                e.getValue().setBackground(Theme.box(this, on ? Theme.SURFACE_HI : Theme.SURFACE, 12, on ? Theme.ACCENT : Theme.SURFACE_HI));
            }
            View tv = toolViews.get(currentTool);
            toolContent.removeAllViews();
            if (tv.getParent() instanceof ViewGroup) ((ViewGroup) tv.getParent()).removeView(tv);
            toolContent.addView(tv, new FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        }
        if (main.equals("guided") || main.equals("home")) fromGuided = false;
        if (backBar != null) {
            boolean show = fromGuided && tool && guided.currentTitle() != null;
            backBar.setVisibility(show ? View.VISIBLE : View.GONE);
            if (show) backBar.setText("\u2190 " + I18n.t("Volver a la prueba guiada", "Back to the guided test")
                    + "  (" + I18n.t("paso ", "step ") + guided.currentPosition() + ": " + guided.currentTitle() + ")");
        }
        // front-screen help: not while the display tool itself is open (it would erase the colour test)
        com.clip.postest.util.Help.setSuppressed(tool && currentTool.equals("display"));
        if (main.equals("home")) com.clip.postest.util.Help.say("POS Test", "POS Test",
                "Pruebas del equipo. Pulsa \"Iniciar prueba guiada\".", "Device tests. Press \"Start guided test\".", Theme.ACCENT);
        else if (tool) com.clip.postest.util.Help.say(toolLabel(key), toolLabel(key), toolHelpEs(key), toolHelpEn(key), Theme.ACCENT);
        if (main.equals("guided")) guided.onShown();

        View panel = panels.get(main);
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
        if (home != null) home.destroy();
        if (linkPanel != null) linkPanel.destroy();
        // configChanges keeps rotation from recreating us; only drop the relay link when really leaving
        if (isFinishing()) PosLink.get().stop();
    }
}
