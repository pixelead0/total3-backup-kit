package com.clip.postest.ui;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.clip.postest.util.I18n;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Report;
import com.clip.postest.util.Results;
import com.clip.postest.util.Theme;
import com.clip.postest.util.Ui;

import java.util.List;

/**
 * Guided run through every peripheral, written for the operator: prepare, run (the app says what to do and counts
 * the time), a plain-language result with a suggested verdict, then Pass / Fail / Skip. Technical detail stays
 * behind a button, and the last page produces the report the engineer receives when something failed.
 */
public final class GuidedTest {
    private final List<Step> steps;
    private final HomeScreen.Nav nav;
    private FrameLayout holder;
    private Context ctx;
    private int index;
    private String ran = "";        // step whose run (or tool tab) the person already used
    private long runStart;
    private int gen;                // bumped on every render: stops the previous page's refresh loop
    private String savedPath;

    public GuidedTest(List<Step> steps, HomeScreen.Nav nav) { this.steps = steps; this.nav = nav; }

    public View createView(Context c) {
        ctx = c;
        holder = new FrameLayout(c);
        index = 0;
        render();
        return holder;
    }

    /** Called when the tab is shown again: fresh page (picks up a run done in the tools). */
    public void onShown() {
        if (index >= steps.size()) index = 0;
        render();
    }

    public String currentTitle() { return index < steps.size() ? steps.get(index).title() : null; }
    public String currentPosition() { return (index + 1) + "/" + steps.size(); }

