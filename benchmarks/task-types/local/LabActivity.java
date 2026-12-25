package org.timeboxlab.classifier;

import android.app.Activity;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.*;
import android.view.*;
import android.view.inputmethod.*;
import android.widget.*;
import java.util.Locale;
import java.util.concurrent.*;

// A private, offline review surface. It has no Timebox database or network access.
public final class LabActivity extends Activity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private ActivityClassifier model;
    private LinearLayout page;
    private EditText input;
    private TextView status, kind, best, others;
    private View result;
    private int ink, muted, teal, paper, line;
    private int generation;
    private final Runnable submit = this::predict;

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private GradientDrawable rounded(int color, int border) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setStroke(dp(1), border);
        bg.setCornerRadius(dp(14));
        return bg;
    }

    private TextView label(LinearLayout parent, String text, int size, int color, int space) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setPadding(0, dp(space), 0, 0);
        view.setLineSpacing(dp(2), 1);
        parent.addView(view, new LinearLayout.LayoutParams(-1, -2));
        return view;
    }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        int bg = dark ? 0xff101415 : 0xfff9f9f9;
        paper = dark ? 0xff1c2223 : 0xffffffff;
        line = dark ? 0xff3a4949 : 0xffd4dbdd;
        ink = dark ? 0xfff1f4f4 : 0xff2d3435;
        muted = dark ? 0xffb7c5c6 : 0xff5a6061;
        teal = dark ? 0xff7dd3c8 : 0xff0d6b63;
        getWindow().setStatusBarColor(bg);
        getWindow().setNavigationBarColor(bg);
        int bars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        getWindow().getDecorView().getWindowInsetsController().setSystemBarsAppearance(dark ? 0 : bars, bars);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(bg);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(22), dp(20), dp(22), dp(30));
        scroll.addView(page);
        setContentView(scroll);
        status = label(page, "Loading local model…", 13, teal, 4);
        label(page, "Task Type Lab", 30, ink, 6).setTypeface(Typeface.create("sans-serif-medium", 0));
        label(page, "Enter one activity to see how it would be classified. Nothing is recorded.", 16, muted, 8);
        label(page, "Activity", 15, ink, 24).setTypeface(Typeface.DEFAULT_BOLD);
        input = new EditText(this);
        input.setHint("What are you doing?");
        input.setSingleLine();
        input.setTextSize(18);
        input.setTextColor(ink);
        input.setHintTextColor(muted);
        input.setBackground(rounded(paper, line));
        input.setPadding(dp(16), dp(15), dp(16), dp(15));
        input.setMinHeight(dp(56));
        input.setSaveEnabled(false);
        input.setImeOptions(EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(256)});
        input.setEnabled(false);
        LinearLayout.LayoutParams field = new LinearLayout.LayoutParams(-1,-2);
        field.topMargin = dp(8);
        page.addView(input, field);
        LinearLayout suggestions = new LinearLayout(this);
        suggestions.setOrientation(LinearLayout.VERTICAL);
        suggestions.setPadding(dp(18), dp(16), dp(18), dp(18));
        suggestions.setBackground(rounded(dark ? 0xff112622 : 0xfff2faf9, dark ? 0xff275953 : 0xffb5ded6));
        LinearLayout.LayoutParams card = new LinearLayout.LayoutParams(-1,-2);
        card.topMargin = dp(22);
        page.addView(suggestions, card);
        result = suggestions;
        result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        kind = label(suggestions, "", 14, teal, 0);
        best = label(suggestions, "", 22, ink, 5);
        best.setTypeface(Typeface.create("sans-serif-medium", 0));
        others = label(suggestions, "", 15, muted, 14);
        result.setVisibility(View.GONE);
        label(page, "Try an example", 15, muted, 24);
        for (String phrase : new String[]{"Starting leg day", "Taking a cab back from dinner", "Spin class now", "Repairing the shower head"}) {
            TextView example = label(page, phrase, 16, teal, 0);
            example.setMinHeight(dp(48));
            example.setGravity(Gravity.CENTER_VERTICAL);
            example.setOnClickListener(v -> {
                if (input.isEnabled()) {
                    input.setText(phrase);
                    input.setSelection(phrase.length());
                    getSystemService(InputMethodManager.class).hideSoftInputFromWindow(input.getWindowToken(), 0);
                }
            });
        }
        input.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable text) {
                generation++;
                input.removeCallbacks(submit);
                result.setVisibility(View.GONE);
                if (text.toString().trim().length() > 0) input.postDelayed(submit, 170);
            }
        });
        worker.execute(() -> {
            try {
                model = new ActivityClassifier(getFilesDir());
                model.classify("warm up");
                int count = model.paths.length - 1;
                runOnUiThread(() -> {
                    status.setText("On device   ·   " + count + " task types");
                    input.setEnabled(true);
                });
            } catch (Exception | LinkageError failure) {
                runOnUiThread(() -> status.setText("Couldn’t load the local model"));
            }
        });
    }

    private String name(int index) {
        String path = model.paths[index].replace("/", "  ›  ");
        return path.substring(0,1).toUpperCase(Locale.ROOT) + path.substring(1);
    }

    private void predict() {
        int ticket = generation;
        String text = input.getText().toString();
        worker.execute(() -> {
            try {
                long start = System.nanoTime();
                ActivityClassifier.Prediction answer = model.classify(text);
                long ms = Math.round((System.nanoTime() - start) / 1e6);
                Integer[] rank = answer.order;
                boolean unknown = rank[0] == model.paths.length - 1;
                String heading = unknown ? "No clear match" : answer.strong ? "Suggested task type" : "Check this suggestion";
                String primary = name(rank[0]);
                String alternatives = name(rank[1]) + (rank.length > 2 ? "\n" + name(rank[2]) : "");
                runOnUiThread(() -> {
                    if (ticket != generation) return;
                    kind.setText(heading + "   ·   " + ms + " ms");
                    best.setText(primary);
                    others.setText("Also considered\n" + alternatives);
                    result.setVisibility(View.VISIBLE);
                });
            } catch (Exception failure) {
                runOnUiThread(() -> {
                    if (ticket != generation) return;
                    kind.setText("Couldn’t classify this entry");
                    best.setText("Try a shorter phrase in English.");
                    others.setText("");
                    result.setVisibility(View.VISIBLE);
                });
            }
        });
    }

    @Override protected void onDestroy() {
        generation++;
        input.removeCallbacks(submit);
        worker.execute(() -> { if (model != null) try { model.close(); } catch (Exception ignored) {} });
        worker.shutdown();
        super.onDestroy();
    }
}
