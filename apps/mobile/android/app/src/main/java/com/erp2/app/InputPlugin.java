package com.erp2.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Handler;
import android.os.Looper;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.nio.charset.Charset;
import java.util.regex.Pattern;

/** 工业手持机的厂家广播只作输入。接收范围由当前扫描页面限定，离开前台即注销。 */
@CapacitorPlugin(name = "ErpInput")
public final class InputPlugin extends Plugin {
    private volatile int page;
    private final Handler main = new Handler(Looper.getMainLooper());
    private String action, extra, encoding;
    private boolean listening, resumed;
    private static final Pattern NAME = Pattern.compile("[A-Za-z0-9_][A-Za-z0-9_:.\\-]{0,159}");

    static boolean valid(String action, String extra) {
        return action != null && extra != null && NAME.matcher(action).matches() && NAME.matcher(extra).matches()
            && !action.startsWith("android.") && !action.startsWith("com.android.");
    }

    static String code(Intent intent, String extra, String encoding) {
        String value = intent.getStringExtra(extra);
        if (value == null) {
            byte[] bytes = intent.getByteArrayExtra(extra);
            if (bytes == null || bytes.length > 768) return null;
            value = new String(bytes, Charset.forName(encoding));
        }
        return clean(value);
    }

    static String clean(String value) {
        if (value == null || value.length() > 260) return null;
        String clean = value.trim();
        if (clean.isEmpty() || clean.length() > 256 || clean.indexOf('\ufffd') >= 0 ||
            clean.chars().anyMatch(Character::isISOControl)) return null;
        return clean;
    }

    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (!resumed || !listening || action == null || !action.equals(intent.getAction())) return;
            try {
                String value = code(intent, extra, encoding);
                if (value == null) return;
                JSObject scan = new JSObject();
                scan.put("code", value);
                notifyListeners("barcode", scan);
            } catch (RuntimeException ignored) {
                // 厂商广播可能不是约定的数据类型。
            }
        }
    };

    @PluginMethod public void listen(PluginCall call) {
        int source = page;
        main.post(() -> {
            if (page != source) {
                call.release(bridge);
                return;
            }
            boolean enabled = call.getBoolean("enabled", false);
            String next = call.getString("action"), key = call.getString("extra");
            if (enabled && !valid(next, key)) {
                call.reject("请填写自定义广播动作和扫描字段名，不能以 android. 或 com.android. 开头");
                return;
            }
            String oldAction = action;
            stop();
            action = enabled ? next : null;
            if (resumed && !start()) {
                action = oldAction;
                start();
                call.reject("系统无法接收这项广播，请核对手持机配置");
                return;
            }
            extra = key;
            encoding = "GB18030".equals(call.getString("encoding")) ? "GB18030" : "UTF-8";
            call.resolve();
        });
    }

    private boolean start() {
        if (action == null || listening) return true;
        try {
            ContextCompat.registerReceiver(getContext(), receiver, new IntentFilter(action), ContextCompat.RECEIVER_EXPORTED);
            listening = true;
            return true;
        } catch (RuntimeException e) {
            return false;
        }
    }

    private void stop() {
        if (listening) {
            listening = false;
            getContext().unregisterReceiver(receiver);
        }
    }

    void resetPage() { page++; stop(); action = null; }
    @Override protected void handleOnPause() { resumed = false; stop(); }
    @Override protected void handleOnResume() { resumed = true; start(); }
    @Override protected void handleOnDestroy() { main.removeCallbacksAndMessages(null); resetPage(); }
}
