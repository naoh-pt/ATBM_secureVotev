package vn.securevote;

import android.animation.AnimatorSet;
import android.animation.ObjectAnimator;
import android.animation.StateListAnimator;
import android.animation.ValueAnimator;
import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.os.Build;
import android.text.InputType;
import android.text.method.PasswordTransformationMethod;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.animation.DecelerateInterpolator;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.Locale;
import java.util.Objects;

import static vn.securevote.Design.*;

abstract class ScreenActivity extends Activity {
    LinearLayout root;
    LinearLayout toolbar;
    LinearLayout content;
    ScrollView scroll;
    private FrameLayout frame;
    private ProgressBar progress;
    private View progressShade;
    private String visibleScreen;

    void startScreen(String backTitle, Runnable back, String screenKey) {
        boolean entering = visibleScreen != null && !Objects.equals(visibleScreen, screenKey);
        visibleScreen = screenKey;
        frame = new FrameLayout(this);
        frame.setBackgroundColor(PAPER);
        frame.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets sys = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                android.graphics.Insets ime = insets.getInsets(WindowInsets.Type.ime());
                view.setPadding(sys.left, sys.top, sys.right, Math.max(sys.bottom, ime.bottom));
            } else {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            }
            return insets;
        });
        ImageView watermark = new ImageView(this);
        watermark.setImageResource(R.drawable.dong_son_watermark);
        watermark.setScaleType(ImageView.ScaleType.CENTER_CROP);
        watermark.setAlpha(.70f);
        watermark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        frame.addView(watermark, new FrameLayout.LayoutParams(-1, -1));

        root = column();
        frame.addView(root, new FrameLayout.LayoutParams(-1, -1));

        toolbar = row();
        toolbar.setPadding(dp(20), dp(8), dp(20), dp(8));
        toolbar.setMinimumHeight(dp(62));
        if (back == null) {
            FrameLayout brand = new FrameLayout(this);
            brand.setBackground(shape(FOREST, 13, 0));
            FrameLayout.LayoutParams logo = new FrameLayout.LayoutParams(dp(24), dp(24), Gravity.CENTER);
            brand.addView(new Design.Mark(this, "vote", WHITE), logo);
            toolbar.addView(brand, new LinearLayout.LayoutParams(dp(42), dp(42)));
            TextView wordmark = label(getString(R.string.app_name), 22, INK, MEDIUM);
            LinearLayout.LayoutParams word = new LinearLayout.LayoutParams(-2, -2);
            word.leftMargin = dp(10);
            toolbar.addView(wordmark, word);
        } else {
            LinearLayout button = row();
            button.setGravity(Gravity.CENTER);
            button.addView(new Design.Mark(this, "back", FOREST), new LinearLayout.LayoutParams(dp(23), dp(23)));
            button.setContentDescription("Quay lại");
            clickable(button, CARD, 24, RULE, back);
            toolbar.addView(button, new LinearLayout.LayoutParams(dp(48), dp(48)));
            TextView title = label(backTitle, 16, INK, MEDIUM);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.leftMargin = dp(12);
            toolbar.addView(title, lp);
        }
        root.addView(toolbar, new LinearLayout.LayoutParams(-1, -2));

        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setClipToPadding(false);
        scroll.setVerticalScrollBarEnabled(false);
        content = column();
        content.setFocusableInTouchMode(true);
        content.setPadding(dp(20), dp(24), dp(20), dp(26));
        scroll.addView(content, new ScrollView.LayoutParams(-1, -2));
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(frame);
        frame.requestApplyInsets();
        if (entering && ValueAnimator.areAnimatorsEnabled()) {
            root.setAlpha(.55f);
            root.setTranslationY(dp(8));
            root.animate().alpha(1f).translationY(0f).setDuration(200)
                    .setInterpolator(new DecelerateInterpolator()).start();
        }
    }

    void showBusy(boolean busy) {
        if (progress != null) frame.removeView(progress);
        if (progressShade != null) frame.removeView(progressShade);
        progress = null;
        progressShade = null;
        if (!busy) return;
        progressShade = new View(this);
        progressShade.setBackgroundColor(0x33ffffff);
        progressShade.setClickable(true);
        frame.addView(progressShade, new FrameLayout.LayoutParams(-1, -1));
        progress = new ProgressBar(this);
        progress.setIndeterminateTintList(ColorStateList.valueOf(GREEN));
        progress.setContentDescription("Đang xử lý");
        progress.setPadding(dp(10), dp(10), dp(10), dp(10));
        progress.setBackground(shape(CARD, 30, RULE));
        FrameLayout.LayoutParams position = new FrameLayout.LayoutParams(dp(60), dp(60), Gravity.CENTER);
        frame.addView(progress, position);
    }

    LinearLayout column() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        return box;
    }

    LinearLayout row() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.HORIZONTAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        return box;
    }

    LinearLayout panel(int color, int border, int padding) {
        LinearLayout box = column();
        box.setBackground(shape(color, 18, border));
        box.setPadding(dp(padding), dp(padding), dp(padding), dp(padding));
        return box;
    }

    TextView label(String text, float size, int color, Typeface typeface) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(typeface);
        view.setIncludeFontPadding(true);
        return view;
    }

    TextView heading(String text, float size) {
        TextView view = label(text, size, INK, SERIF);
        view.setAccessibilityHeading(true);
        return view;
    }

    void paragraph(LinearLayout into, String text) {
        TextView view = label(text, 15, MUTED, Typeface.DEFAULT);
        view.setLineSpacing(dp(3), 1f);
        into.addView(view);
    }

    void space(LinearLayout into, int size) {
        into.addView(new View(this), new LinearLayout.LayoutParams(-1, dp(size)));
    }

    void divider(LinearLayout into, int color) {
        View rule = new View(this);
        rule.setBackgroundColor(color);
        into.addView(rule, new LinearLayout.LayoutParams(-1, dp(1)));
    }

    EditText field(LinearLayout into, String title, String hint, int inputType) {
        EditText input = new EditText(this);
        TextView caption = label(title, 13, INK, MEDIUM);
        input.setId(View.generateViewId());
        input.setSaveEnabled(false);
        caption.setLabelFor(input.getId());
        into.addView(caption);
        space(into, 5);
        input.setTextSize(16);
        input.setTextColor(INK);
        input.setHintTextColor(MUTED);
        input.setHint(hint);
        input.setInputType(inputType);
        if ((inputType & InputType.TYPE_TEXT_FLAG_MULTI_LINE) == 0) input.setMaxLines(1);
        input.setMinimumHeight(dp(54));
        input.setPadding(dp(13), dp(11), dp(13), dp(11));
        if ((inputType & (InputType.TYPE_MASK_CLASS | InputType.TYPE_MASK_VARIATION))
                == (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD)) {
            into.addView(passwordField(input, title), new LinearLayout.LayoutParams(-1, -2));
        } else {
            input.setBackground(fieldSurface());
            into.addView(input, new LinearLayout.LayoutParams(-1, -2));
        }
        space(into, 13);
        return input;
    }

    private LinearLayout passwordField(EditText input, String title) {
        LinearLayout field = row();
        field.setAddStatesFromChildren(true);
        field.setBackground(fieldSurface());
        input.setBackground(null);
        field.addView(input, new LinearLayout.LayoutParams(0, -2, 1));

        Button visibility = new Button(this);
        visibility.setAllCaps(false);
        visibility.setTextSize(14);
        visibility.setTextColor(FOREST);
        visibility.setMinimumWidth(dp(56));
        visibility.setMinimumHeight(dp(48));
        visibility.setPadding(dp(8), 0, dp(8), 0);
        visibility.setText(R.string.show_password);
        String fieldName = title.toLowerCase(Locale.ROOT);
        visibility.setContentDescription(getString(R.string.show_password) + " " + fieldName);
        clickable(visibility, Color.TRANSPARENT, 10, 0, () -> {
            boolean show = input.getTransformationMethod() instanceof PasswordTransformationMethod;
            int start = input.getSelectionStart();
            int end = input.getSelectionEnd();
            input.setTransformationMethod(show ? null : PasswordTransformationMethod.getInstance());
            if (start >= 0 && end >= 0) input.setSelection(start, end);
            String action = getString(show ? R.string.hide_password : R.string.show_password);
            visibility.setText(action);
            visibility.setContentDescription(action + " " + fieldName);
        });
        field.addView(visibility, new LinearLayout.LayoutParams(-2, -2));
        return field;
    }

    EditText privateField(LinearLayout into, String title, String hint, int inputType) {
        EditText input = field(into, title, hint, inputType);
        input.setImeOptions(input.getImeOptions() | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        return input;
    }

    private StateListDrawable fieldSurface() {
        StateListDrawable surface = new StateListDrawable();
        surface.addState(new int[]{android.R.attr.state_focused}, shape(WHITE, 13, GREEN));
        surface.addState(new int[0], shape(CARD, 13, RULE));
        return surface;
    }

    TextView action(String title, boolean primary, Runnable click) {
        int fill = primary ? GREEN : CARD;
        int stroke = primary ? 0 : RULE;
        TextView view = label(title, 15, primary ? WHITE : FOREST, MEDIUM);
        view.setGravity(Gravity.CENTER);
        view.setMinimumHeight(dp(52));
        view.setPadding(dp(12), dp(10), dp(12), dp(10));
        view.setLayoutParams(new LinearLayout.LayoutParams(-1, -2));
        clickable(view, fill, 13, stroke, click);
        return view;
    }

    LinearLayout menuItem(String symbol, String title, Runnable click) {
        LinearLayout item = row();
        item.setMinimumHeight(dp(60));
        item.setPadding(dp(10), dp(7), dp(10), dp(7));
        FrameLayout leading = new FrameLayout(this);
        leading.setBackground(shape(MINT, 12, 0));
        leading.addView(new Design.Mark(this, symbol, GREEN),
                new FrameLayout.LayoutParams(dp(21), dp(21), Gravity.CENTER));
        item.addView(leading, new LinearLayout.LayoutParams(dp(39), dp(39)));

        TextView caption = label(title, 15, INK, MEDIUM);
        caption.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        LinearLayout.LayoutParams text = new LinearLayout.LayoutParams(0, -2, 1);
        text.setMarginStart(dp(12));
        text.setMarginEnd(dp(8));
        item.addView(caption, text);
        item.addView(new Design.Mark(this, "chevron", MUTED), new LinearLayout.LayoutParams(dp(19), dp(19)));
        item.setContentDescription(title);
        clickable(item, Color.TRANSPARENT, 12, 0, click);
        return item;
    }

    void clickable(View view, int fill, int radius, int stroke, Runnable click) {
        int ripple = fill == GREEN || fill == FOREST ? 0x40ffffff : 0x26176049;
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(ripple),
                shape(fill, radius, stroke), shape(WHITE, radius, 0)));
        if (ValueAnimator.areAnimatorsEnabled()) {
            StateListAnimator press = new StateListAnimator();
            press.addState(new int[]{android.R.attr.state_pressed, android.R.attr.state_enabled}, scale(view, .983f, 90));
            press.addState(new int[0], scale(view, 1f, 150));
            view.setStateListAnimator(press);
        }
        view.setFocusable(true);
        view.setOnClickListener(v -> click.run());
    }

    private AnimatorSet scale(View view, float value, long duration) {
        AnimatorSet animation = new AnimatorSet();
        animation.playTogether(ObjectAnimator.ofFloat(view, View.SCALE_X, value),
                ObjectAnimator.ofFloat(view, View.SCALE_Y, value));
        animation.setDuration(duration);
        return animation;
    }

    GradientDrawable shape(int fill, int radius, int stroke) {
        GradientDrawable background = new GradientDrawable();
        background.setColor(fill);
        background.setCornerRadius(dp(radius));
        if (stroke != 0) background.setStroke(dp(1), stroke);
        return background;
    }

    void navigation(String selected, Runnable elections, Runnable receipts, Runnable account) {
        LinearLayout bar = row();
        bar.setBackground(shape(CARD, 20, RULE));
        bar.setElevation(dp(3));
        bar.setPadding(dp(5), dp(5), dp(5), dp(5));
        tab(bar, "vote", "Bầu chọn", selected, elections);
        tab(bar, "receipt", "Biên nhận", selected, receipts);
        tab(bar, "profile", "Tài khoản", selected, account);
        LinearLayout.LayoutParams dock = new LinearLayout.LayoutParams(-1, -2);
        dock.setMargins(dp(14), dp(5), dp(14), dp(8));
        root.addView(bar, dock);
    }

    private void tab(LinearLayout bar, String icon, String title, String selected, Runnable click) {
        boolean active = icon.equals(selected);
        LinearLayout item = column();
        item.setGravity(Gravity.CENTER);
        int tint = active ? FOREST : MUTED;
        LinearLayout.LayoutParams position = new LinearLayout.LayoutParams(0, -2, 1);
        position.leftMargin = dp(3);
        position.rightMargin = dp(3);
        item.setPadding(dp(4), dp(5), dp(4), dp(5));
        item.setMinimumHeight(dp(54));
        item.addView(new Design.Mark(this, icon, tint), new LinearLayout.LayoutParams(dp(22), dp(22)));
        TextView caption = label(title, 12, tint, active ? MEDIUM : Typeface.DEFAULT);
        caption.setGravity(Gravity.CENTER);
        caption.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        item.addView(caption);
        item.setContentDescription(title);
        item.setSelected(active);
        clickable(item, active ? MINT : Color.TRANSPARENT, 15, 0, click);
        bar.addView(item, position);
    }

    void notice(LinearLayout into, String icon, String title, String message, int tint, int fill) {
        LinearLayout card = panel(fill, 0, 14);
        LinearLayout top = row();
        top.addView(new Design.Mark(this, icon, tint), new LinearLayout.LayoutParams(dp(21), dp(21)));
        TextView label = label(title, 15, tint, MEDIUM);
        label.setPadding(dp(8), 0, 0, 0);
        top.addView(label, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(top);
        space(card, 4);
        paragraph(card, message);
        into.addView(card, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, -2));
    }

    void hideKeyboard() {
        View focus = getCurrentFocus();
        if (focus != null) {
            getSystemService(InputMethodManager.class).hideSoftInputFromWindow(focus.getWindowToken(), 0);
            focus.clearFocus();
        }
    }

    void message(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
