package vn.securevote;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.view.View;

final class Design {
    static final int PAPER = 0xfff3f5ee;
    static final int CARD = 0xfffdfefa;
    static final int INK = 0xff17332c;
    static final int MUTED = 0xff4b6459;
    static final int RULE = 0xffd6e3d9;
    static final int WINE = 0xff762f3e;
    static final int ROSE = 0xfff9eae8;
    static final int FOREST = 0xff103d33;
    static final int GREEN = 0xff176049;
    static final int MINT = 0xffe2f1e8;
    static final int TAN = 0xffe8eee3;
    static final int WHITE = Color.WHITE;
    static final Typeface SERIF = Typeface.create("serif", Typeface.NORMAL);
    static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);

    private Design() {}

    @SuppressLint("ViewConstructor")
    static final class Mark extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private final String name;
        private final int color;

        Mark(Context context, String name, int color) {
            super(context);
            this.name = name;
            this.color = color;
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float size = Math.min(getWidth(), getHeight()) / 24f;
            canvas.save();
            canvas.translate((getWidth() - 24 * size) / 2, (getHeight() - 24 * size) / 2);
            canvas.scale(size, size);
            paint.setColor(color);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(1.65f);
            paint.setStrokeJoin(Paint.Join.ROUND);
            paint.setStrokeCap(Paint.Cap.ROUND);
            switch (name) {
                case "vote":
                    canvas.drawRoundRect(3, 12, 21, 20, 1.5f, 1.5f, paint);
                    line(canvas, 8, 15, 16, 15);
                    path(canvas, 8, 12, 8, 5, 14, 3, 17, 12);
                    break;
                case "receipt":
                    path(canvas, 5, 3, 19, 3, 19, 21, 15.5f, 18, 12, 21, 8.5f, 18, 5, 21, 5, 3);
                    line(canvas, 9, 8, 15, 8);
                    line(canvas, 9, 12, 14, 12);
                    break;
                case "profile":
                    canvas.drawCircle(12, 7, 3.5f, paint);
                    canvas.drawArc(4, 12, 20, 25, 180, 180, false, paint);
                    break;
                case "arrow":
                    line(canvas, 4, 12, 20, 12);
                    path(canvas, 14, 6, 20, 12, 14, 18);
                    break;
                case "back":
                    line(canvas, 4, 12, 20, 12);
                    path(canvas, 10, 6, 4, 12, 10, 18);
                    break;
                case "chevron":
                    path(canvas, 9, 5, 16, 12, 9, 19);
                    break;
                case "lock":
                    canvas.drawRoundRect(5, 10, 19, 21, 2, 2, paint);
                    canvas.drawArc(8, 3, 16, 12, 180, 180, false, paint);
                    line(canvas, 8, 7, 8, 10);
                    line(canvas, 16, 7, 16, 10);
                    line(canvas, 12, 14, 12, 17);
                    break;
                case "edit":
                    path(canvas, 4, 20, 5, 15, 16, 4, 20, 8, 9, 19, 4, 20);
                    line(canvas, 14, 6, 18, 10);
                    break;
                case "key":
                    canvas.drawCircle(8, 8, 4.5f, paint);
                    line(canvas, 11.3f, 11.3f, 21, 21);
                    path(canvas, 15, 15, 17.5f, 12.5f);
                    path(canvas, 18, 18, 20.5f, 15.5f);
                    break;
                case "calendar":
                    canvas.drawRoundRect(3.5f, 5.5f, 20.5f, 20.5f, 2, 2, paint);
                    line(canvas, 4, 10, 20, 10);
                    line(canvas, 8, 3.5f, 8, 7);
                    line(canvas, 16, 3.5f, 16, 7);
                    break;
                case "check":
                    path(canvas, 5, 12, 10, 17, 20, 7);
                    break;
                case "shield":
                    path(canvas, 12, 3, 20, 6, 19, 14, 16, 18, 12, 21, 8, 18, 5, 14, 4, 6, 12, 3);
                    path(canvas, 8, 12, 11, 15, 16, 9);
                    break;
                case "device":
                    canvas.drawRoundRect(6, 2.5f, 18, 21.5f, 2.5f, 2.5f, paint);
                    line(canvas, 10, 17.5f, 14, 17.5f);
                    break;
                case "help":
                    canvas.drawCircle(12, 12, 9, paint);
                    path(canvas, 9, 8.5f, 10, 7, 13, 7, 15, 9, 14, 11, 12, 12, 12, 13.5f);
                    canvas.drawPoint(12, 17, paint);
                    break;
                default:
                    canvas.drawCircle(12, 12, 8, paint);
            }
            canvas.restore();
        }

        private void line(Canvas canvas, float x, float y, float endX, float endY) {
            canvas.drawLine(x, y, endX, endY, paint);
        }

        private void path(Canvas canvas, float... points) {
            path.rewind();
            path.moveTo(points[0], points[1]);
            for (int i = 2; i < points.length; i += 2) {
                path.lineTo(points[i], points[i + 1]);
            }
            canvas.drawPath(path, paint);
        }
    }
}
