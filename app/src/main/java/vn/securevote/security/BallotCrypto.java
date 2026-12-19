package vn.securevote.security;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.ByteBuffer;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.MGF1ParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Set;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;
import javax.crypto.spec.SecretKeySpec;

public final class BallotCrypto {
    private static final int SINGLE_BALLOT_BYTES = 192;
    private static final int MULTIPLE_BALLOT_BYTES = 1536;
    private static final SecureRandom RANDOM = new SecureRandom();

    private BallotCrypto() {}

    public static byte[] authorizationMessage(String electionId, String challengeId, byte[] nonce, JSONObject envelope)
            throws Exception {
        if (nonce.length != 32) throw new IllegalArgumentException("Mã xác thực phiếu từ máy chủ chưa hợp lệ.");
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        hash.update(WireEncoding.decode(envelope.getString("wrapped_key")));
        hash.update(WireEncoding.decode(envelope.getString("iv")));
        byte[] digest = hash.digest(WireEncoding.decode(envelope.getString("ciphertext")));
        byte[] prefix = WireEncoding.utf8("secure-vote-cast-v1\0" + electionId + "\0" + challengeId + "\0");
        return ByteBuffer.allocate(prefix.length + nonce.length + digest.length).put(prefix).put(nonce).put(digest).array();
    }

    public static JSONObject seal(String electionId, Set<String> choices, boolean multiple, String publicKey)
            throws Exception {
        int capacity = multiple ? MULTIPLE_BALLOT_BYTES : SINGLE_BALLOT_BYTES;
        JSONObject ballot = new JSONObject();
        if (multiple) {
            ballot.put("candidate_ids", new JSONArray(choices));
        } else {
            ballot.put("candidate_id", choices.isEmpty() ? JSONObject.NULL : choices.iterator().next());
        }
        RSAPublicKey wrappingKey = (RSAPublicKey) KeyFactory.getInstance("RSA").generatePublic(
                new X509EncodedKeySpec(WireEncoding.decode(publicKey)));
        if (wrappingKey.getModulus().bitLength() < 2048) {
            throw new GeneralSecurityException("Election encryption key is too short");
        }

        byte[] aesKey = new byte[32];
        byte[] nonce = new byte[12];
        RANDOM.nextBytes(aesKey);
        RANDOM.nextBytes(nonce);
        try {
            Cipher encryption = Cipher.getInstance("AES/GCM/NoPadding");
            encryption.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(aesKey, "AES"), new GCMParameterSpec(128, nonce));
            encryption.updateAAD(WireEncoding.utf8((multiple ? "secure-vote-ballot-v3:" : "secure-vote-ballot-v2:") + electionId));
            byte[] encoded = WireEncoding.utf8(ballot.toString());
            if (encoded.length > capacity) {
                throw new GeneralSecurityException("Ballot exceeds the fixed encoding size");
            }
            byte[] padded = Arrays.copyOf(encoded, capacity);
            Arrays.fill(padded, encoded.length, padded.length, (byte) ' ');
            byte[] ciphertext = encryption.doFinal(padded);
            Arrays.fill(padded, (byte) 0);
            Arrays.fill(encoded, (byte) 0);

            Cipher wrapping = Cipher.getInstance("RSA/ECB/OAEPPadding");
            wrapping.init(Cipher.ENCRYPT_MODE, wrappingKey, new OAEPParameterSpec("SHA-256", "MGF1",
                    MGF1ParameterSpec.SHA256, PSource.PSpecified.DEFAULT), RANDOM);
            byte[] wrapped = wrapping.doFinal(aesKey);
            return new JSONObject().put("wrapped_key", WireEncoding.encode(wrapped))
                    .put("iv", WireEncoding.encode(nonce))
                    .put("ciphertext", WireEncoding.encode(ciphertext));
        } finally {
            Arrays.fill(aesKey, (byte) 0);
        }
    }
}
