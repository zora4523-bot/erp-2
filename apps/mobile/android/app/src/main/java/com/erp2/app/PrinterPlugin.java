package com.erp2.app;

import android.Manifest;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.print.PrintAttributes;
import android.print.PrintJob;
import android.print.PrintJobInfo;
import android.print.PrintManager;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import java.io.IOException;
import java.util.ArrayList;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

@CapacitorPlugin(name = "ErpPrinter", permissions = {
    @Permission(alias = "paired", strings = {Manifest.permission.BLUETOOTH_CONNECT})
})
public final class PrinterPlugin extends Plugin {
    private static final UUID SERIAL = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ScheduledExecutorService io = Executors.newScheduledThreadPool(2);
    private volatile int page;
    private BluetoothSocket connection;
    private volatile PluginCall active;
    private PrintJob job;
    private AlertDialog dialog;

    @PluginMethod public void print(PluginCall call) {
        int source = page;
        main.post(() -> {
            if (page != source) {
                call.release(bridge);
                return;
            }
            if (active != null) {
                call.reject("正在打印，请稍等");
                return;
            }
            active = call;
            if (call.getArray("lines") != null) {
                if (Build.VERSION.SDK_INT >= 31 && getPermissionState("paired") != PermissionState.GRANTED) {
                    requestPermissionForAlias("paired", call, "permitted");
                } else choosePrinter();
                return;
            }
            try {
                PrintManager manager = getActivity().getSystemService(PrintManager.class);
                String name = "进销存单据";
                job = manager.print(name, bridge.getWebView().createPrintDocumentAdapter(name),
                    new PrintAttributes.Builder().setMediaSize(PrintAttributes.MediaSize.ISO_A4).build());
                if (job == null) finish(false, "这台设备没有可用的打印服务");
            } catch (RuntimeException e) {
                finish(false, "请检查系统打印服务");
            }
        });
    }

    // 调起预览不算打印。用户确认并交给安卓打印队列后才通知业务页。
    @Override protected void handleOnResume() {
        if (job != null) checkJob(job, 10);
    }

    private void checkJob(PrintJob expected, int retries) {
        if (job != expected) return;
        try {
            switch (job.getInfo().getState()) {
                case PrintJobInfo.STATE_QUEUED, PrintJobInfo.STATE_STARTED,
                     PrintJobInfo.STATE_COMPLETED, PrintJobInfo.STATE_BLOCKED -> finish(true, null);
                case PrintJobInfo.STATE_FAILED -> finish(false, "系统打印任务失败");
                case PrintJobInfo.STATE_CANCELED -> finish(false, null);
                default -> {
                    if (retries == 0) finish(false, "无法确认打印状态，请先检查打印队列");
                    else main.postDelayed(() -> checkJob(expected, retries - 1), 250);
                }
            }
        } catch (RuntimeException unavailable) {
            finish(false, "无法确认打印状态，请先检查打印队列");
        }
    }

    @PermissionCallback private void permitted(PluginCall call) {
        main.post(() -> {
            if (call == null || call != active) return;
            if (getPermissionState("paired") == PermissionState.GRANTED) choosePrinter();
            else finish(false, "未获附近设备权限，也可以改用系统打印");
        });
    }

    @android.annotation.SuppressLint("MissingPermission")
    private void choosePrinter() {
        try {
            BluetoothAdapter adapter = getContext().getSystemService(BluetoothManager.class).getAdapter();
            if (adapter == null || !adapter.isEnabled()) {
                finish(false, "请先打开蓝牙并配对小票打印机");
                return;
            }
            var devices = new ArrayList<>(adapter.getBondedDevices());
            devices.removeIf(device -> device.getType() == BluetoothDevice.DEVICE_TYPE_LE);
            if (devices.isEmpty()) {
                finish(false, "请先在系统设置中配对支持经典蓝牙的 ESC/POS 小票机");
                return;
            }
            String[] names = new String[devices.size()];
            for (int i = 0; i < names.length; i++) {
                BluetoothDevice device = devices.get(i);
                names[i] = (device.getName() == null ? "蓝牙设备" : device.getName()) + " · " + device.getAddress().substring(12);
            }
            PluginCall request = active;
            dialog = new AlertDialog.Builder(getActivity()).setTitle("选择配对的小票机并打印")
                .setItems(names, (d, i) -> { if (request == active) send(devices.get(i)); })
                .setNegativeButton("取消", (d, i) -> cancelDialog(request))
                .setOnCancelListener(d -> cancelDialog(request)).show();
        } catch (RuntimeException e) {
            finish(false, "无法读取已配对的小票机，请检查蓝牙权限");
        }
    }

