package vn.securevote;

import android.annotation.SuppressLint;
import android.graphics.Bitmap;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import static vn.securevote.Design.*;

@SuppressLint("ViewConstructor")
final class PortraitField extends LinearLayout {
    private final TextView state;
    private final TextView pick;
    private final Avatar avatar;
    private byte[] selected;

    PortraitField(MainActivity app, String title, String guidance) {
        super(app);
        setOrientation(VERTICAL);
        setPadding(app.dp(12), app.dp(12), app.dp(12), app.dp(12));
        setBackground(app.shape(CARD, 12, RULE));
        LinearLayout heading = app.row();
        avatar = new Avatar(app, "");
        heading.addView(avatar, new LayoutParams(app.dp(60), app.dp(60)));
        LinearLayout labels = app.column();
        labels.setPadding(app.dp(11), 0, 0, 0);
        labels.addView(app.label(title, 15, INK, MEDIUM));
        state = app.label(guidance, 13, MUTED, android.graphics.Typeface.DEFAULT);
        state.setAccessibilityLiveRegion(ACCESSIBILITY_LIVE_REGION_POLITE);
        labels.addView(state);
        heading.addView(labels, new LayoutParams(0, -2, 1));
        addView(heading);
        app.space(this, 9);
        pick = app.action("Chọn ảnh chân dung", false, () -> app.choosePortrait(this::useSelection));
        addView(pick);
    }

    private void useSelection(byte[] jpeg, Bitmap preview) {
        selected = jpeg;
        avatar.show(preview);
        state.setText(R.string.portrait_ready);
        state.setTextColor(GREEN);
        pick.setText(R.string.portrait_replace);
    }

    byte[] selected() {
        return selected;
    }

    void existing(Bitmap preview) {
        if (selected == null) avatar.show(preview);
    }

    void requirePhoto() {
        state.setText(R.string.portrait_required);
        state.setTextColor(WINE);
        pick.requestFocus();
    }

    @SuppressLint("ViewConstructor")
    static final class Avatar extends FrameLayout {
        private final View placeholder;
        private final ImageView image;

        Avatar(ScreenActivity app, String initials) {
            super(app);
            setBackground(app.shape(TAN, 10, 0));
            setClipToOutline(true);
            setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
            if (initials.isEmpty()) {
                placeholder = new Design.Mark(app, "profile", GREEN);
                addView(placeholder, new FrameLayout.LayoutParams(app.dp(26), app.dp(26), Gravity.CENTER));
            } else {
                TextView letters = app.label(initials, 16, GREEN, SERIF);
                letters.setGravity(Gravity.CENTER);
                placeholder = letters;
                addView(placeholder, new FrameLayout.LayoutParams(-1, -1));
            }
            image = new ImageView(app);
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            image.setVisibility(GONE);
            addView(image, new FrameLayout.LayoutParams(-1, -1));
        }

        void show(Bitmap bitmap) {
            if (bitmap == null) return;
            image.setImageBitmap(bitmap);
            placeholder.setVisibility(GONE);
            image.setVisibility(VISIBLE);
        }
    }
}
