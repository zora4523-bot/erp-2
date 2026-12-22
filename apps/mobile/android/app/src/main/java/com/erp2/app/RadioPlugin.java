package com.erp2.app;

import android.Manifest;
import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.BluetoothSocket;
import android.bluetooth.BluetoothStatusCodes;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import androidx.core.content.ContextCompat;
import androidx.core.content.IntentCompat;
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
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** 扫描和连接均由用户发起。主线程管理状态，阻塞式串口操作仅在工作线程执行。 */
@CapacitorPlugin(name = "ErpRadio", permissions = {
    @Permission(alias = "nearby", strings = { Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT }),
    @Permission(alias = "legacy", strings = { Manifest.permission.ACCESS_FINE_LOCATION })
})
@SuppressLint("MissingPermission") // 入口 authorize 按系统版本申请，权限撤回由各回调处理
public final class RadioPlugin extends Plugin {
    private static final UUID SERIAL = UUID.fromString("00001101-0000-1000-8000-00805f9b34fb");
    private volatile int page;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Map<String, JSObject> nearby = new LinkedHashMap<>();
    private final Map<String, BluetoothGattCharacteristic> writable = new LinkedHashMap<>();
    private PluginCall pending;
    private BluetoothAdapter adapter;
    private BluetoothSocket classic;
    private BluetoothGatt ble;
    private ScanCallback scan;
    private BroadcastReceiver discovery;
    private BluetoothGattCharacteristic channel;
    private String address, peerName;
    private byte[] data;
    private int offset, pacing;
    private final Runnable resumeWrite = this::writeNext;
    private boolean ready, scanning, stopped, interrupted;
    private final Runnable timeout = () -> fail("蓝牙连接或传输超时，请先检查出纸情况");
    private final Runnable idle = () -> reset("连接闲置，已断开");
    private final Runnable finishSearch = this::found;

    // 重新加载后，旧页面排队的任务不能操作新页面的设备或回调。
    private void onPage(PluginCall call, Runnable action) {
        int source = page;
        main.post(() -> {
            if (page != source) call.release(bridge);
            else action.run();
        });
    }

    @PluginMethod public void discover(PluginCall call) { onPage(call, () -> authorize(call, true)); }
    @PluginMethod public void connect(PluginCall call) { onPage(call, () -> authorize(call, false)); }
    @PluginMethod public void disconnect(PluginCall call) {
        onPage(call, () -> {
            // 界面卸载只取消该界面发起的查找或连接，不能清掉后来发起的操作。
            String operation = call.getString("operation");
            if (operation == null || (pending != null && !ready && operation.equals(pending.getString("operation")))) {
                reset("本次操作已取消");
            }
            call.resolve();
        });
    }

    private String permission() { return Build.VERSION.SDK_INT >= 31 ? "nearby" : "legacy"; }

    private void authorize(PluginCall call, boolean search) {
        if (pending != null) {
            call.reject("正在处理蓝牙操作，请先停止");
            return;
        }
        reset(null);
        scanning = search;
        pending = call;
        changed();
        if ((search || Build.VERSION.SDK_INT >= 31) && getPermissionState(permission()) != PermissionState.GRANTED) {
            requestPermissionForAlias(permission(), call, "permitted");
        } else begin();
    }

    @PermissionCallback private void permitted(PluginCall call) {
        main.post(() -> {
            if (call == null || call != pending) return;
            if (getPermissionState(permission()) == PermissionState.GRANTED) begin();
            else fail(Build.VERSION.SDK_INT >= 31 ? "发现设备需要附近设备权限" : "此版本安卓搜索蓝牙需要位置权限，应用不获取位置");
        });
    }

