package vn.securevote.data;

import android.content.ContentResolver;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorSpace;
import android.graphics.ImageDecoder;
import android.graphics.Rect;
import android.net.Uri;
import android.util.Size;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;

import vn.securevote.security.WireEncoding;

public final class Portraits {
    private static final int MAX_INPUT_BYTES = 12 * 1024 * 1024;
    private static final int MAX_INPUT_SIDE = 16_384;
    private static final long MAX_INPUT_PIXELS = 50_000_000;
    private static final int TARGET_SIDE = 640;
    private static final int MAX_JPEG_SIDE = 1_024;
    private static final int MAX_JPEG_BYTES = 120 * 1_024;
    private static final int[] JPEG_QUALITIES = {84, 74, 64};

    private Portraits() {}

    public static byte[] prepare(Context context, Uri uri) throws IOException {
        if (uri == null || !ContentResolver.SCHEME_CONTENT.equals(uri.getScheme())) {
            throw new IOException("Hãy chọn ảnh từ trình chọn tệp của Android.");
        }

        return normalize(readImage(context.getContentResolver(), uri));
    }

    private static byte[] normalize(byte[] source) throws IOException {
        Bitmap decoded;
        try {
            decoded = ImageDecoder.decodeBitmap(ImageDecoder.createSource(ByteBuffer.wrap(source)),
                    Portraits::configureDecoder);
        } catch (InvalidImage error) {
            throw new IOException(error.getMessage());
        } catch (IOException | IllegalArgumentException error) {
            throw new IOException("Không đọc được ảnh. Hãy chọn một ảnh khác.", error);
        }

        try {
            // ImageDecoder applies image orientation. Drawing pixels into a new bitmap
            // drops source metadata and gives transparent images a neutral background.
            Bitmap clean = Bitmap.createBitmap(decoded.getWidth(), decoded.getHeight(), Bitmap.Config.ARGB_8888);
            try {
                Canvas canvas = new Canvas(clean);
                canvas.drawColor(Color.WHITE);
                canvas.drawBitmap(decoded, null, new Rect(0, 0, clean.getWidth(), clean.getHeight()), null);
                return compressJpeg(clean);
            } finally {
                clean.recycle();
            }
        } finally {
            decoded.recycle();
        }
    }

    public static String encode(byte[] jpeg) throws IOException {
        validateJpeg(jpeg);
        return WireEncoding.encode(jpeg);
    }

    public static Bitmap decode(byte[] jpeg) throws IOException {
        validateJpeg(jpeg);
        Bitmap image = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
        if (image == null) {
            throw new IOException("Không thể hiển thị ảnh chân dung.");
        }
        return image;
    }

    static byte[] decodeResponse(String encoded) throws IOException {
        if (encoded.length() > MAX_JPEG_BYTES * 4 / 3) {
            throw new IOException("Ảnh chân dung từ máy chủ vượt quá kích thước cho phép.");
        }
        byte[] jpeg;
        try {
            jpeg = WireEncoding.decode(encoded);
        } catch (IllegalArgumentException error) {
            throw new IOException("Ảnh chân dung từ máy chủ chưa đúng định dạng.", error);
        }
        validateJpeg(jpeg);
        return jpeg;
    }

    private static byte[] readImage(ContentResolver resolver, Uri uri) throws IOException {
        try (InputStream input = resolver.openInputStream(uri);
             ByteArrayOutputStream data = new ByteArrayOutputStream()) {
            if (input == null) {
                throw new IOException("Không mở được ảnh đã chọn. Hãy chọn lại ảnh.");
            }
            byte[] buffer = new byte[16_384];
            int count;
            while ((count = input.read(buffer)) != -1) {
                if (data.size() > MAX_INPUT_BYTES - count) {
                    throw new InvalidImage("Ảnh đã chọn lớn hơn 12 MB. Hãy chọn ảnh nhỏ hơn.");
                }
                data.write(buffer, 0, count);
            }
            return data.toByteArray();
        } catch (InvalidImage error) {
            throw new IOException(error.getMessage());
        } catch (IOException | SecurityException error) {
            throw new IOException("Không mở được ảnh đã chọn. Hãy chọn lại ảnh.", error);
        }
    }

