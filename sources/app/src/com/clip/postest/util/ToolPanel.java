package com.clip.postest.util;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * Common layout of every tool panel: title and one-line purpose, a status card (last outcome in plain words),
 * the main action, secondary actions, folded advanced options and the technical log at the bottom.
 * The whole panel scrolls, so adding controls never squeezes the log.
 */
public final class ToolPanel implements Results.Listener {
    private final Context c;
    public final LinearLayout root;
    private final ScrollView scroll;
    private final String key;
    private final String[] hint;
    private TextView chip, msg;
    private LinearLayout card;

    public ToolPanel(Context c, String key, String title, String purpose, String hintText) {
        this.c = c;
        this.key = key;
        this.hint = new String[]{hintText};
        root = Ui.col(c);
        root.addView(Ui.title(c, title, 24f));
        TextView p = new TextView(c);
        p.setText(purpose);
        p.setTextColor(Theme.MUTED);
        p.setTextSize(14f);
        root.addView(p);

        card = Ui.card(c);
        chip = Ui.chip(c, "", Theme.IDLE);
        LinearLayout head = Ui.row(c);
        head.addView(chip);
        card.addView(head);
        msg = new TextView(c);
        msg.setTextSize(15f);
        msg.setPadding(0, Theme.dp(c, 8), 0, 0);
        card.addView(msg);
        root.addView(card);
        scroll = new ScrollView(c);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.addView(root);
        refresh();
        Results.add(this);
    }

    public View view() { return scroll; }

    @Override public void onResultsChanged() { refresh(); }

    private void refresh() {
        Results.Kind k = Results.kind(key);
        int border = Theme.SURFACE_HI;
        switch (k) {
            case OK:
                Ui.setChip(chip, I18n.t("ÚLTIMO RESULTADO: LISTO", "LAST RESULT: DONE"), Theme.OK);
                msg.setText(Results.message(key)); msg.setTextColor(Theme.TEXT); border = Theme.OK; break;
            case FAIL:
                Ui.setChip(chip, I18n.t("ÚLTIMO RESULTADO: ERROR", "LAST RESULT: ERROR"), Theme.ERR);
                msg.setText(Results.message(key)); msg.setTextColor(Theme.TEXT); border = Theme.ERR; break;
            default:
                Ui.setChip(chip, I18n.t("SIN EJECUTAR", "NOT RUN"), Theme.IDLE);
                msg.setText(hint[0]); msg.setTextColor(Theme.MUTED);
        }
        card.setBackground(Theme.box(c, Theme.SURFACE, 16, border));
    }

    /** Technical one-liner under the plain result (e.g. paper/temperature, screen state). */
    public void detail(TextView t) {
        t.setBackground(null);
        t.setPadding(0, Theme.dp(c, 8), 0, 0);
        t.setTextSize(12f);
        t.setTextColor(Theme.MUTED);
        card.addView(t);
    }

    public void section(String label) { root.addView(Ui.label(c, label)); }

    /** Main action (blue, wider) next to optional grey ones. */
    public void mainRow(View primary, View... others) {
        LinearLayout r = Ui.row(c);
        r.addView(primary, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 2f));
        for (View o : others) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            lp.leftMargin = Theme.dp(c, 8);
            r.addView(o, lp);
        }
        root.addView(r);
    }

    /** Folded group of extra controls. */
    public void advanced(View... views) {
        final LinearLayout box = new LinearLayout(c);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setVisibility(View.GONE);
        for (View v : views) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Theme.dp(c, 8);
            box.addView(v, lp);
        }
        final String closed = I18n.t("Opciones avanzadas  ▸", "Advanced options  ▸");
        final String open = I18n.t("Opciones avanzadas  ▾", "Advanced options  ▾");
        final Button b = Ui.small(c, closed, null);
        b.setOnClickListener(v -> {
            boolean show = box.getVisibility() != View.VISIBLE;
            box.setVisibility(show ? View.VISIBLE : View.GONE);
            b.setText(show ? open : closed);
        });
        root.addView(b);
        root.addView(box);
    }

    /** The technical log: header with Copy / Clear, then a fixed-height scrolling pane. */
    public void logSection(final TextView logView, final Runnable clear) {
        LinearLayout head = Ui.row(c);
        TextView l = Ui.label(c, I18n.t("REGISTRO TÉCNICO", "TECHNICAL LOG"));
        head.addView(l, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        Button copy = Ui.small(c, I18n.t("Copiar", "Copy"), v -> {
            ClipboardManager cm = (ClipboardManager) c.getSystemService(Context.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(ClipData.newPlainText("POS Test log", logView.getText()));
            ((Button) v).setText(I18n.t("Copiado", "Copied"));
        });
        Button clr = Ui.small(c, I18n.t("Limpiar", "Clear"), v -> clear.run());
        head.addView(copy);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        cp.leftMargin = Theme.dp(c, 6);
        head.addView(clr, cp);
        root.addView(head);
        ScrollView s = new ScrollView(c);
        s.setVerticalScrollBarEnabled(false);
        s.setBackground(Theme.box(c, Theme.LOG_BG, 14, 0));
        s.addView(logView);
        logView.setBackground(null);
        root.addView(s, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Theme.dp(c, 240)));
    }
}
