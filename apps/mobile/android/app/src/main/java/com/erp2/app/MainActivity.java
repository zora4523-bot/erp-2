package com.erp2.app;

import android.os.Bundle;
import android.webkit.WebSettings;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.WebViewListener;

public final class MainActivity extends BridgeActivity {
    @Override
    protected void onCreate(Bundle state) {
        // Builder 在插件加载后才安装页面监听器，直接在 Plugin.load 里注册会被覆盖。
        BarsPlugin bars = new BarsPlugin();
        DevicePlugin device = new DevicePlugin();
        bridgeBuilder.addPluginInstance(bars).addPluginInstance(device).addWebViewListener(new WebViewListener() {
            @Override public void onPageStarted(WebView view) {
                bars.resetPage();
                device.resetPage();
            }
        });
        registerPlugin(PrinterPlugin.class);
        super.onCreate(state);
        if (bridge == null) return; // 设备没有可用的 WebView，保留 Capacitor 的错误页
        EdgeToEdge.enable(this);
        WebSettings web = bridge.getWebView().getSettings();
        web.setGeolocationEnabled(false);
        web.setAllowFileAccess(false);
        web.setJavaScriptCanOpenWindowsAutomatically(false);
        web.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
    }
}
