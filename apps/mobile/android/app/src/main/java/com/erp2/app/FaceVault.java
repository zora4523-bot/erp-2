package com.erp2.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.Key;
import java.security.KeyFactory;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PublicKey;
import java.security.UnrecoverableKeyException;
import java.security.spec.MGF1ParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import javax.crypto.Cipher;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;

/**
 * 指纹登录用的设备钥匙，加密后存在本机。用一对密钥：公钥随时能加密，开启时不用先按指纹；
 * 私钥留在 AndroidKeyStore 里，每解密一次都要先过系统的指纹或人脸。
 */
final class FaceVault {
    private static final String RSA = "RSA/ECB/OAEPWithSHA-256AndMGF1Padding";
    // AndroidKeyStore 的 MGF1 默认只认 SHA-1，加密这边要写成一样的
    private static final OAEPParameterSpec OAEP =
        new OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA1, PSource.PSpecified.DEFAULT);

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("face-login", Context.MODE_PRIVATE);
    }

    private static String alias(String name) {
        return "erp-face:" + name;
    }

    private static KeyStore keys() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        return store;
    }

    /** guarded 是要不要先过指纹才能取，只有测试会关掉。没录指纹、没设锁屏密码的手机在这里就会失败 */
    static void save(Context context, String name, String value, boolean guarded) throws Exception {
        remove(context, name);
        KeyGenParameterSpec.Builder spec = new KeyGenParameterSpec.Builder(alias(name), KeyProperties.PURPOSE_DECRYPT)
            .setKeySize(2048).setDigests(KeyProperties.DIGEST_SHA256).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_RSA_OAEP);
        if (guarded) {
            spec.setUserAuthenticationRequired(true).setInvalidatedByBiometricEnrollment(true);
            if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG);
        }
        KeyPairGenerator generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_RSA, "AndroidKeyStore");
        generator.initialize(spec.build());
        // 直接用密钥库里的公钥，有的旧系统也要先过指纹；换成普通公钥就不用
        PublicKey open = KeyFactory.getInstance("RSA").generatePublic(new X509EncodedKeySpec(generator.generateKeyPair().getPublic().getEncoded()));
        Cipher cipher = Cipher.getInstance(RSA);
        cipher.init(Cipher.ENCRYPT_MODE, open, OAEP);
        String sealed = Base64.encodeToString(cipher.doFinal(value.getBytes(StandardCharsets.UTF_8)), Base64.NO_WRAP);
        if (!prefs(context).edit().putString(name, sealed).commit()) throw new IllegalStateException();
    }

    /** 准备好解密，真正解开要等过了指纹。没存过、重新录过指纹、关掉过锁屏密码，都是 null */
    static Cipher open(Context context, String name) throws Exception {
        if (!prefs(context).contains(name)) return null;
        try {
            Key key = keys().getKey(alias(name), null);
            if (key == null) return null;
            Cipher cipher = Cipher.getInstance(RSA);
            cipher.init(Cipher.DECRYPT_MODE, key, OAEP);
            return cipher;
        } catch (KeyPermanentlyInvalidatedException | UnrecoverableKeyException gone) {
            return null;
        }
    }

    static String read(Context context, String name, Cipher cipher) throws GeneralSecurityException {
        return new String(cipher.doFinal(Base64.decode(prefs(context).getString(name, ""), Base64.DEFAULT)), StandardCharsets.UTF_8);
    }

    static void remove(Context context, String name) throws Exception {
        if (!prefs(context).edit().remove(name).commit()) throw new IllegalStateException();
        keys().deleteEntry(alias(name));
    }
}
