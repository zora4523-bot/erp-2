package com.erp2.app;

import android.content.pm.PackageManager;
import android.os.Build;
import androidx.annotation.NonNull;
import androidx.biometric.BiometricManager;
import androidx.biometric.BiometricManager.Authenticators;
import androidx.biometric.BiometricPrompt;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import javax.crypto.Cipher;

/**
 * 指纹登录。名字和方法跟 iOS 的 FaceLogin 一样，页面不分平台。
 * 只认能保护密钥的指纹和人脸；多数手机的前置摄像头人脸不够格，系统会当作没有，页面就不显示这个功能。
 */
@CapacitorPlugin(name = "FaceLogin")
public final class FaceLoginPlugin extends Plugin {
    private volatile BiometricPrompt prompt;

    /** 换页时收起还弹着的指纹框，上一页的结果没人接了 */
    void resetPage() {
        BiometricPrompt open = prompt;
        if (open != null) open.cancelAuthentication();
    }

    /** kind 是 touch（指纹）或 face（人脸），没录入或不支持就是 none */
    @PluginMethod public void check(PluginCall call) {
        boolean ok = BiometricManager.from(getContext()).canAuthenticate(Authenticators.BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS;
        boolean finger = getContext().getPackageManager().hasSystemFeature(PackageManager.FEATURE_FINGERPRINT);
        call.resolve(new JSObject().put("ok", ok).put("kind", !ok ? "none" : finger ? "touch" : "face").put("name", Build.MODEL));
    }

    @PluginMethod public void save(PluginCall call) {
        String key = call.getString("key"), value = call.getString("value");
        if (key == null || value == null) {
            call.reject("缺少内容");
            return;
        }
        try {
            FaceVault.save(getContext(), key, value, true);
            call.resolve();
        } catch (Exception e) {
            call.reject("没能开启，请确认手机设了锁屏密码并录入了指纹");
        }
    }

    /** 过了指纹给 value；点了取消给 canceled；锁住、超时等给 failed，钥匙留着；重新录过指纹、钥匙作废了给 missing */
    @PluginMethod public void load(PluginCall call) {
        String key = call.getString("key");
        if (key == null) {
            call.reject("缺少内容");
            return;
        }
        try {
            Cipher cipher = FaceVault.open(getContext(), key);
            if (cipher == null) call.resolve(new JSObject().put("missing", true));
            else getActivity().runOnUiThread(() -> ask(call, key, cipher));
        } catch (Exception e) {
            call.resolve(new JSObject().put("failed", -1));
        }
    }

    private void ask(PluginCall call, String key, Cipher cipher) {
        // 已经弹着一个，或者 App 退到了后台，系统既不弹也不回话，页面会一直等
        if (prompt != null || getActivity().getSupportFragmentManager().isStateSaved()) {
            call.resolve(new JSObject().put("canceled", true));
            return;
        }
        prompt = new BiometricPrompt(getActivity(), this::execute, new BiometricPrompt.AuthenticationCallback() {
            @Override public void onAuthenticationSucceeded(@NonNull BiometricPrompt.AuthenticationResult result) {
                prompt = null;
                try {
                    call.resolve(new JSObject().put("value", FaceVault.read(getContext(), key, result.getCryptoObject().getCipher())));
                } catch (Exception e) {
                    call.resolve(new JSObject().put("failed", -1));
                }
            }

            @Override public void onAuthenticationError(int code, @NonNull CharSequence text) {
                prompt = null;
                call.resolve(stopped(code));
            }
        });
        prompt.authenticate(new BiometricPrompt.PromptInfo.Builder()
            .setTitle(call.getString("reason", "登录进销存")).setNegativeButtonText("取消")
            .setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG).setConfirmationRequired(false).build(), new BiometricPrompt.CryptoObject(cipher));
    }

    static JSObject stopped(int code) {
        return switch (code) {
            case BiometricPrompt.ERROR_USER_CANCELED, BiometricPrompt.ERROR_NEGATIVE_BUTTON, BiometricPrompt.ERROR_CANCELED -> new JSObject().put("canceled", true);
            default -> new JSObject().put("failed", code);
        };
    }

    @PluginMethod public void remove(PluginCall call) {
        String key = call.getString("key");
        if (key == null) {
            call.reject("缺少内容");
            return;
        }
        try {
            FaceVault.remove(getContext(), key);
            call.resolve();
        } catch (Exception e) {
            call.reject("没能删除指纹登录");
        }
    }
}
