package com.erp2.app;

import static org.junit.Assert.*;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public final class BundleCheckTest {
    @Rule public TemporaryFolder temp = new TemporaryFolder();

    private static final String SHA = "0123456789abcdef".repeat(4);
    private static final String SERVER = "https://erp.example.com";

    private static BundleCheck.Manifest manifest(String... paths) {
        List<BundleCheck.Item> files = new ArrayList<>();
        for (String path : paths) files.add(new BundleCheck.Item(path, SHA, 10));
        return new BundleCheck.Manifest("0.1.1", 1, SERVER, files);
    }

    private static void refused(BundleCheck.Manifest m) {
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.check(m, "0.1.1", SERVER, 1));
    }

    @Test public void acceptsAnOrdinaryBuild() throws Exception {
        BundleCheck.check(manifest("index.html", "assets/index-A1_b.js", "assets/index-A1_b.css", "icon.svg",
            "manifest.webmanifest", "assets/x.woff2", "app-server.json", "version.json"), "0.1.1", SERVER, 1);
        BundleCheck.check(new BundleCheck.Manifest("0.1.1", 1, "", manifest("index.html").files), "0.1.1", "", 2);
    }

    @Test public void manifestMustMatchTheRequestAndThisShell() {
        BundleCheck.Manifest m = manifest("index.html");
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.check(m, "0.1.2", SERVER, 1));
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.check(m, "0.1.1", "", 1));
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.check(m, "0.1.1", "https://other.example.com", 1));
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.check(m, "0.1.1", SERVER, 0));
        refused(manifest("assets/a.js"));
        refused(manifest("Index.html"));
    }

    @Test public void rejectsUnsafeOrUnexpectedPaths() {
        for (String path : List.of("../index.js", "assets/../../x.js", "/abs.js", ".hidden.js", "assets/.x/a.js", "a//b.js",
                "a\\b.js", "a b.js", "a.js/", "", "./a.js", "中文.js", "a.exe", "LICENSE", "a.", "a.js\n",
                "bundle.json", "Bundle.Sig", "x/".repeat(99) + "ab.js")) {
            refused(manifest("index.html", path));
        }
        refused(manifest("index.html", "assets/A.js", "assets/a.JS"));
        refused(manifest("index.html", "x/".repeat(97) + "abcd.js"));
    }

    // R1-6：后缀只看最后一段文件名里最后一个点之后；没有点的文件（名叫 js、html）不算网页文件。和 iOS 的 pathExtension 一样
    @Test public void extensionComesFromTheLastFileName() throws Exception {
        String[][] table = {{"js", ""}, {"a.js", "js"}, {"a/js", ""}, {"a.b/js", ""}, {"a.", ""}, {"a..js", "js"}, {"a.tar.js", "js"},
            {"x/y.min.js", "js"}, {"a.js.", ""}, {"a/b.c/d.js", "js"}, {"a.b-c", "b-c"}, {"_", ""}};
        for (String[] row : table) assertEquals(row[0], row[1], BundleCheck.extension(row[0]));
        for (String path : List.of("js", "html", "css", "assets/js", "assets.js/js", "a.js/html", "x.html/index", "a.", "a.js.")) {
            refused(manifest("index.html", path));
        }
        BundleCheck.check(manifest("index.html", "a..js", "assets.v2/x.min.js", "-.css"), "0.1.1", SERVER, 1);
    }

    // R1-6：bundle.json、bundle.sig 不管大小写都不许列在清单里，手机文件名不分大小写，会盖掉验过签的清单
    @Test public void reservedNamesAnyCase() {
        for (String path : List.of("bundle.json", "Bundle.json", "BUNDLE.JSON", "bundle.Json", "bundle.sig", "Bundle.Sig", "BUNDLE.SIG")) {
            refused(manifest("index.html", path));
        }
    }

    // R1-4：页面每次换版前都会来问一次，已下好的要不联网直接认出来；少一个文件、版本号不对都不算
    @Test public void readyFolderIsFoundWithoutNetwork() throws Exception {
        File root = temp.newFolder("bundles");
        assertNull(BundleCheck.ready(root, "0.1.1"));
        File dir = new File(root, "0.1.1");
        assertTrue(dir.mkdirs());
        Files.write(new File(dir, "index.html").toPath(), new byte[] {1});
        assertNull(BundleCheck.ready(root, "0.1.1"));
        Files.write(new File(dir, "bundle.json").toPath(), new byte[] {1});
        assertEquals(dir, BundleCheck.ready(root, "0.1.1"));
        File part = new File(root, "0.1.2.part");
        assertTrue(new File(part, "index.html").mkdirs());
        Files.write(new File(part, "bundle.json").toPath(), new byte[] {1});
        assertNull(BundleCheck.ready(root, "0.1.2.part"));
        File odd = new File(root, "0.1.3");
        assertTrue(new File(odd, "index.html").mkdirs());      // 同名的是文件夹，不是文件
        Files.write(new File(odd, "bundle.json").toPath(), new byte[] {1});
        assertNull(BundleCheck.ready(root, "0.1.3"));
        for (String v : List.of("", "../0.1.1", "0.1.1/", "0.1")) assertNull(v, BundleCheck.ready(root, v));
    }

    @Test public void longestAllowedPathIs200() throws Exception {
        BundleCheck.Manifest m = manifest("index.html", "x/".repeat(97) + "abc.js");
        assertEquals(200, m.files.get(1).path.length());
        BundleCheck.check(m, "0.1.1", SERVER, 1);
    }

    @Test public void rejectsBadHashesSizesAndCounts() {
        for (BundleCheck.Item bad : List.of(new BundleCheck.Item("a.js", SHA.toUpperCase(), 1), new BundleCheck.Item("a.js", SHA.substring(1), 1),
                new BundleCheck.Item("a.js", SHA, -1), new BundleCheck.Item("a.js", SHA, BundleCheck.MAX_BYTES + 1))) {
            refused(new BundleCheck.Manifest("0.1.1", 1, SERVER, List.of(new BundleCheck.Item("index.html", SHA, 1), bad)));
        }
        List<BundleCheck.Item> big = List.of(new BundleCheck.Item("index.html", SHA, BundleCheck.MAX_BYTES), new BundleCheck.Item("a.js", SHA, 1));
        refused(new BundleCheck.Manifest("0.1.1", 1, SERVER, big));
        String[] paths = new String[BundleCheck.MAX_FILES + 1];
        paths[0] = "index.html";
        for (int i = 1; i < paths.length; i++) paths[i] = "assets/" + i + ".js";
        refused(manifest(paths));
    }

    @Test public void versionsAreStrict() {
        for (String v : List.of("0.1.1", "9999.0.10")) assertTrue(BundleCheck.VERSION.matcher(v).matches());
        for (String v : List.of("0.1", "1.2.3.4", "10000.0.0", "v1.2.3", "1.2.3\n", "../1.2.3", "1.2.3-beta", "１.2.3")) {
            assertFalse(v, BundleCheck.VERSION.matcher(v).matches());
        }
    }

    @Test public void filesStayInsideTheFolder() throws Exception {
        File part = temp.newFolder("0.1.1.part");
        assertEquals(new File(part, "assets/a.js").getCanonicalPath(), BundleCheck.inside(part, "assets/a.js").getCanonicalPath());
        for (String path : List.of("../x.js", "assets/../../x.js", "..", ".")) {
            assertThrows(BundleCheck.Refused.class, () -> BundleCheck.inside(part, path));
        }
        File outside = temp.newFolder("outside");
        Files.createSymbolicLink(new File(part, "link").toPath(), outside.toPath());
        assertThrows(BundleCheck.Refused.class, () -> BundleCheck.inside(part, "link/x.js"));
    }

    private static String pem(KeyPair pair) {
        return "-----BEGIN PUBLIC KEY-----\n" + Base64.getMimeEncoder(64, "\n".getBytes(StandardCharsets.US_ASCII))
            .encodeToString(pair.getPublic().getEncoded()) + "\n-----END PUBLIC KEY-----\n";
    }

    @Test public void signatureMustComeFromABuiltInKey() throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
        generator.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair active = generator.generateKeyPair(), other = generator.generateKeyPair();
        byte[] data = "{\"version\":\"0.1.1\",\"minNative\":1,\"api\":1,\"server\":\"\",\"files\":[]}".getBytes(StandardCharsets.UTF_8);
        Signature signer = Signature.getInstance("SHA256withECDSA");
        signer.initSign(active.getPrivate());
        signer.update(data);
        byte[] der = signer.sign();
        String sig = Base64.getEncoder().encodeToString(der);

        assertTrue(BundleCheck.signed(data, sig + "\n", List.of(pem(active))));
        assertTrue(BundleCheck.signed(data, sig, List.of(pem(other), pem(active))));
        assertTrue(BundleCheck.signed(data, sig, List.of(pem(other) + pem(active))));
        assertTrue(BundleCheck.signed(data, sig, List.of("not a key", pem(active))));
        assertFalse(BundleCheck.signed(data, sig, List.of(pem(other))));
        assertFalse(BundleCheck.signed(data, sig, List.of()));

        byte[] tampered = data.clone();
        tampered[tampered.length - 3] ^= 1;
        assertFalse(BundleCheck.signed(tampered, sig, List.of(pem(active))));
        byte[] broken = der.clone();
        broken[broken.length - 1] ^= 1;
        assertFalse(BundleCheck.signed(data, Base64.getEncoder().encodeToString(broken), List.of(pem(active))));
        for (String garbage : List.of("", "%%%", "AAAA")) assertFalse(BundleCheck.signed(data, garbage, List.of(pem(active))));
    }
}
