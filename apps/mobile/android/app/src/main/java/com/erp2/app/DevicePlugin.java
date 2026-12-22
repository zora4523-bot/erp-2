package com.erp2.app;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.util.Base64;
import android.widget.Toast;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import com.google.zxing.client.android.Intents;
import com.journeyapps.barcodescanner.ScanOptions;
import java.io.IOException;
import java.io.OutputStream;

@CapacitorPlugin(name = "ErpDevice", permissions = {
    @Permission(alias = "notifications", strings = { Manifest.permission.POST_NOTIFICATIONS })
})
public final class DevicePlugin extends Plugin {
    private Uri destination;
    private OutputStream output;
    private PluginCall chooser;

    void resetPage() {
        // 新页面无法续写上一页的 Blob，在插件线程上关闭未完成的流。
        bridge.execute(this::resetFile);
    }

    @PluginMethod public void restore(PluginCall call) {
        String value;
        try {
            value = SessionStore.read(getContext(), call.getString("server", ""));
        } catch (RuntimeException e) {
            call.reject("无法读取设备的登录状态");
            return;
        }
        JSObject result = new JSObject();
        if (value != null) result.put("token", value);
        result.put("debug", BuildConfig.DEBUG);
        call.resolve(result);
    }

    @PluginMethod public void store(PluginCall call) {
        try {
            SessionStore.write(getContext(), call.getString("server", ""), call.getString("token"));
            call.resolve();
        } catch (Exception e) {
            call.reject("设备无法保存登录状态，请检查可用空间和系统密钥后重试");
        }
    }

    @PluginMethod public void scan(PluginCall call) {
        // CaptureActivity 在用户点扫码后才申请相机权限，解码完全在本机。
        Intent scan = new ScanOptions().setCaptureActivity(ScanActivity.class).setBeepEnabled(false).setOrientationLocked(false)
            .addExtra(Intents.Scan.SHOW_MISSING_CAMERA_PERMISSION_DIALOG, false)
            .setPrompt("请将条码或二维码放在框内").setBarcodeImageEnabled(false).createScanIntent(getContext());
        try {
            startActivityForResult(call, scan, "scanned");
        } catch (RuntimeException e) {
            call.reject("无法启动扫码，请手动输入条码");
        }
    }

    @ActivityCallback private void scanned(PluginCall call, ActivityResult result) {
        if (call == null) return;
        try {
            call.resolve(scanAnswer(result, call.getInt("maxLength", 256)));
        } catch (IllegalArgumentException error) {
            call.reject(error.getMessage());
        }
    }

    static JSObject scanAnswer(ActivityResult result, int maxLength) {
        Intent data = result.getData();
        if (data != null && data.getBooleanExtra(Intents.Scan.MISSING_CAMERA_PERMISSION, false)) {
            throw new IllegalArgumentException("没有相机权限，请在系统设置中允许相机，或手动输入条码");
        }
        JSObject answer = new JSObject();
        if (result.getResultCode() == Activity.RESULT_OK && data != null) {
            String code = InputPlugin.clean(data.getStringExtra(Intents.Scan.RESULT));
            if (code == null || code.length() > maxLength) {
                throw new IllegalArgumentException("扫描结果无效或长度超出限制");
            }
            answer.put("code", code);
        }
        return answer;
    }

    @PluginMethod public synchronized void createFile(PluginCall call) {
        if (chooser != null || destination != null) {
            call.reject("正在保存另一个文件");
            return;
        }
        Intent pick = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(call.getBoolean("png", false) ? "image/png" : "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            .putExtra(Intent.EXTRA_TITLE, call.getString("name", "导出.xlsx"));
        chooser = call;
        try {
            startActivityForResult(call, pick, "chosen");
        } catch (RuntimeException e) {
            chooser = null;
            call.reject("系统无法打开文件选择器");
        }
    }

    @ActivityCallback private synchronized void chosen(PluginCall call, ActivityResult result) {
        if (chooser == null || chooser != call) {
            // Activity 重建后系统仍可能交还一个文件。新页面没有原数据，不能占住它。
            if (result.getResultCode() == Activity.RESULT_OK) {
                Toast.makeText(getContext(), "上次导出中断，文件可能为空，请重新导出", Toast.LENGTH_LONG).show();
            }
            return;
        }
        chooser = null;
        if (result.getResultCode() == Activity.RESULT_OK && result.getData() != null) {
            Uri uri = result.getData().getData();
            if (uri != null && "content".equals(uri.getScheme())) destination = uri;
        }
        JSObject answer = new JSObject();
        answer.put("ready", destination != null);
        call.resolve(answer);
    }

    // Capacitor 在插件线程上按顺序调用，单块不超过 192 KiB。只向用户刚选择的文档写入。
    @PluginMethod public synchronized void writeFile(PluginCall call) {
        try {
            if (destination == null) throw new IOException();
            if (output == null) output = getContext().getContentResolver().openOutputStream(destination, "wt");
            String data = call.getString("data", "");
            if (output == null || data.length() > 262144) throw new IOException();
            output.write(Base64.decode(data, Base64.NO_WRAP));
            if (call.getBoolean("last", false)) {
                output.close();
                output = null;
                destination = null;
            }
            call.resolve();
        } catch (IOException | RuntimeException e) {
            closeFile();
            call.reject("文件未完整保存，请检查可用空间后重新导出");
        }
    }

    @PluginMethod public void cancelFile(PluginCall call) {
        closeFile();
        call.resolve();
    }

    private synchronized void closeFile() {
        if (output != null) {
            try { output.close(); } catch (IOException | RuntimeException ignored) { }
        }
        output = null;
        destination = null;
    }

    private synchronized void resetFile() {
        if (chooser != null) chooser.release(bridge);
        chooser = null;
        closeFile();
    }

    @Override protected void handleOnDestroy() {
        resetFile();
    }

    @PluginMethod public void reminders(PluginCall call) {
        Boolean enabled = call.getBoolean("enabled");
        String scope = call.getString("scope", "");
        if (Boolean.TRUE.equals(enabled) && Build.VERSION.SDK_INT >= 33 &&
                !getContext().getSystemService(NotificationManager.class).areNotificationsEnabled()) {
            requestPermissionForAlias("notifications", call, "permitted");
            return;
        }
        configure(call, scope, enabled);
    }

    @PermissionCallback private void permitted(PluginCall call) {
        if (call != null) bridge.execute(() -> configure(call, call.getString("scope", ""), true));
    }

    private void configure(PluginCall call, String scope, Boolean enabled) {
        try {
            JSObject result = new JSObject();
            result.put("enabled", ReminderJob.configure(getContext(), scope, enabled));
            call.resolve(result);
        } catch (RuntimeException e) {
            call.reject("无法打开待办提醒，请检查系统的通知和后台运行权限");
        }
    }
}
