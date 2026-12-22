package com.erp2.app;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** 远程页面包的清单、路径和签名检查。规则与服务器上传时相同，不碰 Android 接口，便于在电脑上测。 */
final class BundleCheck {
    static final Pattern VERSION = Pattern.compile("\\d{1,4}\\.\\d{1,4}\\.\\d{1,4}");
    private static final Pattern PATH = Pattern.compile("(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*");
    private static final Pattern SHA256 = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern PEM = Pattern.compile("-----BEGIN PUBLIC KEY-----([A-Za-z0-9+/=\\s]+)-----END PUBLIC KEY-----");
    private static final List<String> TYPES = Arrays.asList(
        "html", "js", "css", "json", "svg", "png", "jpg", "jpeg", "webp", "ico", "woff2", "txt", "webmanifest", "map");
    static final int MAX_FILES = 300;
    // 30 MB 按 MiB 算，比服务器可能用的十进制略宽，服务器收下的包这里不会拒。
    static final long MAX_BYTES = 30L * 1024 * 1024;

    /** 能直接给用户看的拒绝原因。网络和磁盘错误不用它。 */
    static final class Refused extends IOException {
        Refused(String message) { super(message); }
    }

    static final class Item {
        final String path, sha256;
        final long size;
        Item(String path, String sha256, long size) { this.path = path; this.sha256 = sha256; this.size = size; }
    }

    static final class Manifest {
        final String version, server;
        final int minNative;
        final List<Item> files;
        Manifest(String version, int minNative, String server, List<Item> files) {
            this.version = version; this.minNative = minNative; this.server = server; this.files = files;
        }
    }

    static Manifest parse(byte[] data) throws JSONException {
        JSONObject json = new JSONObject(new String(data, StandardCharsets.UTF_8));
        JSONArray list = json.getJSONArray("files");
        List<Item> files = new ArrayList<>();
        for (int i = 0; i < list.length(); i++) {
            JSONObject f = list.getJSONObject(i);
            files.add(new Item(f.getString("path"), f.getString("sha256"), f.getLong("size")));
        }
        return new Manifest(json.getString("version"), json.getInt("minNative"), json.getString("server"), files);
    }

    /** 清单必须正是要的版本、属于内置服务器、本外壳能跑，文件列表符合上传规则。 */
    static void check(Manifest m, String version, String server, int nativeLevel) throws Refused {
        if (!m.version.equals(version)) throw new Refused("页面包版本与请求的不一致");
        if (!m.server.equals(server)) throw new Refused("页面包不属于本应用的服务器");
        if (m.minNative > nativeLevel) throw new Refused("页面包需要更新应用后才能使用");
        if (m.files.size() > MAX_FILES) throw new Refused("页面包文件太多");
        Set<String> seen = new HashSet<>();
        long total = 0;
        boolean index = false;
        for (Item f : m.files) {
            String lower = f.path.toLowerCase(Locale.ROOT);
            if (f.path.length() > 200 || !PATH.matcher(f.path).matches() || !TYPES.contains(extension(lower))
                    || lower.equals("bundle.json") || lower.equals("bundle.sig") || !seen.add(lower)) {
                throw new Refused("页面包里有不允许的文件名");
            }
            if (!SHA256.matcher(f.sha256).matches() || f.size < 0 || f.size > MAX_BYTES) throw new Refused("页面包清单格式不对");
            total += f.size;
            index |= f.path.equals("index.html");
        }
        if (total > MAX_BYTES) throw new Refused("页面包太大");
        if (!index) throw new Refused("页面包缺少 index.html");
    }

    /** 最后一段文件名里最后一个点后面的部分，没有点就是空的：名叫 js 的文件不算 .js，和 iOS 的 pathExtension 一样。 */
    static String extension(String path) {
        String name = path.substring(path.lastIndexOf('/') + 1);
        int dot = name.lastIndexOf('.');
        return dot < 0 ? "" : name.substring(dot + 1);
    }

    /** 这一版已经完整下好（整个文件夹是下完才改名过来的）就返回它的目录，否则 null。不联网，只看两个文件在不在。 */
    static File ready(File root, String version) {
        File dir = new File(root, version);
        return VERSION.matcher(version).matches() && new File(dir, "index.html").isFile() && new File(dir, "bundle.json").isFile() ? dir : null;
    }

    /** 文件必须落在目录之内。路径规则已挡住 ..，这里再按真实路径核对一次，防符号链接。 */
    static File inside(File dir, String path) throws IOException {
        File file = new File(dir, path);
        if (!file.getCanonicalPath().startsWith(dir.getCanonicalPath() + File.separator)) throw new Refused("页面包文件路径越界");
        return file;
    }

    /** 任一内置公钥验过清单原样字节即可。公钥读不出或签名格式不对都算没签。 */
    static boolean signed(byte[] manifest, String signature, List<String> pems) {
        byte[] der;
        try {
            der = Base64.getMimeDecoder().decode(signature.trim());
        } catch (IllegalArgumentException e) {
            return false;
        }
        for (String pem : pems) {
            Matcher block = PEM.matcher(pem);
            while (block.find()) {
                try {
                    PublicKey key = KeyFactory.getInstance("EC").generatePublic(
                        new X509EncodedKeySpec(Base64.getMimeDecoder().decode(block.group(1))));
                    Signature verify = Signature.getInstance("SHA256withECDSA");
                    verify.initVerify(key);
                    verify.update(manifest);
                    if (verify.verify(der)) return true;
                } catch (Exception wrong) {
                    // 这把公钥不可用或签名不是合法 DER，试下一把。
                }
            }
        }
        return false;
    }
}