    private void begin() {
        try {
            BluetoothManager manager = getContext().getSystemService(BluetoothManager.class);
            adapter = manager == null ? null : manager.getAdapter();
            if (adapter == null || !adapter.isEnabled()) {
                fail("请先打开系统蓝牙");
                return;
            }
            boolean le = "ble".equals(pending.getString("transport"));
            if (scanning) {
                discoverDevices(le);
                return;
            }
            address = pending.getString("address", "");
            if (!BluetoothAdapter.checkBluetoothAddress(address)) {
                fail("请选择有效的设备地址");
                return;
            }
            BluetoothDevice device = adapter.getRemoteDevice(address);
            peerName = pending.getString("name", address);
            main.postDelayed(timeout, 20000);
            if (le) {
                ble = device.connectGatt(getContext(), false, callback, BluetoothDevice.TRANSPORT_LE);
                if (ble == null) fail("低功耗蓝牙连接失败");
            } else {
                BluetoothSocket socket = device.createRfcommSocketToServiceRecord(SERIAL);
                classic = socket;
                io.execute(() -> {
                    try {
                        socket.connect();
                        main.post(() -> { if (classic == socket) connected(); });
                    } catch (IOException | RuntimeException e) {
                        main.post(() -> { if (classic == socket) fail("无法连接串口，请检查配对和打印机状态"); });
                    }
                });
            }
        } catch (IOException | RuntimeException e) {
            fail("蓝牙不可用，请检查设备权限和系统配对");
        }
    }

    private void add(BluetoothDevice device, boolean le, String advertised) {
        if (!scanning || device == null) return;
        try {
            int type = device.getType();
            if (le && type == BluetoothDevice.DEVICE_TYPE_CLASSIC || !le && type == BluetoothDevice.DEVICE_TYPE_LE) return;
            JSObject row = new JSObject();
            String mac = device.getAddress();
            JSObject previous = nearby.get(mac);
            if (previous == null && nearby.size() >= 100) return;
            row.put("address", mac);
            String name = device.getName();
            if (name == null || name.isEmpty()) name = advertised;
            if (name == null || name.isEmpty()) name = previous == null ? "未命名设备" : previous.getString("name");
            row.put("name", name);
            row.put("paired", device.getBondState() == BluetoothDevice.BOND_BONDED);
            row.put("transport", le ? "ble" : "classic");
            nearby.put(mac, row);
        } catch (RuntimeException ignored) { }
    }