    private void render() {
        gen++;
        holder.removeAllViews();
        if (index < steps.size()) {
            Step cur = steps.get(index);
            com.clip.postest.util.Help.say(cur.title(), cur.title(), cur.prepare(), cur.prepare(), Theme.ACCENT);
        } else {
            String[] ks = new String[steps.size()];
            for (int i = 0; i < ks.length; i++) ks[i] = steps.get(i).key;
            int bad = Results.count(Results.State.FAIL, ks);
            com.clip.postest.util.Help.say("Prueba terminada", "Test finished",
                    bad > 0 ? bad + " con fallos. Guarda el informe." : "Gracias.",
                    bad > 0 ? bad + " failed. Save the report." : "Thank you.", bad > 0 ? Theme.ERR : Theme.OK);
        }
        View v = index >= steps.size() ? resultPage() : stepPage(steps.get(index));
        holder.addView(v, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    // ------------------------------------------------------------------ one step

    private View stepPage(final Step s) {
        LinearLayout col = Ui.col(ctx);
        col.addView(Ui.label(ctx, I18n.t("PASO ", "STEP ") + (index + 1) + I18n.t(" DE ", " OF ") + steps.size()));
        col.addView(progress());
        col.addView(Ui.title(ctx, s.title(), 26f));

        col.addView(Ui.label(ctx, I18n.t("PREPARA", "PREPARE")));
        col.addView(text(s.prepare(), Theme.TEXT, 16f));

        final boolean runnable = s.run != null;
        final Button[] verdicts = new Button[3];
        col.addView(Ui.label(ctx, I18n.t("EJECUTA", "RUN")));
        if (runnable) {
            col.addView(Ui.primary(ctx, s.runLabel(), v -> { started(s); s.run.run(); }));
            if (s.run2 != null) col.addView(Ui.button(ctx, s.run2Label(), v -> { started(s); s.run2.run(); }));
        } else {
            col.addView(Ui.primary(ctx, I18n.t("Ir a la prueba de ", "Go to the ") + s.title(), v -> { ran = s.key; nav.openFromGuided(s.key); }));
        }

        // live status card: what to do now / what happened, in plain words
        col.addView(Ui.label(ctx, I18n.t("RESULTADO", "RESULT")));
        final LinearLayout status = Ui.card(ctx);
        final TextView chip = Ui.chip(ctx, "", Theme.IDLE);
        final TextView big = text("", Theme.TEXT, 16f);
        final TextView sub = text("", Theme.MUTED, 13f);
        LinearLayout head = Ui.row(ctx);
        head.addView(chip);
        status.addView(head);
        big.setPadding(0, Theme.dp(ctx, 8), 0, 0);
        status.addView(big);
        status.addView(sub);
        col.addView(status);

        final TextView tech = Ui.status(ctx);
        tech.setTextSize(11f);
        tech.setVisibility(View.GONE);
        final Button techBtn = Ui.small(ctx, I18n.t("Ver detalle técnico", "Show technical detail"), null);
        techBtn.setOnClickListener(v -> {
            boolean open = tech.getVisibility() != View.VISIBLE;
            tech.setVisibility(open ? View.VISIBLE : View.GONE);
            techBtn.setText(open ? I18n.t("Ocultar detalle técnico", "Hide technical detail") : I18n.t("Ver detalle técnico", "Show technical detail"));
        });
        if (runnable) { col.addView(techBtn); col.addView(tech); }

        col.addView(Ui.label(ctx, I18n.t("QUÉ REVISAR", "WHAT TO CHECK")));
        LinearLayout expect = Ui.card(ctx);
        expect.setBackground(Theme.box(ctx, Theme.SURFACE, 16, Theme.OK));
        expect.addView(text(s.expect(), Theme.TEXT, 15f));
        col.addView(expect);

        col.addView(Ui.label(ctx, I18n.t("¿FUNCIONÓ?", "DID IT WORK?")));
        final TextView suggest = text("", Theme.ACCENT, 13f);
        col.addView(suggest);
        LinearLayout verdict = Ui.row(ctx);
        verdicts[0] = verdictButton(I18n.t("Pasó", "Pass"), Theme.OK, s, Results.State.PASS);
        verdicts[1] = verdictButton(I18n.t("Falló", "Fail"), Theme.ERR, s, Results.State.FAIL);
        verdicts[2] = verdictButton(I18n.t("Omitir", "Skip"), Theme.SURFACE_HI, s, Results.State.SKIP);
        for (Button vb : verdicts) verdict.addView(vb, weight());
        col.addView(verdict);

        if (runnable) col.addView(Ui.small(ctx, I18n.t("Más opciones de ", "More options: ") + s.title(),
                v -> { ran = s.key; nav.openFromGuided(s.key); }));
        if (index > 0) col.addView(Ui.small(ctx, I18n.t("Atrás", "Back"), v -> { index--; render(); }));

        refresh(s, runnable, chip, big, sub, status, tech, verdicts, suggest);
        loop(s, runnable, chip, big, sub, status, tech, verdicts, suggest);
        return scroll(col);
    }

    private void started(Step s) {
        LogView.clearRecent();
        ran = s.key;
        runStart = System.currentTimeMillis();
        Results.outcome(s.key, Results.Kind.RUNNING, "Ejecutando...", "Running...");
    }

    private void refresh(Step s, boolean runnable, TextView chip, TextView big, TextView sub, LinearLayout status,
                         TextView tech, Button[] verdicts, TextView suggest) {
        Results.Kind k = s.key.equals(ran) || Results.kind(s.key) != Results.Kind.NONE ? Results.kind(s.key) : Results.Kind.NONE;
        int border = Theme.SURFACE_HI;
        switch (k) {
            case RUNNING: {
                border = Theme.ACCENT;
                Ui.setChip(chip, I18n.t("EN CURSO", "RUNNING"), Theme.ACCENT);
                String act = s.action();
                big.setText(act != null ? act : I18n.t("Ejecutando...", "Running..."));
                big.setTextColor(Theme.TEXT);
                if (s.windowSec > 0) {
                    long left = s.windowSec - (System.currentTimeMillis() - runStart) / 1000;
                    sub.setText(left > 0 ? I18n.t("Tiempo restante: ", "Time left: ") + left + " s"
                            : I18n.t("Terminando...", "Finishing..."));
                } else sub.setText("");
                break;
            }
            case OK:
                border = Theme.OK;
                Ui.setChip(chip, I18n.t("LISTO", "DONE"), Theme.OK);
                big.setText(Results.message(s.key));
                big.setTextColor(Theme.TEXT);
                sub.setText("");
                break;
            case FAIL:
                border = Theme.ERR;
                Ui.setChip(chip, I18n.t("ERROR", "ERROR"), Theme.ERR);
                big.setText(Results.message(s.key));
                big.setTextColor(Theme.TEXT);
                sub.setText("");
                break;
            default:
                Ui.setChip(chip, I18n.t("SIN EJECUTAR", "NOT RUN"), Theme.IDLE);
                big.setText(runnable ? I18n.t("Pulsa el botón de arriba para empezar.", "Press the button above to start.")
                        : I18n.t("Esta prueba se hace en su propia pantalla.", "This check is done on its own screen."));
                big.setTextColor(Theme.MUTED);
                sub.setText("");
        }
        status.setBackground(Theme.box(ctx, Theme.SURFACE, 16, border));
        if (tech.getVisibility() == View.VISIBLE) tech.setText(LogView.recent(40));

        boolean unlocked = !runnable || k == Results.Kind.OK || k == Results.Kind.FAIL || s.key.equals(ran) && k == Results.Kind.NONE;
        for (int i = 0; i < 2; i++) { verdicts[i].setEnabled(unlocked); verdicts[i].setAlpha(unlocked ? 1f : 0.35f); }
        String hint;
        if (!unlocked) hint = I18n.t("Ejecuta la prueba para poder responder.", "Run the check to answer.");
        else if (k == Results.Kind.OK) hint = s.auto ? I18n.t("La app sugiere: Pasó.", "The app suggests: Pass.")
                : I18n.t("Ahora mira tú y decide.", "Now look and decide.");
        else if (k == Results.Kind.FAIL) hint = I18n.t("La app sugiere: Falló. Si no es así, elige tú.", "The app suggests: Fail. Choose otherwise if it is not.");
        else hint = "";
        suggest.setText(hint);
        boolean sugPass = unlocked && s.auto && k == Results.Kind.OK, sugFail = unlocked && k == Results.Kind.FAIL;
        styleVerdict(verdicts[0], Theme.OK, sugPass);
        styleVerdict(verdicts[1], Theme.ERR, sugFail);
    }

    private void loop(final Step s, final boolean runnable, final TextView chip, final TextView big, final TextView sub,
                      final LinearLayout status, final TextView tech, final Button[] verdicts, final TextView suggest) {
        final Handler h = new Handler(Looper.getMainLooper());
        final int mine = gen;
        h.postDelayed(new Runnable() {
            @Override public void run() {
                // keep going while this page is the current one, shown or not (the tab may be opened later)
                if (mine != gen || index >= steps.size() || steps.get(index) != s) return;
                refresh(s, runnable, chip, big, sub, status, tech, verdicts, suggest);
                h.postDelayed(this, 500);
            }
        }, 500);
    }

    private Button verdictButton(String label, int color, final Step s, final Results.State state) {
        Button b = Ui.small(ctx, label, v -> {
            Results.saveLog(s.key, LogView.recent(150));
            Results.set(s.key, state);
            index++;
            render();
        });
        b.setMinHeight(Theme.dp(ctx, 56));
        b.setMinimumHeight(Theme.dp(ctx, 56));
        b.setTextSize(16f);
        styleVerdict(b, color, false);
        return b;
    }

    /** Pass / Fail are outlined in their colour; only the one the app suggests is filled. Skip stays grey. */
    private void styleVerdict(Button b, int color, boolean filled) {
        if (color == Theme.SURFACE_HI) {
            b.setTextColor(Theme.TEXT);
            b.setBackground(Theme.pill(ctx, Theme.SURFACE_HI, 14));
        } else if (filled) {
            b.setTextColor(Theme.ON_ACCENT);
            b.setBackground(Theme.pill(ctx, color, 14));
        } else {
            b.setTextColor(color);
            b.setBackground(Theme.box(ctx, 0x00000000, 14, color));
        }
    }

    // ------------------------------------------------------------------ result page

    private View resultPage() {
        LinearLayout col = Ui.col(ctx);
        String[] keys = new String[steps.size()];
        for (int i = 0; i < keys.length; i++) keys[i] = steps.get(i).key;
        int pass = Results.count(Results.State.PASS, keys), fail = Results.count(Results.State.FAIL, keys);
        int skip = Results.count(Results.State.SKIP, keys);
        col.addView(Ui.label(ctx, I18n.t("RESULTADO", "RESULT")));
        String head;
        if (fail > 0) head = fail + I18n.t(fail == 1 ? " prueba falló" : " pruebas fallaron", fail == 1 ? " check failed" : " checks failed");
        else if (pass == keys.length) head = I18n.t("Todo aprobado", "All passed");
        else if (pass == 0) head = I18n.t("Sin probar (" + skip + " omitidas)", "Not tested (" + skip + " skipped)");
        else head = pass + I18n.t(" de ", " of ") + keys.length + I18n.t(" aprobadas", " passed");
        col.addView(Ui.title(ctx, head, 26f));

        LinearLayout card = Ui.card(ctx);
        for (Step s : steps) {
            Results.State st = Results.get(s.key);
            LinearLayout line = Ui.row(ctx);
            TextView n = new TextView(ctx);
            n.setText(s.title());
            n.setTextColor(Theme.TEXT);
            n.setTextSize(15f);
            line.addView(n, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
            line.addView(Ui.chip(ctx, Results.label(st), Results.color(st)));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            p.bottomMargin = Theme.dp(ctx, 8);
            card.addView(line, p);
        }
        col.addView(card);

        if (fail > 0) {
            LinearLayout warn = Ui.card(ctx);
            warn.setBackground(Theme.box(ctx, Theme.SURFACE, 16, Theme.ERR));
            warn.addView(text(I18n.t("Algo falló. Guarda el informe y entrégaselo al ingeniero: incluye los registros técnicos de lo que falló.",
                    "Something failed. Save the report and hand it to the engineer: it includes the technical logs of what failed."), Theme.TEXT, 14f));
            col.addView(warn);
        }

        final TextView saved = text(savedPath == null ? "" : I18n.t("Guardado en: ", "Saved to: ") + savedPath, Theme.MUTED, 12f);
        col.addView((fail > 0 ? Ui.primary(ctx, I18n.t("Guardar informe para el ingeniero", "Save report for the engineer"), null) : Ui.button(ctx, I18n.t("Guardar informe para el ingeniero", "Save report for the engineer"), null)));
        ((Button) col.getChildAt(col.getChildCount() - 1)).setOnClickListener(v -> {
            savedPath = Report.save(ctx, Report.build(ctx, steps));
            saved.setText(savedPath == null ? I18n.t("No se pudo guardar el informe.", "Could not save the report.")
                    : I18n.t("Guardado en: ", "Saved to: ") + savedPath);
        });
        col.addView(saved);
        col.addView(Ui.small(ctx, I18n.t("Copiar informe", "Copy report"), v -> {
            ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(ClipData.newPlainText("POS Test report", Report.build(ctx, steps)));
            ((Button) v).setText(I18n.t("Copiado", "Copied"));
        }));
        col.addView(Ui.small(ctx, I18n.t("Repetir la prueba", "Run again"), v -> { Results.clear(); savedPath = null; ran = ""; index = 0; render(); }));
        col.addView(Ui.small(ctx, I18n.t("Volver al inicio", "Back to home"), v -> nav.open("home")));
        return scroll(col);
    }

    // ------------------------------------------------------------------ helpers

    private View progress() {
        LinearLayout bar = Ui.row(ctx);
        for (int i = 0; i < steps.size(); i++) {
            View seg = new View(ctx);
            Results.State st = Results.get(steps.get(i).key);
            int color = i == index ? Theme.ACCENT : (st == Results.State.UNTESTED ? Theme.SURFACE_HI : Results.color(st));
            seg.setBackground(Theme.box(ctx, color, 3, 0));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, Theme.dp(ctx, 6), 1f);
            p.setMargins(Theme.dp(ctx, 2), 0, Theme.dp(ctx, 2), 0);
            bar.addView(seg, p);
        }
        return bar;
    }

    private TextView text(String t, int color, float sp) {
        TextView v = new TextView(ctx);
        v.setText(t);
        v.setTextColor(color);
        v.setTextSize(sp);
        return v;
    }

    private LinearLayout.LayoutParams weight() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        p.setMargins(Theme.dp(ctx, 4), 0, Theme.dp(ctx, 4), 0);
        return p;
    }

    private View scroll(View child) {
        ScrollView sv = new ScrollView(ctx);
        sv.setVerticalScrollBarEnabled(false);
        sv.addView(child);
        return sv;
    }
}
