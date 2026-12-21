package com.erp2.app;

import static java.nio.charset.StandardCharsets.UTF_8;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import com.getcapacitor.Bridge;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.plugin.WebView;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** 远程下发的页面包：下载校验到 files/bundles/<版本>，何时切换、何时记住由页面决定。 */
@CapacitorPlugin(name = "Updater")
public final class UpdaterPlugin extends Plugin {
    /** 外壳能力级别，与 iOS 的 Updater.native 一起改。页面包的 minNative 高于它就不下载。 */
    static final int NATIVE = 1;
    // 下载、清理和启动检查排成一队：不占 Capacitor 的插件线程，同一目录也不会被两件事同时改。
    private static final ExecutorService queue = Executors.newSingleThreadExecutor();

    private static File root(Context context) {
        return new File(context.getFilesDir(), "bundles");
    }

    private static SharedPreferences web(Context context) {
        return context.getSharedPreferences(WebView.WEBVIEW_PREFS_NAME, Context.MODE_PRIVATE);
    }

    /** 在 WebView 加载前调用：记住的目录缺 index.html 就退回内置页面，免得每次启动都是空白页。 */
    static void guard(Context context) {
        String path = web(context).getString(WebView.CAP_SERVER_PATH, "");
        if (!path.isEmpty() && !new File(path, "index.html").isFile()) web(context).edit().putString(WebView.CAP_SERVER_PATH, "").apply();
    }

    /** 正在用的页面版本：记住的远程页面目录名，没有就是安装包自带的版本。后台任务带着它去问服务器。 */
    static String pageVersion(Context context) {
        File dir = child(root(context), web(context).getString(WebView.CAP_SERVER_PATH, ""));
        return dir != null && BundleCheck.VERSION.matcher(dir.getName()).matches() && new File(dir, "index.html").isFile() ? dir.getName() : BuildConfig.VERSION_NAME;
    }

    /** 启动后核对正在用的远程页面是否已被撤回。断网、服务器出错都照常使用，下次启动再查。 */
    static void checkServed(Bridge bridge) {
        File dir = child(root(bridge.getContext()), bridge.getServerBasePath());
        if (dir == null || !BundleCheck.VERSION.matcher(dir.getName()).matches()) return;
        queue.execute(() -> {
            try {
                String source;
                try (InputStream in = new FileInputStream(new File(dir, ".source"))) {
                    source = new String(read(in, 1024), UTF_8).trim();
                }
                if (!SessionStore.allowed(source, BuildConfig.DEBUG)) return;
                byte[] body = get(source + "/api/app/check?version=" + dir.getName(), 3_000, 4096, true);
                if (!new JSONObject(new String(body, UTF_8)).optBoolean("allowed", true)) useBuiltIn(bridge);
            } catch (Exception offline) {
                Log.w("Updater", "页面版本检查未完成", offline);
            }
        });
    }

    /** 忘掉记住的目录并打开安装包里的页面。 */
    private static void useBuiltIn(Bridge bridge) {
        web(bridge.getContext()).edit().putString(WebView.CAP_SERVER_PATH, "").apply();
        bridge.setServerAssetPath(Bridge.DEFAULT_WEB_ASSET_DIR);
    }

    /** path 是页面包根目录下的一级目录时返回它，内置页面（"public"）等返回 null。 */
    private static File child(File root, String path) {
        if (path == null || path.isEmpty()) return null;
        try {
            File dir = new File(path).getCanonicalFile();
            return root.getCanonicalFile().equals(dir.getParentFile()) ? dir : null;
        } catch (IOException e) {
            return null;
        }
    }

    @PluginMethod public void info(PluginCall call) {
        JSObject result = new JSObject();
        result.put("native", NATIVE);
        result.put("path", bridge.getServerBasePath());
        call.resolve(result);
    }

    @PluginMethod public void download(PluginCall call) {
        String version = call.getString("version", ""), server = call.getString("server", "");
        Context context = getContext();
        // 已经下好的当场回：页面每次换版前都来确认一次，不能排在别的下载或启动检查后面干等。
        File ready = BundleCheck.ready(root(context), version);
        if (ready != null) {
            JSObject result = new JSObject();
            result.put("path", ready.getPath());
            call.resolve(result);
            return;
        }
        queue.execute(() -> {
            try {
                JSObject result = new JSObject();
                result.put("path", fetch(context, version, server).getPath());
                call.resolve(result);
            } catch (Exception e) {
                Log.w("Updater", "页面包 " + version + " 未下载", e);
                call.reject(e instanceof BundleCheck.Refused ? e.getMessage() : "页面更新下载失败，请检查网络和可用空间");
            }
        });
    }

    @PluginMethod public void reset(PluginCall call) {
        call.resolve();
        useBuiltIn(bridge);
    }

    @PluginMethod public void prune(PluginCall call) {
        Set<String> keep = new HashSet<>();
        JSArray list = call.getArray("keep", new JSArray());
        for (int i = 0; i < list.length(); i++) keep.add(list.optString(i));
        Context context = getContext();
        queue.execute(() -> {
            File root = root(context);
            for (String path : new String[] {bridge.getServerBasePath(), web(context).getString(WebView.CAP_SERVER_PATH, "")}) {
                File dir = child(root, path);
                if (dir != null) keep.add(dir.getName());
            }
            File[] all = root.listFiles();
            for (File f : all == null ? new File[0] : all) {
                if (keep.contains(f.getName())) continue;
                // 先改名再删：删到一半被打断时，不会留下一个看着完整的版本目录。
                File trash = new File(root, "trash-" + UUID.randomUUID());
                delete(f.renameTo(trash) ? trash : f);
            }
            call.resolve();
        });
    }

