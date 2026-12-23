package com.clip.postest.ui;

import android.content.Context;
import android.graphics.Typeface;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.clip.postest.util.I18n;
import com.clip.postest.util.Results;
import com.clip.postest.util.Theme;
import com.clip.postest.util.Ui;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Start page: one card per peripheral with its verdict, the way into the guided test, and the language switch. */
public final class HomeScreen implements Results.Listener {
    public interface Nav { void open(String tab); void openFromGuided(String tab); void switchLanguage(); }

    private final List<Step> steps;
    private final Map<String, TextView> chips = new HashMap<>();
    private TextView summary;

    public HomeScreen(List<Step> steps) { this.steps = steps; }

    public View createView(Context ctx, final Nav nav) {
        chips.clear();
        LinearLayout col = Ui.col(ctx);
        LinearLayout head = Ui.row(ctx);
        head.addView(Ui.title(ctx, "POS Test", 26f), new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        head.addView(Ui.small(ctx, I18n.spanish() ? "English" : "Español", v -> nav.switchLanguage()));
        col.addView(head);
        TextView sub = new TextView(ctx);
        sub.setText(I18n.t("Prueba de los periféricos del Clip Total 3", "Clip Total 3 peripheral test"));
        sub.setTextColor(Theme.MUTED);
        sub.setTextSize(13f);
        col.addView(sub);

        summary = Ui.summary(ctx);
        summary.setTextSize(13f);
        col.addView(summary);
        col.addView(Ui.primary(ctx, I18n.t("Iniciar prueba guiada", "Start guided test"), v -> nav.open("guided")));

        col.addView(Ui.label(ctx, I18n.t("PERIFÉRICOS (toca uno para abrirlo)", "PERIPHERALS (tap one to open it)")));
        for (final Step s : steps) {
            LinearLayout card = Ui.card(ctx);
            LinearLayout line = Ui.row(ctx);
            TextView name = new TextView(ctx);
            name.setText(s.title());
            name.setTextColor(Theme.TEXT);
            name.setTextSize(16f);
            name.setTypeface(Typeface.DEFAULT_BOLD);
            line.addView(name, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
            TextView chip = Ui.chip(ctx, "", Theme.IDLE);
            chips.put(s.key, chip);
            line.addView(chip);
            card.addView(line);
            TextView hint = new TextView(ctx);
            hint.setText(s.expect());
            hint.setTextColor(Theme.MUTED);
            hint.setTextSize(12f);
            hint.setPadding(0, Theme.dp(ctx, 6), 0, 0);
            card.addView(hint);
            card.setOnClickListener(v -> nav.open(s.key));
            card.setClickable(true);
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            p.bottomMargin = Theme.dp(ctx, 8);
            col.addView(card, p);
        }
        Results.add(this);
        refresh();
        ScrollView sv = new ScrollView(ctx);
        sv.setVerticalScrollBarEnabled(false);
        sv.addView(col);
        return sv;
    }

    @Override public void onResultsChanged() { refresh(); }

    private void refresh() {
        int pass = 0, fail = 0, skip = 0;
        for (Step s : steps) {
            Results.State st = Results.get(s.key);
            TextView c = chips.get(s.key);
            if (c != null) Ui.setChip(c, Results.label(st), Results.color(st));
            if (st == Results.State.PASS) pass++;
            else if (st == Results.State.FAIL) fail++;
            else if (st == Results.State.SKIP) skip++;
        }
        int left = steps.size() - pass - fail - skip;
        if (summary != null) summary.setText(I18n.t(
                pass + " aprobadas · " + fail + " fallidas · " + skip + " omitidas · " + left + " pendientes",
                pass + " passed · " + fail + " failed · " + skip + " skipped · " + left + " pending"));
    }

    public void destroy() { Results.remove(this); }
}
