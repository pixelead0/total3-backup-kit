package com.clip.postest.ui;

import com.clip.postest.util.I18n;

/** One hardware check (each text in es/en): what to prepare, what the app runs, what the person does while it runs. */
public final class Step {
    public final String key;        // Results key and tool id
    private final String[] title, prepare, expect, runLabel, run2Label;   // {es, en}; null: none
    public final Runnable run;
    public final Runnable run2;
    private String[] action;        // what to do while it runs (shown big, with the countdown)
    public int windowSec;           // length of the detection window; 0: none
    public boolean auto;            // the app judges the outcome itself (card reads); otherwise a person looks

    public Step(String key, String[] title, String[] prepare, String[] expect,
                String[] runLabel, Runnable run, String[] run2Label, Runnable run2) {
        this.key = key; this.title = title; this.prepare = prepare; this.expect = expect;
        this.runLabel = runLabel; this.run = run; this.run2Label = run2Label; this.run2 = run2;
    }

    public Step action(String[] a, int seconds) { this.action = a; this.windowSec = seconds; this.auto = true; return this; }

    public static String[] L(String es, String en) { return new String[]{es, en}; }

    private static String pick(String[] a) { return a == null ? null : (I18n.spanish() ? a[0] : a[1]); }

    public String title() { return pick(title); }
    public String prepare() { return pick(prepare); }
    public String expect() { return pick(expect); }
    public String runLabel() { return pick(runLabel); }
    public String run2Label() { return pick(run2Label); }
    public String action() { return pick(action); }
}
