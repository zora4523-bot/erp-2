package com.erp2.app;

import static org.junit.Assert.*;
import android.Manifest;
import android.app.job.JobScheduler;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.content.Context;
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
