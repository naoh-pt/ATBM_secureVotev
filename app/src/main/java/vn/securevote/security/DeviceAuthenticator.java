package vn.securevote.security;

import android.app.Activity;
import android.content.Context;
import android.content.pm.PackageManager;
import android.content.pm.SigningInfo;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.CancellationSignal;
import android.os.Debug;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.security.keystore.KeyProperties;

import java.io.File;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

public final class DeviceAuthenticator {
    private static final String PROVIDER = "AndroidKeyStore";

    private DeviceAuthenticator() {}

    public interface Callback {
        void onSuccess(byte[] signature);
        void onError(String message);
    }

    public static String availability(Context context) {
        if (Build.VERSION.SDK_INT < 29) {
            return null;
        }
        BiometricManager manager = context.getSystemService(BiometricManager.class);
        if (manager == null) {
            return "Thiết bị không cung cấp xác thực sinh trắc học.";
        }
        int status = Build.VERSION.SDK_INT >= 30
                ? manager.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                : manager.canAuthenticate();
        switch (status) {
            case BiometricManager.BIOMETRIC_SUCCESS:
                return null;
            case BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED:
                return "Hãy đăng ký vân tay hoặc khuôn mặt trong cài đặt bảo mật Android.";
            case BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE:
                return "Thiết bị chưa có cảm biến sinh trắc học đáp ứng yêu cầu. Bạn có thể gửi yêu cầu hỗ trợ.";
            default:
                return "Sinh trắc học tạm thời không khả dụng. Hãy thử lại hoặc gửi yêu cầu hỗ trợ.";
        }
    }