    private static File fetch(Context context, String version, String server) throws Exception {
        if (!BundleCheck.VERSION.matcher(version).matches()) throw new BundleCheck.Refused("页面版本号格式不对");
        File root = root(context), dir = new File(root, version);
        if (BundleCheck.ready(root, version) != null) return dir;      // 排队时同一版刚好下完
        // 服务器地址和签名公钥只认安装包里的配置，远程页面改不了它们。
        JSONObject config = builtIn(context);
        String own = config.optString("server", "");
        JSONArray pems = config.optJSONArray("keys");
        List<String> keys = new ArrayList<>();
        for (int i = 0; pems != null && i < pems.length(); i++) keys.add(pems.getString(i));
        if (!own.isEmpty() && keys.isEmpty()) throw new BundleCheck.Refused("这个安装包没有页面签名公钥，不能接收远程页面");
        String base = own.isEmpty() ? server : own;
        if (!SessionStore.allowed(base, BuildConfig.DEBUG)) throw new BundleCheck.Refused("页面更新的服务器地址不对");
        String from = base + "/b/" + version + "/";
        byte[] manifest = get(from + "bundle.json", 15_000, 512 * 1024, true);
        if (!keys.isEmpty()) {
            byte[] sig = get(from + "bundle.sig", 15_000, 4096, false);
            if (sig == null || !BundleCheck.signed(manifest, new String(sig, UTF_8), keys)) throw new BundleCheck.Refused("页面包签名不对");
        }
        BundleCheck.Manifest m;
        try {
            m = BundleCheck.parse(manifest);
        } catch (JSONException e) {
            throw new BundleCheck.Refused("页面包清单格式不对");
        }
        BundleCheck.check(m, version, own, NATIVE);
        File part = new File(root, version + ".part");
        delete(part);
        try {
            if (!part.mkdirs()) throw new IOException("无法创建 " + part);
            for (BundleCheck.Item f : m.files) {
                File out = BundleCheck.inside(part, f.path), parent = out.getParentFile();
                if (!parent.isDirectory() && !parent.mkdirs()) throw new IOException("无法创建 " + parent);
                save(from + f.path, out, f);
            }
            write(new File(part, "bundle.json"), manifest);
            write(new File(part, ".source"), base.getBytes(UTF_8));
            delete(dir); // 上次没写完整的同名目录
            Files.move(part.toPath(), dir.toPath(), StandardCopyOption.ATOMIC_MOVE);
            return dir;
        } catch (Exception e) {
            delete(part);
            throw e;
        }
    }

    private static JSONObject builtIn(Context context) throws IOException, JSONException {
        try (InputStream in = context.getAssets().open("public/app-server.json")) {
            return new JSONObject(new String(read(in, 64 * 1024), UTF_8));
        } catch (FileNotFoundException testBuild) {
            return new JSONObject(); // 测试包不固定服务器，也没有公钥
        }
    }

    private static HttpURLConnection open(String url, int timeout) throws IOException {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setUseCaches(false);
        conn.setConnectTimeout(timeout);
        conn.setReadTimeout(timeout);
        return conn;
    }

    /** 小响应读进内存；optional 的 404 返回 null。 */
    private static byte[] get(String url, int timeout, int limit, boolean required) throws IOException {
        HttpURLConnection conn = open(url, timeout);
        try {
            int status = conn.getResponseCode();
            if (status == 404 && !required) return null;
            if (status != 200) throw new IOException(url + " 返回 " + status);
            try (InputStream in = conn.getInputStream()) {
                return read(in, limit);
            }
        } finally {
            conn.disconnect();
        }
    }

    /** 边下边算 SHA-256，超过清单里的大小立即停。 */
    private static void save(String url, File out, BundleCheck.Item item) throws Exception {
        HttpURLConnection conn = open(url, 15_000);
        try {
            if (conn.getResponseCode() != 200) throw new IOException(url + " 返回 " + conn.getResponseCode());
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            long count = 0;
            try (InputStream in = conn.getInputStream(); OutputStream file = new FileOutputStream(out)) {
                byte[] buf = new byte[65536];
                for (int n; (n = in.read(buf)) != -1;) {
                    count += n;
                    if (count > item.size) break;
                    sha.update(buf, 0, n);
                    file.write(buf, 0, n);
                }
            }
            StringBuilder hex = new StringBuilder();
            for (byte b : sha.digest()) hex.append(Character.forDigit((b >> 4) & 15, 16)).append(Character.forDigit(b & 15, 16));
            if (count != item.size || !hex.toString().equals(item.sha256)) throw new BundleCheck.Refused("页面文件 " + item.path + " 与清单不符");
        } finally {
            conn.disconnect();
        }
    }

    private static byte[] read(InputStream in, int limit) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        for (int n; (n = in.read(buf)) != -1;) {
            if (out.size() + n > limit) throw new IOException("响应超过 " + limit + " 字节");
            out.write(buf, 0, n);
        }
        return out.toByteArray();
    }

    private static void write(File file, byte[] data) throws IOException {
        try (OutputStream out = new FileOutputStream(file)) {
            out.write(data);
        }
    }

    /** 不跟随符号链接，只删目录里自己的东西。 */
    private static void delete(File file) {
        File[] children = Files.isSymbolicLink(file.toPath()) ? null : file.listFiles();
        if (children != null) for (File c : children) delete(c);
        file.delete();
    }
}
