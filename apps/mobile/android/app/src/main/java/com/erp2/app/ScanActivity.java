package com.erp2.app;

import android.view.Gravity;
import android.widget.FrameLayout;
import android.widget.TextView;
import com.journeyapps.barcodescanner.CaptureActivity;
import com.journeyapps.barcodescanner.DecoratedBarcodeView;

public final class ScanActivity extends CaptureActivity {
    @Override protected DecoratedBarcodeView initializeContent() {
        var view = super.initializeContent();
        // 为细长的一维码两端留足空白。提示文字避开手势横条和三键导航。
        view.getBarcodeView().setMarginFraction(0.03);
        TextView prompt = view.getStatusView();
        var layout = (FrameLayout.LayoutParams) prompt.getLayoutParams();
        float scale = getResources().getDisplayMetrics().density;
        layout.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        layout.bottomMargin = Math.round(68 * scale);
        prompt.setLayoutParams(layout);
        prompt.setBackgroundColor(0xBB000000);
        prompt.setTextColor(0xFFFFFFFF);
        int pad = Math.round(10 * scale);
        prompt.setPadding(pad, pad, pad, pad);
        return view;
    }
}
