package vn.securevote.data;

import android.app.Activity;
import android.content.Context;
import android.os.Build;
import android.os.CancellationSignal;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;
import java.util.Set;

import vn.securevote.security.BallotCrypto;
import vn.securevote.security.DeviceAuthenticator;
import vn.securevote.security.SecureStore;
import vn.securevote.security.WireEncoding;

public final class VoteRepository {
    private static final long SESSION_IDLE_MILLIS = 5 * 60 * 1000L;
    private static final String SESSION = "session";
    private static final String LAST_ACCOUNT = "last-account";
    private static final String[] VOTER_PROFILE_FIELDS = {"phone", "birth_date", "affiliation"};
    private final Context context;
    private final VoteApi api;
    private final SecureStore store;
    private volatile JSONObject session;
    private volatile long idleDeadline;

    public VoteRepository(Context context, String baseUrl) {
        this.context = context.getApplicationContext();
        api = new VoteApi(context, baseUrl);
        store = new SecureStore(context, api.origin);
    }

    public static final class Challenge {
        public final String id;
        public final String email;
        public final byte[] nonce;
        private final String keyScope;

        private Challenge(String id, String email, byte[] nonce, String keyScope) {
            this.id = id;
            this.email = email;
            this.nonce = nonce.clone();
            this.keyScope = keyScope;
        }
    }

    public JSONObject register(String email, String password, String name, String citizenId,
                               byte[] identityPhoto, byte[] portrait, JSONObject details)
            throws Exception {
        JSONObject body = passwordBody(email, password).put("full_name", name.trim())
                .put("citizen_id", citizenId).put("identity_photo", Portraits.encode(identityPhoto));
        if (portrait != null) body.put("portrait", Portraits.encode(portrait));
        copyVoterDetails(details, body);
        return api.request("POST", "/api/auth/register", body, null);
    }

    public Challenge passwordLogin(String email, String password, String enrollmentCode) throws Exception {
        String normalized = normalizeEmail(email);
        String keyScope = api.origin + "/" + normalized;
        JSONObject body = passwordBody(normalized, password)
                .put("device_public_key", DeviceAuthenticator.publicKey(context, keyScope))
                .put("device_name", Build.MODEL == null ? "Android" : Build.MODEL);
        if (enrollmentCode != null && !enrollmentCode.trim().isEmpty()) {
            body.put("enrollment_code", enrollmentCode.trim());
        }
        JSONObject challenge = api.request("POST", "/api/auth/challenge", body, null);
        return parseChallenge(challenge, normalized);
    }

    public String lastEmail() throws Exception {
        JSONObject remembered = store.read(LAST_ACCOUNT);
        return remembered == null ? "" : remembered.optString("email");
    }

    public boolean canUseBiometrics(String email) throws Exception {
        return !email.trim().isEmpty() && store.read(deviceGrantName(email)) != null;
    }

    public synchronized Challenge beginBiometricLogin(String email) throws Exception {
        String normalized = normalizeEmail(email);
        JSONObject grant = store.read(deviceGrantName(normalized));
        if (grant == null) throw new IllegalArgumentException("Hãy đăng nhập bằng mật khẩu để xác minh thiết bị trước.");
        JSONObject body = new JSONObject().put("email", normalized).put("device_grant", grant.getString("token"));
        try {
            return parseChallenge(api.request("POST", "/api/auth/returning-device", body, null), normalized);
        } catch (ApiException error) {
            if ("device_login_required".equals(error.code)) store.delete(deviceGrantName(normalized));
            throw error;
        }
    }

    private Challenge parseChallenge(JSONObject challenge, String email) throws Exception {
        byte[] nonce = WireEncoding.decode(challenge.getString("nonce"));
        if (nonce.length != 32) {
            throw new IllegalStateException("Máy chủ trả về yêu cầu xác thực không hợp lệ.");
        }
        return new Challenge(challenge.getString("challenge_id"), email, nonce, api.origin + "/" + email);
    }

    public CancellationSignal authenticate(Activity activity, Challenge challenge, DeviceAuthenticator.Callback callback) {
        return DeviceAuthenticator.authenticate(activity, challenge.keyScope, "Xác minh cử tri", challenge.nonce.clone(), callback);
    }

    public synchronized JSONObject completeLogin(Challenge challenge, byte[] signature) throws Exception {
        JSONObject body = new JSONObject().put("challenge_id", challenge.id)
                .put("signature", WireEncoding.encode(signature));
        return saveSession(api.request("POST", "/api/auth/verify", body, null), true);
    }

    public JSONObject currentUser() {
        JSONObject active = session;
        return active == null ? null : active.optJSONObject("user");
    }

    public long remainingSessionMillis() {
        return Math.max(0, idleDeadline - SystemClock.elapsedRealtime());
    }

