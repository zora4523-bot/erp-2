package com.erp2.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.InvalidKeyException;
import java.security.KeyStore;
import java.security.UnrecoverableKeyException;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** 凭证只在内存中解开，密钥由 AndroidKeyStore 管理。换服务器、密钥失效都必须重新登录。 */
final class SessionStore {
    private static final String ALIAS = "erp-session-v1";
    private static final String AES = "AES/GCM/NoPadding";

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("session", Context.MODE_PRIVATE);
    }

    static boolean allowed(String server, boolean debug) {
        try {
            URI uri = URI.create(server);
            if (uri.getHost() == null || uri.getUserInfo() != null || !uri.getPath().isEmpty()
                || uri.getQuery() != null || uri.getFragment() != null || uri.getPort() > 65535) return false;
            return "https".equals(uri.getScheme()) || (debug && "http".equals(uri.getScheme())
                && ("127.0.0.1".equals(uri.getHost()) || "localhost".equals(uri.getHost())));
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static SecretKey key(boolean replace) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) {
            if (!replace) return (SecretKey) store.getKey(ALIAS, null);
            store.deleteEntry(ALIAS);
        }
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    static synchronized void clear(Context context) {
        ReminderJob.disable(context);
        if (!prefs(context).edit().clear().commit()) throw new IllegalStateException("无法清除登录状态");
    }

    static synchronized void write(Context context, String server, String token) throws Exception {
        clear(context);
        if (token == null) return;
        if (!allowed(server, BuildConfig.DEBUG)) throw new GeneralSecurityException();
        Cipher cipher = Cipher.getInstance(AES);
        try {
            cipher.init(Cipher.ENCRYPT_MODE, key(false));
        } catch (InvalidKeyException | UnrecoverableKeyException invalid) {
            // 新登录已清掉上一份凭证。系统保留了不可用的密钥时，仅在这里重建并重试一次。
            cipher = Cipher.getInstance(AES);
            cipher.init(Cipher.ENCRYPT_MODE, key(true));
        }
        cipher.updateAAD(server.getBytes(StandardCharsets.UTF_8));
        byte[] encrypted = cipher.doFinal(token.getBytes(StandardCharsets.UTF_8));
        if (!prefs(context).edit().putString("server", server)
                .putString("iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
                .putString("value", Base64.encodeToString(encrypted, Base64.NO_WRAP)).commit()) {
            clear(context);
            throw new IllegalStateException("无法保存登录状态");
        }
    }

    static synchronized String read(Context context, String server) {
        SharedPreferences p = prefs(context);
        if (!p.contains("value")) return null;
        if (allowed(server, BuildConfig.DEBUG) && server.equals(p.getString("server", null))) {
            try {
                Cipher cipher = Cipher.getInstance(AES);
                cipher.init(Cipher.DECRYPT_MODE, key(false), new GCMParameterSpec(128, Base64.decode(p.getString("iv", ""), Base64.DEFAULT)));
                cipher.updateAAD(server.getBytes(StandardCharsets.UTF_8));
                return new String(cipher.doFinal(Base64.decode(p.getString("value", ""), Base64.DEFAULT)), StandardCharsets.UTF_8);
            } catch (Exception unavailable) {
                // 设备还原、系统密钥重置或本机数据损坏，丢弃旧会话。
            }
        }
        clear(context);
        return null;
    }
}
