package com.erp2.app;

import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.util.Base64;
import androidx.core.content.FileProvider;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.Arrays;

/** 只分享当前生成的单据图片。临时只读 URI 由系统交给用户选择的应用。 */
@CapacitorPlugin(name = "ErpShare")
public final class SharePlugin extends Plugin {
    private static final byte[] PNG = { (byte) 137, 80, 78, 71, 13, 10, 26, 10 };
    private File source;
    private FileOutputStream out;
    private int written;

    @PluginMethod public synchronized void begin(PluginCall call) {
        if (source != null) {
            call.reject("另一个分享正在进行");
            return;
        }
        try {
            File folder = new File(getContext().getCacheDir(), "outgoing");
            if (!folder.isDirectory() && !folder.mkdir()) throw new IOException();
            File[] files = folder.listFiles();
            if (files != null) {
                for (File f : files) if (f.lastModified() < System.currentTimeMillis() - 86400000L) f.delete();
            }
            source = File.createTempFile("ERP-", ".png", folder);
            out = new FileOutputStream(source);
            written = 0;
            call.resolve();
        } catch (IOException | RuntimeException e) {
            reset();
            call.reject("无法生成分享文件，请检查可用空间");
        }
    }

    static Intent imageIntent(Uri uri) {
        Intent send = new Intent(Intent.ACTION_SEND).setType("image/png").putExtra(Intent.EXTRA_STREAM, uri);
        send.setClipData(ClipData.newRawUri("单据图片", uri));
        return send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
    }

    @PluginMethod public synchronized void write(PluginCall call) {
        try {
            String data = call.getString("data", "");
            if (out == null || data.length() > 262144 || data.isEmpty()) throw new IOException();
            byte[] part = Base64.decode(data, Base64.NO_WRAP);
            if (written == 0 && !Arrays.equals(Arrays.copyOf(part, PNG.length), PNG)) throw new IOException();
            written += part.length;
            if (written > 24 * 1024 * 1024) throw new IOException();
            out.write(part);
            if (call.getBoolean("last", false)) {
                out.close();
                out = null;
                Uri uri = FileProvider.getUriForFile(getContext(), getContext().getPackageName() + ".fileprovider", source);
                getActivity().startActivity(Intent.createChooser(imageIntent(uri), "分享单据图片"));
                source = null;
            }
            call.resolve();
        } catch (IOException | RuntimeException e) {
            reset();
            call.reject("单据图片无法分享，请先保存到本机");
        }
    }

    private synchronized void reset() {
        if (out != null) try { out.close(); } catch (IOException ignored) { }
        if (source != null) source.delete();
        source = null;
        out = null;
    }

    @PluginMethod public void cancel(PluginCall call) { reset(); call.resolve(); }
    void resetPage() { bridge.execute(this::reset); }
    @Override protected void handleOnDestroy() { reset(); }
}