    public void recordInteraction() {
        long moment = SystemClock.elapsedRealtime();
        if (session != null && moment < idleDeadline) idleDeadline = moment + SESSION_IDLE_MILLIS;
    }

    public synchronized void logout() throws Exception {
        session = null;
        idleDeadline = 0;
        JSONObject saved = store.read(SESSION);
        store.delete(SESSION);
        if (saved != null) {
            api.request("POST", "/api/auth/logout",
                    new JSONObject().put("refresh_token", saved.getString("refresh_token")), null);
        }
    }

    public synchronized JSONArray elections() throws Exception {
        return withSession("GET", "/api/elections", null, true).getJSONArray("elections");
    }

    public synchronized JSONObject election(String id) throws Exception {
        return withSession("GET", electionPath(id), null, true);
    }

    public byte[] candidatePortrait(String electionId, String candidateId) throws Exception {
        return portrait(electionPath(electionId) + "/candidates/" + segment(candidateId) + "/portrait", false);
    }

    public synchronized JSONArray devices() throws Exception {
        return withSession("GET", "/api/auth/devices", null, true).getJSONArray("devices");
    }

    public synchronized void revokeDevice(String id) throws Exception {
        withSession("DELETE", "/api/auth/devices/" + segment(id), null, true);
    }

    public synchronized JSONObject profile() throws Exception {
        return withSession("GET", "/api/auth/profile", null, true);
    }

    public synchronized JSONObject updateProfile(String fullName) throws Exception {
        return updateProfile(fullName, null);
    }

    public synchronized JSONObject updateProfile(String fullName, byte[] portrait) throws Exception {
        return updateProfile(fullName, portrait, null);
    }

    public synchronized JSONObject updateProfile(String fullName, byte[] portrait, JSONObject details)
            throws Exception {
        JSONObject body = new JSONObject();
        if (fullName != null) {
            body.put("full_name", fullName.trim());
        }
        if (portrait != null) {
            body.put("portrait", Portraits.encode(portrait));
        }
        copyVoterDetails(details, body);
        if (body.length() == 0) {
            throw new IllegalArgumentException("Hãy chọn một thông tin hồ sơ để cập nhật.");
        }
        JSONObject user = sessionUser(withSession("PUT", "/api/auth/profile", body, true));
        session = new JSONObject(session.toString()).put("user", user);
        return user;
    }

    public synchronized byte[] profilePortrait() throws Exception {
        return portrait("/api/auth/profile/portrait", true);
    }

    public synchronized byte[] voterPortrait(String voterId) throws Exception {
        return portrait("/api/admin/voters/" + segment(voterId) + "/portrait", true);
    }

    public synchronized JSONObject voterProfile(String voterId) throws Exception {
        return withSession("GET", "/api/admin/voters/" + segment(voterId) + "/profile", null, true);
    }

    public synchronized byte[] voterIdentityPhoto(String voterId) throws Exception {
        return portrait("/api/admin/voters/" + segment(voterId) + "/identity-photo", true);
    }

    public synchronized JSONObject adminCandidateProfile(String electionId, String candidateId) throws Exception {
        String path = "/api/admin/elections/" + segment(electionId) + "/candidates/"
                + segment(candidateId) + "/profile";
        return withSession("GET", path, null, true);
    }

    private byte[] portrait(String path, boolean authenticated) throws Exception {
        try {
            JSONObject response = authenticated ? withSession("GET", path, null, true)
                    : api.request("GET", path, null, null);
            return Portraits.decodeResponse(response.getString("portrait"));
        } catch (ApiException error) {
            if (error.status == 404 && error.code.equals("portrait_not_found")) {
                return null;
            }
            throw error;
        }
    }

    public synchronized void changePassword(String currentPassword, String newPassword) throws Exception {
        JSONObject credentials = new JSONObject().put("current_password", currentPassword)
                .put("new_password", newPassword);
        withSession("POST", "/api/auth/password", credentials, true);
        session = null;
        store.delete(SESSION);
    }

    public JSONObject support(String email, String password, String electionId, String category,
                              String message) throws Exception {
        JSONObject body = passwordBody(email, password).put("category", category).put("message", message.trim());
        if (electionId != null && !electionId.trim().isEmpty()) {
            body.put("election_id", electionId);
        }
        return api.request("POST", "/api/support", body, null);
    }

    public JSONArray supportRequests(String email, String password) throws Exception {
        return api.request("POST", "/api/support/status", passwordBody(email, password), null)
                .getJSONArray("requests");
    }

    public synchronized JSONObject adminRequest(String method, String path, JSONObject body) throws Exception {
        if (!path.startsWith("/api/admin/") || !path.matches("/api/admin/[A-Za-z0-9_/-]+")
                || !method.matches("GET|POST|PUT|PATCH|DELETE")) {
            throw new IllegalArgumentException("Đường dẫn quản trị không hợp lệ.");
        }
        return withSession(method, path, body, true);
    }

