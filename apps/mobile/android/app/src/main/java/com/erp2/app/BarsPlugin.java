package com.erp2.app;

import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.widget.Toolbar;
import androidx.core.widget.TextViewCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsCompat.Type;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import org.json.JSONObject;

/** React 决定当前页、选中项和权限。原生只显示状态，点击不能自行改变路由。 */
@CapacitorPlugin(name = "Bars")
public final class BarsPlugin extends Plugin {
    private Toolbar top;
    private LinearLayout bottom;
    private boolean tabs, keyboard;
    private String selected;

    private final OnBackPressedCallback back = new OnBackPressedCallback(false) {
        @Override public void handleOnBackPressed() {
            notifyListeners("back", new JSObject());
        }
    };

    @Override public void load() {
        top = getActivity().findViewById(R.id.toolbar);
        bottom = getActivity().findViewById(R.id.tabs);
        top.setNavigationContentDescription(R.string.back);
        top.setNavigationOnClickListener(v -> back.handleOnBackPressed());
        getActivity().getOnBackPressedDispatcher().addCallback(getActivity(), back);
        ViewCompat.setOnApplyWindowInsetsListener(getActivity().findViewById(R.id.shell), (view, insets) -> {
            Insets safe = insets.getInsets(Type.systemBars() | Type.displayCutout() | Type.ime());
            view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            keyboard = insets.isVisible(Type.ime());
            showTabs();
            return WindowInsetsCompat.CONSUMED;
        });
    }

    // 退出、换企业和重新加载时撤掉旧企业的标题、菜单和返回回调。
    void resetPage() {
        back.setEnabled(false);
        top.setVisibility(View.GONE);
        top.setTitle("");
        tabs = false;
        selected = null;
        bottom.removeAllViews();
        showTabs();
    }

    private void showTabs() {
        bottom.setVisibility(tabs && !keyboard && bottom.getChildCount() > 0 ? View.VISIBLE : View.GONE);
    }

    private static int icon(String id) {
        return switch (id) {
            case "home" -> R.drawable.ic_home;
            case "docs" -> R.drawable.ic_docs;
            case "stock" -> R.drawable.ic_stock;
            case "products" -> R.drawable.ic_products;
            case "create" -> R.drawable.ic_create;
            default -> R.drawable.ic_more;
        };
    }

    @PluginMethod public void setTabs(PluginCall call) {
        JSArray items = call.getArray("items", new JSArray());
        getActivity().runOnUiThread(() -> {
            bottom.removeAllViews();
            for (int i = 0; i < Math.min(items.length(), 5); i++) {
                JSONObject item = items.optJSONObject(i);
                if (item == null) continue;
                String id = item.optString("id");
                TextView button = (TextView) getActivity().getLayoutInflater().inflate(R.layout.tab, bottom, false);
                button.setTag(id);
                button.setText(item.optString("title"));
                button.setCompoundDrawablesRelativeWithIntrinsicBounds(0, icon(id), 0, 0);
                TextViewCompat.setCompoundDrawableTintList(button, button.getTextColors());
                button.setSelected(id.equals(selected));
                button.setOnClickListener(v -> {
                    JSObject event = new JSObject();
                    event.put("id", id);
                    notifyListeners("tab", event);
                });
                bottom.addView(button);
            }
            showTabs();
            call.resolve();
        });
    }

    @PluginMethod public void setPage(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            boolean modal = call.getBoolean("modal", false);
            top.setVisibility(call.getBoolean("nav", false) ? View.VISIBLE : View.GONE);
            top.setTitle(call.getString("title", ""));
            if (call.getBoolean("back", false)) top.setNavigationIcon(R.drawable.ic_back);
            else top.setNavigationIcon(null);
            // 首页交给系统退到后台。其他页面与弹窗都走网页同一套返回与草稿保护。
            back.setEnabled(modal || call.getBoolean("systemBack", false));
            tabs = call.getBoolean("tabs", false) && !modal;
            selected = call.getString("tab");
            for (int i = 0; i < bottom.getChildCount(); i++) {
                View v = bottom.getChildAt(i);
                v.setSelected(v.getTag().equals(selected));
            }
            showTabs();
            call.resolve();
        });
    }
}