    private static void configureDecoder(ImageDecoder decoder, ImageDecoder.ImageInfo info,
                                         ImageDecoder.Source source) {
        String mimeType = info.getMimeType();
        if (mimeType == null || !supportedType(mimeType) || info.isAnimated()) {
            throw new InvalidImage("Hãy chọn ảnh tĩnh định dạng JPEG, PNG, WebP hoặc HEIC.");
        }
        Size original = info.getSize();
        int width = original.getWidth();
        int height = original.getHeight();
        int longest = Math.max(width, height);
        if (width < 1 || height < 1 || longest > MAX_INPUT_SIDE || (long) width * height > MAX_INPUT_PIXELS) {
            throw new InvalidImage("Độ phân giải ảnh vượt giới hạn. Hãy chọn ảnh nhỏ hơn.");
        }

        decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
        decoder.setTargetColorSpace(ColorSpace.get(ColorSpace.Named.SRGB));
        if (longest > TARGET_SIDE) {
            float scale = (float) TARGET_SIDE / longest;
            decoder.setTargetSize(Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale)));
        }
    }

    private static boolean supportedType(String mimeType) {
        switch (mimeType) {
            case "image/jpeg":
            case "image/png":
            case "image/webp":
            case "image/heic":
            case "image/heif":
                return true;
            default:
                return false;
        }
    }

    private static byte[] compressJpeg(Bitmap clean) throws IOException {
        Bitmap thumbnail = clean;
        try (ByteArrayOutputStream jpeg = new ByteArrayOutputStream(48 * 1_024)) {
            for (int attempt = 0; attempt < 3; attempt++) {
                for (int quality : JPEG_QUALITIES) {
                    jpeg.reset();
                    if (!thumbnail.compress(Bitmap.CompressFormat.JPEG, quality, jpeg)) {
                        throw new IOException("Không thể xử lý ảnh chân dung. Hãy chọn ảnh khác.");
                    }
                    if (jpeg.size() <= MAX_JPEG_BYTES) {
                        return jpeg.toByteArray();
                    }
                }
                if (attempt == 2) {
                    break;
                }
                Bitmap smaller = Bitmap.createScaledBitmap(thumbnail,
                        Math.max(1, thumbnail.getWidth() * 3 / 4), Math.max(1, thumbnail.getHeight() * 3 / 4), true);
                if (thumbnail != clean && thumbnail != smaller) {
                    thumbnail.recycle();
                }
                thumbnail = smaller;
            }
        } finally {
            if (thumbnail != clean) {
                thumbnail.recycle();
            }
        }
        throw new IOException("Ảnh đã xử lý vẫn vượt quá dung lượng cho phép. Hãy chọn ảnh khác.");
    }

    private static void validateJpeg(byte[] jpeg) throws IOException {
        if (jpeg == null || jpeg.length == 0 || jpeg.length > MAX_JPEG_BYTES) {
            throw new IOException("Cần ảnh chân dung dạng JPEG, dung lượng tối đa 120 KB.");
        }
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length, bounds);
        if (!"image/jpeg".equals(bounds.outMimeType) || bounds.outWidth < 1 || bounds.outHeight < 1
                || bounds.outWidth > MAX_JPEG_SIDE || bounds.outHeight > MAX_JPEG_SIDE) {
            throw new IOException("Ảnh chân dung chưa đúng định dạng hoặc độ phân giải.");
        }
    }

    private static final class InvalidImage extends RuntimeException {
        private static final long serialVersionUID = 1L;

        InvalidImage(String message) {
            super(message);
        }
    }
}
