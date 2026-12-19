package vn.securevote.security;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import org.json.JSONObject;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

public final class SecureStore {
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String KEY_ALIAS = "secure-vote-storage-v1";
    private static final String AES_GCM = "AES/GCM/NoPadding";
    private static final int NONCE_SIZE = 12;

    private final SharedPreferences preferences;
    private final String namespace;

    public SecureStore(Context context, String origin) {
        preferences = context.getApplicationContext()
                .getSharedPreferences("secure_vote_encrypted_v1", Context.MODE_PRIVATE);
        namespace = WireEncoding.identifier(origin);
    }

    public JSONObject read(String name) throws Exception {
        String key = storageKey(name);
        String record = preferences.getString(key, null);
        if (record == null) {
            return null;
        }

        byte[] envelope = WireEncoding.decode(record);
        if (envelope.length < NONCE_SIZE + 16) {
            throw new IllegalStateException("Incomplete protected record");
        }
        ByteBuffer data = ByteBuffer.wrap(envelope);
        byte[] nonce = new byte[NONCE_SIZE];
        data.get(nonce);
        byte[] ciphertext = new byte[data.remaining()];
        data.get(ciphertext);

        Cipher cipher = Cipher.getInstance(AES_GCM);
        cipher.init(Cipher.DECRYPT_MODE, storageKey(false), new GCMParameterSpec(128, nonce));
        cipher.updateAAD(WireEncoding.utf8(key));
        return new JSONObject(new String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8));
    }

    public void write(String name, JSONObject record) throws Exception {
        String key = storageKey(name);
        Cipher cipher = Cipher.getInstance(AES_GCM);
        cipher.init(Cipher.ENCRYPT_MODE, storageKey(true));
        cipher.updateAAD(WireEncoding.utf8(key));
        byte[] ciphertext = cipher.doFinal(WireEncoding.utf8(record.toString()));
        byte[] nonce = cipher.getIV();
        if (nonce.length != NONCE_SIZE) {
            throw new IllegalStateException("Unexpected GCM nonce size");
        }
        byte[] envelope = ByteBuffer.allocate(nonce.length + ciphertext.length)
                .put(nonce).put(ciphertext).array();
        if (!preferences.edit().putString(key, WireEncoding.encode(envelope)).commit()) {
            throw new IllegalStateException("Could not persist protected record");
        }
    }

    public void delete(String name) {
        if (!preferences.edit().remove(storageKey(name)).commit()) {
            throw new IllegalStateException("Could not remove protected record");
        }
    }

    private String storageKey(String name) {
        return namespace + "." + WireEncoding.identifier(name);
    }

    private static synchronized SecretKey storageKey(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance(PROVIDER);
        store.load(null);
        if (store.containsAlias(KEY_ALIAS)) {
            return (SecretKey) store.getKey(KEY_ALIAS, null);
        }
        if (!create) {
            throw new IllegalStateException("Protected storage key is unavailable");
        }

        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
        generator.init(new KeyGenParameterSpec.Builder(KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build());
        return generator.generateKey();
    }
}
