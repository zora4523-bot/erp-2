package com.erp2.app;

import static org.junit.Assert.*;
import android.Manifest;
import android.app.Activity;
import androidx.activity.result.ActivityResult;
import com.google.zxing.client.android.Intents;
import android.app.job.JobScheduler;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import java.nio.charset.Charset;
import java.util.Arrays;
import android.content.ContextWrapper;
import android.content.SharedPreferences;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import javax.crypto.KeyGenerator;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public final class DeviceTest {
    @Test public void scannerAcceptsConfiguredStringOrBytesOnly() {
        assertTrue(InputPlugin.valid("com.vendor.SCAN", "barcode.data"));
        assertFalse(InputPlugin.valid("android.intent.action.MAIN", "foo"));
        assertFalse(InputPlugin.valid("com.android.test", "bar"));
        assertFalse(InputPlugin.valid("a b", "value"));
        assertFalse(InputPlugin.valid("a", null));
        Intent input = new Intent("com.vendor.SCAN");
        assertNull(InputPlugin.code(input, "value", "UTF-8"));
        input.putExtra("value", "  0000291\r\n");
        assertEquals("0000291", InputPlugin.code(input, "value", "UTF-8"));
        input.putExtra("value", "商品-123".getBytes(Charset.forName("GB18030")));
        assertEquals("商品-123", InputPlugin.code(input, "value", "GB18030"));
        input.putExtra("value", "X\nY");
        assertNull(InputPlugin.code(input, "value", "UTF-8"));
        input.putExtra("value", new byte[]{(byte)0xc2});
        assertNull(InputPlugin.code(input, "value", "UTF-8"));
        byte[] bytes = new byte[257];
        Arrays.fill(bytes, (byte)'X');
        input.putExtra("value", bytes);
        assertNull(InputPlugin.code(input, "value", "UTF-8"));
    }

    @Test public void cameraDistinguishesCancelDenialAndInvalidCodes() throws Exception {
        assertFalse(DevicePlugin.scanAnswer(new ActivityResult(Activity.RESULT_CANCELED, null), 256).has("code"));
        Intent denied = new Intent().putExtra(Intents.Scan.MISSING_CAMERA_PERMISSION, true);
        assertTrue(assertThrows(IllegalArgumentException.class,
            () -> DevicePlugin.scanAnswer(new ActivityResult(Activity.RESULT_CANCELED, denied), 256))
            .getMessage().contains("相机权限"));
        Intent value = new Intent().putExtra(Intents.Scan.RESULT, "  0000291\r\n");
        ActivityResult result = new ActivityResult(Activity.RESULT_OK, value);
        assertEquals("0000291", DevicePlugin.scanAnswer(result, 256).getString("code"));
        value.putExtra(Intents.Scan.RESULT, "AB\nCD");
        assertThrows(IllegalArgumentException.class, () -> DevicePlugin.scanAnswer(result, 256));
        char[] chars = new char[257];
        Arrays.fill(chars, 'X');
        for (int limit : new int[] {100, 160, 256}) {
            String entry = new String(chars, 0, limit);
            value.putExtra(Intents.Scan.RESULT, entry);
            assertEquals(entry, DevicePlugin.scanAnswer(result, limit).getString("code"));
            value.putExtra(Intents.Scan.RESULT, entry + "Y");
            assertThrows(IllegalArgumentException.class, () -> DevicePlugin.scanAnswer(result, limit));
        }
    }

    @Test public void outgoingImageIsReadOnlyForTheChosenRecipient() {
        Uri uri = Uri.parse("content://sample.fileprovider/outgoing/file.png");
        Intent send = SharePlugin.imageIntent(uri);
        assertEquals(Intent.ACTION_SEND, send.getAction());
        assertEquals("image/png", send.getType());
        assertEquals(uri, send.getClipData().getItemAt(0).getUri());
        assertEquals(uri, send.getExtras().get(Intent.EXTRA_STREAM));
        assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION, send.getFlags());
        assertNull(send.getPackage());
        assertNull(send.getComponent());
    }

    @Test public void remindersOnlyOnCategoryIncreases() throws Exception {
        JSONObject old = new JSONObject().put("draft", 5);
        assertFalse(ReminderJob.increased(old, old));
        assertFalse(ReminderJob.increased(old, new JSONObject()));
        assertFalse(ReminderJob.increased(old, new JSONObject().put("draft", 4)));
        assertTrue(ReminderJob.increased(old, new JSONObject().put("draft", 6)));
        assertTrue(ReminderJob.increased(old, new JSONObject().put("low", 1)));
    }

    @Test public void sessionSurvivesReloadButNeverMovesToAnotherServer() throws Exception {
        Context context = new ContextWrapper(InstrumentationRegistry.getInstrumentation().getTargetContext()) {
            @Override public SharedPreferences getSharedPreferences(String name, int mode) {
                return super.getSharedPreferences("test-" + name, mode);
            }
        };
        String server = "https://one.example.com";
        String sample = java.util.UUID.randomUUID().toString();
        SessionStore.write(context, server, sample);
        assertEquals(sample, SessionStore.read(context, server));
        assertFalse(SessionStore.prefs(context).getAll().containsValue(sample));
        assertNull(SessionStore.read(context, "https://two.example.com"));
        assertNull(SessionStore.read(context, server));
        SessionStore.write(context, server, sample);
        SessionStore.write(context, server, null);
        assertNull(SessionStore.read(context, server));
    }

    @Test public void newLoginCanReplaceAnUnusableKey() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        SessionStore.clear(context);
        // 测试包自己的旧别名仍然存在，但无法用来加密新的登录状态。
        var keys = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        keys.init(new KeyGenParameterSpec.Builder("erp-session-v1", KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        keys.generateKey();
        String server = "https://test.example.com";
        String value = java.util.UUID.randomUUID().toString();
        try {
            SessionStore.write(context, server, value);
            assertEquals(value, SessionStore.read(context, server));
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void schedulerIsBoundToTheCurrentAccountAndCompany() throws Exception {
        var test = InstrumentationRegistry.getInstrumentation();
        Context context = test.getTargetContext();
        if (Build.VERSION.SDK_INT >= 33) {
            test.getUiAutomation().grantRuntimePermission(context.getPackageName(), Manifest.permission.POST_NOTIFICATIONS);
        }
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        try {
            SessionStore.write(context, "http://127.0.0.1:1", java.util.UUID.randomUUID().toString());
            assertFalse(ReminderJob.configure(context, "1:2", null));
            assertTrue(ReminderJob.configure(context, "1:2", true));
            var job = scheduler.getPendingJob(ReminderJob.ID);
            assertTrue(job.isPersisted());
            assertTrue(job.isPeriodic());
            assertEquals(30 * 60_000L, job.getIntervalMillis());
            assertTrue(ReminderJob.configure(context, "1:2", null));
            assertFalse(ReminderJob.configure(context, "1:3", null));
            assertNull(scheduler.getPendingJob(ReminderJob.ID));
            assertTrue(ReminderJob.configure(context, "1:3", true));
            SessionStore.clear(context);
            assertNull(scheduler.getPendingJob(ReminderJob.ID));
            assertFalse(ReminderJob.configure(context, "1:3", null));
        } finally {
            SessionStore.clear(context);
        }
    }
}