    public boolean hasPendingVote(String electionId) throws Exception {
        JSONObject vote = localVote(electionId);
        return vote != null && !vote.has("receipt");
    }

    public JSONObject localReceipt(String electionId) throws Exception {
        JSONObject vote = localVote(electionId);
        return vote == null ? null : vote.optJSONObject("receipt");
    }

    public static final class VoteApproval {
        private final String electionId;
        private final String recordName;
        private final JSONObject vote;
        private final Challenge challenge;
        public final JSONObject completedResult;

        private VoteApproval(String electionId, String recordName, JSONObject vote, Challenge challenge,
                             JSONObject completedResult) {
            this.electionId = electionId;
            this.recordName = recordName;
            this.vote = vote;
            this.challenge = challenge;
            this.completedResult = completedResult;
        }
    }

    public synchronized VoteApproval prepareVote(JSONObject election, Set<String> selections) throws Exception {
        String id = election.getString("id");
        BallotDefinition ballot = new BallotDefinition(election);
        if (!ballot.allows(selections)) {
            throw new IllegalArgumentException("Lựa chọn vượt giới hạn hoặc không còn trong lá phiếu.");
        }
        String name = voteRecordName(id);
        JSONObject vote = store.read(name);
        if (vote == null) {
            JSONObject envelope = BallotCrypto.seal(id, selections, ballot.multiple(), election.getString("encryption_key"));
            vote = new JSONObject().put("envelope", envelope);
        }
        return prepareApproval(id, name, vote);
    }

    public synchronized VoteApproval prepareRetry(String electionId) throws Exception {
        String name = voteRecordName(electionId);
        JSONObject vote = store.read(name);
        if (vote == null) {
            throw new ApiException(404, "vote_not_found", "Thiết bị chưa có phiếu đang chờ xác nhận.");
        }
        return prepareApproval(electionId, name, vote);
    }

    private VoteApproval prepareApproval(String id, String name, JSONObject vote) throws Exception {
        if (vote.has("receipt")) return new VoteApproval(id, name, vote, null, vote.getJSONObject("receipt"));
        JSONObject response;
        try {
            response = withSession("POST", electionPath(id) + "/ballot-authorization", new JSONObject(), true);
        } catch (ApiException error) {
            if (error.status == 404 && "http_error".equals(error.code)) {
                throw new ApiException(409, "ballot_backend_update_required",
                        "Máy chủ chưa hỗ trợ xác thực phiếu. Hãy khởi động lại backend V2.6.0.");
            }
            discardRejectedVote(name, error);
            throw error;
        }
        if ("already_submitted".equals(response.optString("status"))) {
            store.delete(name);
            return new VoteApproval(id, name, vote, null, response);
        }
        return new VoteApproval(id, name, vote, parseChallenge(response, currentUser().getString("email")), null);
    }

    public CancellationSignal authenticateVote(Activity activity, VoteApproval approval, DeviceAuthenticator.Callback callback)
            throws Exception {
        Challenge challenge = approval.challenge;
        byte[] message = BallotCrypto.authorizationMessage(approval.electionId, challenge.id, challenge.nonce,
                approval.vote.getJSONObject("envelope"));
        return DeviceAuthenticator.authenticate(activity, challenge.keyScope, "Xác thực gửi phiếu", message, callback);
    }

    public JSONObject verifyReceipt(String electionId, String receipt) throws Exception {
        String compact = receipt.replaceAll("[\\s-]", "").toUpperCase(Locale.ROOT);
        if (!compact.matches("[0-9A-HJKMNP-TV-Z]{10}")) {
            throw new IllegalArgumentException("Nhập mã biên nhận gồm 10 ký tự.");
        }
        return api.request("GET", electionPath(electionId) + "/ballots/" + segment(compact), null, null);
    }

    public synchronized JSONObject sendVote(VoteApproval approval, byte[] signature) throws Exception {
        String id = approval.electionId;
        String name = approval.recordName;
        if (remainingSessionMillis() == 0 || !name.equals(voteRecordName(id))) throw sessionRequired();
        JSONObject existing = store.read(name);
        if (existing != null && existing.has("receipt")) return existing.getJSONObject("receipt");
        JSONObject proof = new JSONObject().put("challenge_id", approval.challenge.id).put("signature", WireEncoding.encode(signature));
        JSONObject body = new JSONObject(approval.vote.getJSONObject("envelope").toString()).put("authorization", proof);
        store.write(name, approval.vote);
        JSONObject result;
        try {
            result = withSession("POST", electionPath(id) + "/ballots", body, true);
        } catch (ApiException error) {
            discardRejectedVote(name, error);
            throw error;
        }
        if ("already_submitted".equals(result.optString("status"))) {
            store.delete(name);
        } else if ("accepted".equals(result.optString("status")) && !result.optString("receipt").isEmpty()) {
            store.write(name, new JSONObject().put("receipt", result));
        } else {
            throw new IllegalStateException("Máy chủ trả về trạng thái phiếu không hợp lệ.");
        }
        return result;
    }

