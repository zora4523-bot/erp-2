package com.erp2.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.UUID;
import org.json.JSONObject;

/** 系统择时唤醒，不在网页轮询，不启动常驻服务。一次只检查当前登录身份。 */
public final class ReminderJob extends JobService {
    static final int ID = 2101;
    private static final String CHANNEL = "todos";
    private volatile JobParameters running;

    static void disable(Context context) {
        synchronized (SessionStore.class) {
            SessionStore.prefs(context).edit().remove("scope").remove("generation").remove("counts").apply();
            context.getSystemService(JobScheduler.class).cancel(ID);
            context.getSystemService(NotificationManager.class).cancel(ID);
        }
    }

    static boolean configure(Context context, String scope, Boolean enabled) {
        synchronized (SessionStore.class) {
            NotificationManager notifications = context.getSystemService(NotificationManager.class);
            JobScheduler scheduler = context.getSystemService(JobScheduler.class);
            SharedPreferences prefs = SessionStore.prefs(context);
            if (Boolean.FALSE.equals(enabled) || !canNotify(notifications)
                    || !prefs.contains("value") || !scope.matches("[0-9]+:[0-9]+")) {
                disable(context);
                if (Boolean.TRUE.equals(enabled)) throw new IllegalStateException();
                return false;
            }
            if (!scope.equals(prefs.getString("scope", null)) && prefs.contains("scope")) disable(context);
            if (enabled == null) return prefs.contains("scope") && scheduler.getPendingJob(ID) != null;
            notifications.createNotificationChannel(new NotificationChannel(CHANNEL, "待办提醒", NotificationManager.IMPORTANCE_DEFAULT));
            // 先写入本次授权，再允许系统持久化任务。写入失败不得留下没有归属的任务。
            if (!prefs.edit().putString("scope", scope).putString("generation", UUID.randomUUID().toString()).commit()) {
                disable(context);
                throw new IllegalStateException();
            }
            JobInfo job = new JobInfo.Builder(ID, new ComponentName(context, ReminderJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).setPeriodic(30 * 60_000L).build();
            if (scheduler.schedule(job) == JobScheduler.RESULT_SUCCESS) return true;
            disable(context);
            throw new IllegalStateException();
        }
    }

    private static boolean canNotify(NotificationManager notifications) {
        NotificationChannel channel = notifications.getNotificationChannel(CHANNEL);
        return notifications.areNotificationsEnabled() &&
            (channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE);
    }

    @Override public boolean onStartJob(JobParameters params) {
        running = params;
        new Thread(() -> {
            try {
                check(params);
            } catch (Exception unavailable) {
                // 本轮网络中断、接口暂时不可用等不发通知、不密集重试。
            } finally {
                new Handler(Looper.getMainLooper()).post(() -> {
                    if (running == params) {
                        running = null;
                        jobFinished(params, false);
                    }
                });
            }
        }, "erp-reminders").start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        // 本服务只有这一个 job，系统停止时传回的参数可能是另一份 Binder 副本。
        running = null;
        return false;
    }

    private void check(JobParameters params) throws Exception {
        SharedPreferences prefs = SessionStore.prefs(this);
        String server, token, generation;
        synchronized (SessionStore.class) {
            generation = prefs.getString("generation", null);
            if (generation == null || running != params) return;
            if (!canNotify(getSystemService(NotificationManager.class))) {
                disable(this);
                return;
            }
            server = prefs.getString("server", "");
            token = SessionStore.read(this, server);
            if (token == null) return;
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(server + "/api/home/reminders").openConnection();
        try {
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(8_000);
            conn.setReadTimeout(10_000);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("X-ERP-Version", UpdaterPlugin.pageVersion(this));
            conn.setRequestProperty("X-ERP-App", "android");
            conn.setRequestProperty("X-ERP-Native", String.valueOf(UpdaterPlugin.NATIVE));
            int status = conn.getResponseCode();
            JSONObject data = null;
            if (status == 200) {
                try (var reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                    StringBuilder text = new StringBuilder();
                    char[] buf = new char[1024];
                    for (int n; (n = reader.read(buf)) != -1;) {
                        if (text.length() + n > 16384 || running != params) return;
                        text.append(buf, 0, n);
                    }
                    data = new JSONObject(text.toString());
                }
            }
            synchronized (SessionStore.class) {
                if (running != params || !generation.equals(prefs.getString("generation", null))) return;
                // 426：页面版本被撤回或太旧，打开 App 换上新页面后自然恢复，这次先不查，任务留着
                if (status == 401 || status == 402 || status == 403 || status == 409) {
                    disable(this);
                } else if (data != null) {
                    if (!data.getString("scope").equals(prefs.getString("scope", null))) disable(this);
                    else publish(data.getJSONObject("counts"));
                }
            }
        } finally {
            conn.disconnect();
        }
    }

    static boolean increased(JSONObject old, JSONObject now) {
        for (Iterator<String> keys = now.keys(); keys.hasNext();) {
            String key = keys.next();
            if (now.optInt(key, 0) > old.optInt(key, 0)) return true;
        }
        return false;
    }

    private void publish(JSONObject counts) throws Exception {
        NotificationManager notifications = getSystemService(NotificationManager.class);
        SharedPreferences prefs = SessionStore.prefs(this);
        if (!canNotify(notifications)) {
            disable(this);
            return;
        }
        if (counts.length() == 0) notifications.cancel(ID);
        if (increased(new JSONObject(prefs.getString("counts", "{}")), counts)) {
            PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            notifications.notify(ID, new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_docs)
                .setContentTitle("进销存").setContentText("有待办需要处理，请打开首页查看")
                .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(open).build());
        }
        prefs.edit().putString("counts", counts.toString()).apply();
    }
}
