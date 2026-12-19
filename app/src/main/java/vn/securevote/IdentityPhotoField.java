package vn.securevote;

import android.annotation.SuppressLint;
import android.graphics.Bitmap;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import static vn.securevote.Design.*;

@SuppressLint("ViewConstructor")
final class IdentityPhotoField extends LinearLayout {
    private final TextView status;
    private final TextView pick;
    private final ImageView preview;
    private byte[] selected;

    IdentityPhotoField(MainActivity app) {
        super(app);
        setOrientation(VERTICAL);
        setPadding(app.dp(12), app.dp(12), app.dp(12), app.dp(12));
        setBackground(app.shape(CARD, 12, RULE));
        addView(app.label("Ảnh căn cước (bắt buộc)", 15, INK, MEDIUM));
        status = app.label("Chọn một ảnh để ban bầu cử xem khi duyệt hồ sơ.", 13, MUTED, MEDIUM);
        status.setAccessibilityLiveRegion(ACCESSIBILITY_LIVE_REGION_POLITE);
        addView(status);
        preview = new ImageView(app);
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setContentDescription("Xem trước ảnh căn cước");
        preview.setVisibility(GONE);
        addView(preview, new LayoutParams(-1, app.dp(150)));
        app.space(this, 8);
        pick = app.action("Chọn ảnh căn cước", false, () -> app.choosePortrait(this::useSelection));
        addView(pick);
    }

    private void useSelection(byte[] jpeg, Bitmap bitmap) {
        selected = jpeg;
        preview.setImageBitmap(bitmap);
        preview.setVisibility(VISIBLE);
        status.setText(R.string.identity_photo_ready);
        status.setTextColor(GREEN);
        pick.setText(R.string.identity_photo_replace);
    }

    byte[] selected() {
        return selected;
    }

    void requirePhoto() {
        status.setText(R.string.identity_photo_required);
        status.setTextColor(WINE);
        pick.requestFocus();
    }
}