    private void discardRejectedVote(String name, ApiException error) {
        if ("election_not_open".equals(error.code) || "eligibility_required".equals(error.code)
                || "invalid_envelope".equals(error.code) || "ballot_update_required".equals(error.code)) {
            store.delete(name);
        }
    }

    private JSONObject localVote(String electionId) throws Exception {
        JSONObject user = currentUser();
        if (user == null) {
            return null;
        }
        String userId = user.getString("id");
        JSONObject vote = store.read(voteRecordName(userId, electionId));
        JSONObject active = currentUser();
        return active != null && userId.equals(active.optString("id")) ? vote : null;
    }

    private String voteRecordName(String electionId) throws Exception {
        JSONObject user = currentUser();
        if (user == null) {
            throw sessionRequired();
        }
        return voteRecordName(user.getString("id"), electionId);
    }

    private static String voteRecordName(String userId, String electionId) {
        return "vote/" + userId + "/" + segment(electionId);
    }

    private JSONObject withSession(String method, String path, JSONObject body, boolean required) throws Exception {
        JSONObject active = session;
        if (active == null || remainingSessionMillis() == 0) {
            if (required) {
                throw sessionRequired();
            }
            return api.request(method, path, body, null);
        }
        try {
            return api.request(method, path, body, active.getString("access_token"));
        } catch (ApiException error) {
            if (error.status != 401 || !error.code.equals("invalid_session")) {
                throw error;
            }
            if (refresh(active.getString("refresh_token")) == null) {
                if (required) {
                    throw sessionRequired();
                }
                return api.request(method, path, body, null);
            }
            return api.request(method, path, body, session.getString("access_token"));
        }
    }

    private JSONObject refresh(String refreshToken) throws Exception {
        if (remainingSessionMillis() == 0) return null;
        try {
            JSONObject result = api.request("POST", "/api/auth/refresh",
                    new JSONObject().put("refresh_token", refreshToken), null);
            JSONObject user = saveSession(result, false);
            return remainingSessionMillis() > 0 ? user : null;
        } catch (ApiException error) {
            if (error.status != 401) {
                throw error;
            }
            session = null;
            idleDeadline = 0;
            store.delete(SESSION);
            return null;
        }
    }

    private JSONObject saveSession(JSONObject result, boolean newLogin) throws Exception {
        JSONObject user = sessionUser(result.getJSONObject("user"));
        String refreshToken = result.getString("refresh_token");
        JSONObject active = new JSONObject().put("access_token", result.getString("access_token"))
                .put("refresh_token", refreshToken).put("user", user);
        String email = user.getString("email");
        if (result.has("device_grant")) {
            store.write(deviceGrantName(email), new JSONObject().put("token", result.getString("device_grant")));
        }
        store.write(LAST_ACCOUNT, new JSONObject().put("email", email));
        store.write(SESSION, new JSONObject().put("refresh_token", refreshToken));
        if (newLogin) idleDeadline = SystemClock.elapsedRealtime() + SESSION_IDLE_MILLIS;
        session = active;
        return user;
    }

    private static JSONObject sessionUser(JSONObject user) throws JSONException {
        return new JSONObject().put("id", user.getString("id")).put("email", user.getString("email"))
                .put("full_name", user.getString("full_name")).put("role", user.getString("role"))
                .put("status", user.getString("status")).put("has_portrait", user.optBoolean("has_portrait"));
    }

    private static ApiException sessionRequired() {
        return new ApiException(401, "session_required", "Hãy đăng nhập để tiếp tục.");
    }

    private static JSONObject passwordBody(String email, String password) throws Exception {
        return new JSONObject().put("email", normalizeEmail(email)).put("password", password);
    }

    private static void copyVoterDetails(JSONObject details, JSONObject target) throws JSONException {
        if (details == null) {
            return;
        }
        for (String field : VOTER_PROFILE_FIELDS) {
            if (details.has(field)) {
                target.put(field, details.get(field));
            }
        }
    }

    private static String normalizeEmail(String email) {
        return email.trim().toLowerCase(Locale.ROOT);
    }

    private static String deviceGrantName(String email) {
        return "device-login/" + normalizeEmail(email);
    }

    private static String electionPath(String id) {
        return "/api/elections/" + segment(id);
    }

    private static String segment(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_-]{1,200}")) {
            throw new IllegalArgumentException("Mã tra cứu chưa đúng định dạng.");
        }
        return value;
    }
}
