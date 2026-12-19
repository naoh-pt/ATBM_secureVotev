package vn.securevote.data;

import android.content.Context;
import android.content.pm.ApplicationInfo;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;

final class VoteApi {
    private static final int RESPONSE_LIMIT = 1024 * 1024;
    final String origin;

    VoteApi(Context context, String baseUrl) {
        URI uri = URI.create(baseUrl.trim()).normalize();
        boolean debug = (context.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        boolean localDevelopment = debug && "http".equalsIgnoreCase(uri.getScheme())
                && ("10.0.2.2".equals(uri.getHost()) || "127.0.0.1".equals(uri.getHost()));
        boolean https = "https".equalsIgnoreCase(uri.getScheme());
        if ((!https && !localDevelopment) || uri.getHost() == null || uri.getRawUserInfo() != null
                || uri.getRawQuery() != null || uri.getRawFragment() != null
                || (!"".equals(uri.getRawPath()) && !"/".equals(uri.getRawPath()))) {
            throw new IllegalArgumentException("Địa chỉ máy chủ phải là địa chỉ HTTPS hợp lệ.");
        }
        String scheme = uri.getScheme().toLowerCase(Locale.ROOT);
        String host = uri.getHost().toLowerCase(Locale.ROOT);
        int port = uri.getPort();
        boolean omitPort = port < 0 || (https && port == 443) || (localDevelopment && port == 80);
        origin = scheme + "://" + host + (omitPort ? "" : ":" + port);
    }

    JSONObject request(String method, String path, JSONObject body, String token) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) URI.create(origin + path).toURL().openConnection();
        try {
            connection.setRequestMethod(method);
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(12_000);
            boolean provisioningElection = method.equals("POST") && path.equals("/api/admin/elections");
            connection.setReadTimeout(provisioningElection ? 90_000 : 20_000);
            connection.setRequestProperty("Accept", "application/json");
            connection.setRequestProperty("Cache-Control", "no-store");
            connection.setRequestProperty("User-Agent", "PhongPhieu/2.7");
            connection.setRequestProperty("X-Vote-Ballot-Version", "4");
            connection.setRequestProperty("Connection", "close");
            if (token != null) {
                connection.setRequestProperty("Authorization", "Bearer " + token);
            }
            if (body != null) {
                byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                connection.setFixedLengthStreamingMode(payload.length);
                try (OutputStream output = connection.getOutputStream()) {
                    output.write(payload);
                }
            }

            int status = connection.getResponseCode();
            boolean success = status >= 200 && status < 300;
            String response = readBody(success ? connection.getInputStream() : connection.getErrorStream());
            if (success) {
                try {
                    return response.isEmpty() ? new JSONObject() : new JSONObject(response);
                } catch (JSONException invalidResponse) {
                    throw new ApiException(502, "invalid_response", "Phản hồi máy chủ chưa đúng định dạng.");
                }
            }

            String code = "request_failed";
            String message = "Máy chủ chưa thể xử lý yêu cầu. Hãy thử lại.";
            try {
                JSONObject error = new JSONObject(response).optJSONObject("error");
                if (error != null) {
                    code = error.optString("code", code);
                    message = error.optString("message", message);
                }
            } catch (JSONException ignored) {
                // Keep server error pages out of the UI.
            }
            throw new ApiException(status, code, message);
        } catch (ApiException error) {
            throw error;
        } catch (SSLHandshakeException | SSLPeerUnverifiedException error) {
            throw new IOException("Không xác minh được kết nối bảo mật với máy chủ.", error);
        } catch (SocketTimeoutException error) {
            throw new IOException("Máy chủ mất quá nhiều thời gian để phản hồi. Hãy thử lại.", error);
        } catch (IOException error) {
            throw new IOException("Không thể hoàn tất kết nối với máy chủ. Hãy kiểm tra mạng và thử lại.", error);
        } finally {
            connection.disconnect();
        }
    }

    private static String readBody(InputStream stream) throws IOException {
        if (stream == null) {
            return "";
        }
        try (InputStream input = stream; ByteArrayOutputStream response = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int bytes;
            while ((bytes = input.read(buffer)) != -1) {
                if (response.size() + bytes > RESPONSE_LIMIT) {
                    throw new IOException("Phản hồi máy chủ vượt quá kích thước cho phép.");
                }
                response.write(buffer, 0, bytes);
            }
            return response.toString(StandardCharsets.UTF_8.name());
        }
    }
}