    @android.annotation.SuppressLint("MissingPermission")
    private void send(BluetoothDevice printer) {
        PluginCall request = active;
        JSArray lines = request.getArray("lines");
        int width = request.getInt("width", 32);
        io.execute(() -> {
            boolean confirmed;
            try (BluetoothSocket socket = printer.createRfcommSocketToServiceRecord(SERIAL)) {
                synchronized (this) {
                    if (active != request) return;
                    connection = socket;
                }
                var timeout = io.schedule(() -> close(socket), 15, TimeUnit.SECONDS);
                try {
                    socket.connect();
                    ArrayList<String> text = new ArrayList<>();
                    for (int i = 0; i < lines.length(); i++) text.add(lines.optString(i));
                    var output = socket.getOutputStream();
                    if (active != request) return;
                    output.write(Receipt.encode(text, width));
                    output.flush();
                    // flush 只到本机蓝牙栈，立即断开可能丢掉最后一段。等打印机回报或超时。
                    confirmed = waitForPrinter(socket);
                } finally {
                    timeout.cancel(false);
                    synchronized (this) { if (connection == socket) connection = null; }
                }
            } catch (IOException | RuntimeException e) {
                main.post(() -> { if (active == request) finish(false, "未能确认发送，请先核对出纸，避免重复打印"); });
                return;
            }
            main.post(() -> {
                if (active != request) return;
                if (confirmed) finish(true, null);
                else confirmSlip();
            });
        });
    }

    private boolean waitForPrinter(BluetoothSocket socket) {
        var timeout = io.schedule(() -> close(socket), 2, TimeUnit.SECONDS);
        try {
            return Receipt.paperPresent(socket.getInputStream().read());
        } catch (IOException noStatus) {
            return false;
        } finally {
            timeout.cancel(false);
        }
    }

    // 兼容只收数据、不返回纸张状态的小票机，不凭本机写入就自动记次。
    private void confirmSlip() {
        if (active == null || getActivity().isFinishing() || getActivity().isDestroyed()) return;
        PluginCall request = active;
        dialog = new AlertDialog.Builder(getActivity()).setTitle("本次小票已完整出纸吗？")
            .setMessage("小票机未确认纸张状态。请核对出纸情况，避免重复打印。")
            .setPositiveButton("已出纸，记一次", (d, i) -> { if (request == active) finish(true, null); })
            .setNegativeButton("暂不记次", (d, i) -> cancelDialog(request))
            .setOnCancelListener(d -> cancelDialog(request)).show();
    }

    private void cancelDialog(PluginCall request) {
        if (request == active) finish(false, null);
    }

    private static void close(BluetoothSocket socket) {
        try { socket.close(); } catch (IOException ignored) { }
    }

    private void finish(boolean submitted, String error) {
        if (active == null) return;
        if (error != null) active.reject(error);
        else {
            JSObject answer = new JSObject();
            answer.put("submitted", submitted);
            active.resolve(answer);
        }
        active = null;
        job = null;
        dialog = null;
    }

    // 旧页的授权、连接或出纸确认都不能作用到新页。已经交给系统的作业由系统管理。
    void resetPage() {
        page++;
        main.removeCallbacksAndMessages(null);
        if (active != null) active.release(bridge);
        active = null;
        if (dialog != null) dialog.dismiss();
        dialog = null;
        job = null;
        BluetoothSocket socket;
        synchronized (this) {
            socket = connection;
            connection = null;
        }
        if (socket != null) close(socket);
    }

    @Override protected void handleOnDestroy() {
        resetPage();
        io.shutdownNow();
    }
}