    private void discoverDevices(boolean le) {
        nearby.clear();
        var paired = adapter.getBondedDevices();
        if (paired != null) for (BluetoothDevice device : paired) add(device, le, null);
        main.postDelayed(finishSearch, 8500);
        if (le) {
            var scanner = adapter.getBluetoothLeScanner();
            if (scanner == null) {
                fail("系统无法搜索低功耗设备，请检查蓝牙开关");
                return;
            }
            scan = new ScanCallback() {
                @Override public void onScanResult(int type, ScanResult result) {
                    if (scan != this || !result.isConnectable()) return;
                    var record = result.getScanRecord();
                    add(result.getDevice(), true, record == null ? null : record.getDeviceName());
                }
                @Override public void onBatchScanResults(List<ScanResult> results) {
                    for (ScanResult result : results) onScanResult(0, result);
                }
                @Override public void onScanFailed(int error) {
                    if (scan == this) fail("低功耗蓝牙搜索失败（" + error + "），请稍后重试");
                }
            };
            scanner.startScan(scan);
        } else {
            discovery = new BroadcastReceiver() {
                @Override public void onReceive(Context context, Intent intent) {
                    if (this != discovery) return;
                    if (BluetoothDevice.ACTION_FOUND.equals(intent.getAction())) {
                        add(IntentCompat.getParcelableExtra(intent, BluetoothDevice.EXTRA_DEVICE, BluetoothDevice.class), false, null);
                    } else if (BluetoothAdapter.ACTION_DISCOVERY_FINISHED.equals(intent.getAction())) found();
                }
            };
            IntentFilter filter = new IntentFilter(BluetoothDevice.ACTION_FOUND);
            filter.addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED);
            ContextCompat.registerReceiver(getContext(), discovery, filter, ContextCompat.RECEIVER_EXPORTED);
            if (!adapter.startDiscovery()) found();
        }
    }

    private void stopSearch() {
        main.removeCallbacks(finishSearch);
        scanning = false;
        if (discovery != null) {
            try { getContext().unregisterReceiver(discovery); } catch (RuntimeException ignored) { }
            discovery = null;
            try { adapter.cancelDiscovery(); } catch (RuntimeException ignored) { }
        }
        if (scan != null) {
            try { adapter.getBluetoothLeScanner().stopScan(scan); } catch (RuntimeException ignored) { }
            scan = null;
        }
    }

    private void found() {
        if (!scanning || pending == null) return;
        stopSearch();
        JSObject answer = new JSObject();
        answer.put("devices", new JSArray(new ArrayList<>(nearby.values())));
        pending.resolve(answer);
        pending = null;
        changed();
    }

    private final BluetoothGattCallback callback = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt gatt, int status, int state) {
            main.post(() -> {
                if (gatt != ble) return;
                if (status != BluetoothGatt.GATT_SUCCESS || state == BluetoothProfile.STATE_DISCONNECTED) {
                    fail("低功耗蓝牙已断开（" + status + "），请核对打印机");
                } else if (state == BluetoothProfile.STATE_CONNECTED) {
                    try {
                        if (!gatt.discoverServices()) fail("设备不支持服务发现");
                    } catch (RuntimeException e) { fail("无法读取低功耗设备服务"); }
                }
            });
        }

        @Override public void onServicesDiscovered(BluetoothGatt gatt, int status) {
            main.post(() -> {
                if (gatt != ble || ready) return;
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    fail("设备服务发现失败（" + status + "）");
                    return;
                }
                for (BluetoothGattService service : gatt.getServices()) {
                    for (BluetoothGattCharacteristic item : service.getCharacteristics()) {
                        if (!PrintFrame.printerChannel(service.getUuid(), item.getUuid())) continue;
                        if ((item.getProperties() & (BluetoothGattCharacteristic.PROPERTY_WRITE |
                            BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE)) != 0) {
                            writable.put(service.getUuid() + "/" + item.getUuid(), item);
                        }
                    }
                }
                if (writable.isEmpty()) fail("没有找到可写的打印通道，请确认设备型号");
                else connected();
            });
        }

        @Override public void onCharacteristicWrite(BluetoothGatt gatt, BluetoothGattCharacteristic c, int status) {
            main.post(() -> {
                if (gatt != ble || channel != c || data == null) return;
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    fail("低功耗蓝牙写入失败（" + status + "），请先核对出纸");
                } else if (pacing == 0 || offset == data.length) writeNext();
                else {
                    main.removeCallbacks(timeout);
                    main.postDelayed(resumeWrite, pacing);
                }
            });
        }
    };

    private void connected() {
        ready = true;
        main.removeCallbacks(timeout);
        main.postDelayed(idle, 120000);
        PluginCall request = pending;
        pending = null;
        request.resolve(snapshot());
        changed();
    }

    private JSObject snapshot() {
        JSObject result = new JSObject();
        result.put("connected", ready);
        result.put("busy", pending != null);
        result.put("sending", ready && pending != null);
        result.put("interrupted", interrupted);
        if (ready) {
            result.put("address", address);
            result.put("name", peerName);
            result.put("transport", ble == null ? "classic" : "ble");
            result.put("channels", new JSArray(new ArrayList<>(writable.keySet())));
        }
        return result;
    }

    private void changed() { notifyListeners("status", snapshot()); }

    @PluginMethod public void status(PluginCall call) { onPage(call, () -> call.resolve(snapshot())); }

    @PluginMethod public void acknowledge(PluginCall call) {
        onPage(call, () -> {
            interrupted = false;
            changed();
            call.resolve();
        });
    }

    @PluginMethod public void send(PluginCall call) {
        onPage(call, () -> {
            if (!ready || pending != null || !address.equals(call.getString("address")) ||
                !(ble == null ? "classic" : "ble").equals(call.getString("transport"))) {
                call.reject("请先连接所选打印机并等待上一项操作完成");
                return;
            }
            // 先校验参数。尚未写入时不能误报出纸风险或断开正常的连接。
            try {
                String raw = call.getString("data", "");
                if (raw.isEmpty() || raw.length() > 262144) {
                    call.reject("打印内容为空或过大");
                    return;
                }
                int pause = call.getInt("pacing", 10);
                if (pause != 0 && pause != 10 && pause != 30) {
                    call.reject("请选择支持的传输节奏");
                    return;
                }
                byte[] bytes = Base64.decode(raw, Base64.NO_WRAP);
                if (!PrintFrame.valid(bytes)) {
                    call.reject("不支持这种打印指令");
                    return;
                }
                BluetoothGattCharacteristic selected = writable.get(call.getString("channel", ""));
                if (ble != null && selected == null) {
                    call.reject("请选择设备说明中指定的可写打印通道");
                    return;
                }
                pending = call;
                interrupted = false;
                pacing = pause;
                changed();
                main.removeCallbacks(idle);
                if (ble != null) {
                    channel = selected;
                    data = bytes;
                    offset = 0;
                    writeNext();
                } else {
                    BluetoothSocket socket = classic;
                    main.postDelayed(timeout, 30000L + (bytes.length / 256L) * pause);
                    io.execute(() -> {
                        try {
                            java.io.OutputStream output = socket.getOutputStream();
                            int chunk = pause == 0 ? bytes.length : 256;
                            for (int pos = 0; pos < bytes.length; pos += chunk) {
                                if (pos > 0) Thread.sleep(pause);
                                output.write(bytes, pos, Math.min(chunk, bytes.length - pos));
                            }
                            output.flush();
                            main.post(() -> { if (classic == socket) sent(); });
                        } catch (IOException | RuntimeException | InterruptedException e) {
                            if (e instanceof InterruptedException) Thread.currentThread().interrupt();
                            main.post(() -> { if (classic == socket) fail("串口发送中断，请核对出纸后再试"); });
                        }
                    });
                }
            } catch (RuntimeException e) {
                if (pending == call) fail("蓝牙已不可用");
                else call.reject("打印数据无效");
            }
        });
    }

    @SuppressWarnings("deprecation")
    private void writeNext() {
        main.removeCallbacks(timeout);
        if (offset == data.length) {
            sent();
            return;
        }
        // 不假定已协商更大的 MTU。上一次写回调到达后才交下一包，每包最长 20 字节。
        int end = PrintFrame.next(data.length, offset);
        byte[] part = Arrays.copyOfRange(data, offset, end);
        offset = end;
        int type = (channel.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) != 0
            ? BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT : BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE;
        try {
            boolean accepted;
            if (Build.VERSION.SDK_INT >= 33) {
                accepted = ble.writeCharacteristic(channel, part, type) == BluetoothStatusCodes.SUCCESS;
            } else {
                channel.setWriteType(type);
                accepted = channel.setValue(part) && ble.writeCharacteristic(channel);
            }
            if (accepted) main.postDelayed(timeout, 7000);
            else fail("设备没有接收数据，请先核对本次出纸");
        } catch (RuntimeException e) { fail("设备已断开或蓝牙权限已撤销"); }
    }

    private void sent() {
        main.removeCallbacks(timeout);
        main.postDelayed(idle, 120000);
        data = null;
        channel = null;
        pending.resolve();
        pending = null;
        if (stopped) reset(null);
        else changed();
    }

    private void fail(String error) { reset(error); }

    private void reset(String error) {
        boolean wasBusy = pending != null || ready;
        boolean sending = pending != null && ready;
        ready = false;
        stopSearch();
        main.removeCallbacks(timeout);
        main.removeCallbacks(idle);
        main.removeCallbacks(resumeWrite);
        writable.clear();
        data = null;
        address = null;
        peerName = null;
        channel = null;
        if (ble != null) {
            try { ble.disconnect(); } catch (RuntimeException ignored) { }
            try { ble.close(); } catch (RuntimeException ignored) { }
            ble = null;
        }
        if (classic != null) {
            BluetoothSocket socket = classic;
            classic = null;
            try { socket.close(); } catch (IOException | RuntimeException ignored) { }
        }
        if (pending != null) {
            String reason = error == null ? "操作已取消" : error;
            if (sending && !reason.contains("出纸")) reason += "，请先核对出纸，避免重复打印";
            pending.reject(reason);
            pending = null;
        }
        if (wasBusy) changed();
    }

    void resetPage() {
        page++;
        // 旧页面已接收不到错误，新页面再次打开打印面板时提醒核对，不自动重发。
        if (pending != null) {
            if (ready) interrupted = true;
            pending.release(bridge);
            pending = null;
        }
        reset(null);
    }

    @Override protected void handleOnStart() { stopped = false; }
    @Override protected void handleOnStop() {
        stopped = true;
        // 停止搜索和闲置连接。正在等待授权、系统配对或已确认的发送均按原超时收尾。
        if (pending == null || scan != null || discovery != null) reset(null);
    }
    @Override protected void handleOnDestroy() { resetPage(); io.shutdownNow(); }
}