    public static synchronized String publicKey(Context context, String scope) throws Exception {
        String availability = availability(context);
        if (availability != null) {
            throw new IllegalStateException(availability);
        }
        String alias = alias(scope);
        KeyStore store = loadStore();
        if (store.containsAlias(alias)) {
            return WireEncoding.encode(store.getCertificate(alias).getPublicKey().getEncoded());
        }

        KeyGenParameterSpec.Builder parameters = new KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_SIGN | KeyProperties.PURPOSE_VERIFY)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                .setInvalidatedByBiometricEnrollment(true);
        if (Build.VERSION.SDK_INT >= 30) {
            parameters.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG);
        } else {
            parameters.setUserAuthenticationValidityDurationSeconds(-1);
        }
        KeyPairGenerator generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER);
        generator.initialize(parameters.build());
        return WireEncoding.encode(generator.generateKeyPair().getPublic().getEncoded());
    }

    public static CancellationSignal authenticate(Activity activity, String scope, String title, byte[] message,
                                                   Callback callback) {
        CancellationSignal cancellation = new CancellationSignal();
        AtomicBoolean completed = new AtomicBoolean();
        try {
            Signature operation = signingOperation(loadStore(), alias(scope));
            BiometricPrompt.Builder builder = new BiometricPrompt.Builder(activity)
                    .setTitle(title)
                    .setSubtitle("Xác nhận bằng sinh trắc học trên thiết bị")
                    .setNegativeButton("Hủy", activity.getMainExecutor(), (dialog, choice) -> {
                        if (completed.compareAndSet(false, true)) {
                            callback.onError("Bạn đã hủy xác thực sinh trắc học.");
                        }
                    });
            if (Build.VERSION.SDK_INT >= 30) {
                builder.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG);
            }
            builder.build().authenticate(new BiometricPrompt.CryptoObject(operation), cancellation,
                    activity.getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            if (!completed.compareAndSet(false, true)) {
                                return;
                            }
                            BiometricPrompt.CryptoObject cryptoObject = result.getCryptoObject();
                            Signature authenticated = cryptoObject == null ? null : cryptoObject.getSignature();
                            if (authenticated == null) {
                                callback.onError("Thiết bị không trả về phiên xác thực mật mã.");
                                return;
                            }
                            try {
                                authenticated.update(message);
                                callback.onSuccess(authenticated.sign());
                            } catch (Exception error) {
                                callback.onError("Không thể ký yêu cầu xác thực. Hãy đăng nhập lại hoặc gửi yêu cầu hỗ trợ.");
                            }
                        }

                        @Override
                        public void onAuthenticationError(int code, CharSequence message) {
                            if (!completed.compareAndSet(false, true)) {
                                return;
                            }
                            if (code == BiometricPrompt.BIOMETRIC_ERROR_LOCKOUT
                                    || code == BiometricPrompt.BIOMETRIC_ERROR_LOCKOUT_PERMANENT) {
                                callback.onError("Sinh trắc học đang bị khóa. Hãy làm theo hướng dẫn của Android hoặc gửi yêu cầu hỗ trợ.");
                                return;
                            }
                            callback.onError(message == null ? "Xác thực sinh trắc học chưa hoàn tất." : message.toString());
                        }
                    });
        } catch (KeyPermanentlyInvalidatedException invalidated) {
            try {
                deleteKey(scope);
                callback.onError("Khóa thiết bị đã hết hiệu lực khi sinh trắc học thay đổi. Hãy đăng nhập lại hoặc yêu cầu cấp mã kích hoạt.");
            } catch (Exception error) {
                callback.onError("Không thể thay khóa thiết bị. Hãy gửi yêu cầu hỗ trợ.");
            }
        } catch (Exception error) {
            callback.onError("Không thể mở xác thực sinh trắc học. Hãy kiểm tra cài đặt hoặc gửi yêu cầu hỗ trợ.");
        }
        return cancellation;
    }

    public static List<String> riskSignals() {
        List<String> signals = new ArrayList<>();
        if (Debug.isDebuggerConnected() || Debug.waitingForDebugger()) {
            signals.add("Trình gỡ lỗi đang kết nối.");
        }
        if ((Build.TAGS != null && Build.TAGS.contains("test-keys"))
                || new File("/system/bin/su").exists() || new File("/system/xbin/su").exists()) {
            signals.add("Thiết bị có dấu hiệu chạy bản hệ điều hành đã chỉnh sửa.");
        }
        return signals;
    }

    public static List<String> riskSignals(Context context, String expectedSignerSha256) {
        List<String> signals = riskSignals();
        if (expectedSignerSha256.trim().isEmpty()) {
            return signals;
        }
        try {
            byte[] expected = certificateDigest(expectedSignerSha256);
            SigningInfo signing = context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), PackageManager.GET_SIGNING_CERTIFICATES).signingInfo;
            if (signing == null || signing.getApkContentsSigners() == null) {
                signals.add("Không đọc được chứng thư ký của ứng dụng.");
                return signals;
            }
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            for (android.content.pm.Signature signer : signing.getApkContentsSigners()) {
                if (MessageDigest.isEqual(expected, digest.digest(signer.toByteArray()))) {
                    return signals;
                }
            }
            signals.add("Chứng thư ký ứng dụng khác với chứng thư đã cấu hình.");
        } catch (Exception error) {
            signals.add("Tạm thời không kiểm tra được chứng thư ký ứng dụng.");
        }
        return signals;
    }

    private static byte[] certificateDigest(String configured) {
        String hex = configured.trim();
        if (!hex.matches("[0-9A-Fa-f]{64}")) {
            throw new IllegalArgumentException("Invalid signer certificate fingerprint");
        }
        byte[] digest = new byte[32];
        for (int index = 0; index < digest.length; index++) {
            int high = Character.digit(hex.charAt(index * 2), 16);
            int low = Character.digit(hex.charAt(index * 2 + 1), 16);
            digest[index] = (byte) ((high << 4) | low);
        }
        return digest;
    }

    private static String alias(String scope) {
        String normalized = scope.trim().toLowerCase(Locale.ROOT);
        return "secure-vote-device-v1-" + WireEncoding.identifier(normalized);
    }

    private static synchronized void deleteKey(String scope) throws Exception {
        loadStore().deleteEntry(alias(scope));
    }

    private static KeyStore loadStore() throws Exception {
        KeyStore store = KeyStore.getInstance(PROVIDER);
        store.load(null);
        return store;
    }

    private static Signature signingOperation(KeyStore store, String alias) throws Exception {
        PrivateKey key = (PrivateKey) store.getKey(alias, null);
        if (key == null) {
            throw new IllegalStateException("Device key is unavailable");
        }
        Signature signature = Signature.getInstance("SHA256withECDSA");
        signature.initSign(key);
        return signature;
    }
}
