package com.erp2.app;

import static org.junit.Assert.*;
import static org.junit.Assume.assumeTrue;
import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Environment;
import android.os.SystemClock;
import android.view.View;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.widget.LinearLayout;
import androidx.appcompat.widget.Toolbar;
import androidx.biometric.BiometricManager;
import androidx.core.content.FileProvider;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.getcapacitor.BridgeWebViewClient;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.nio.file.Files;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.Test;
import org.junit.runner.RunWith;

/** 在打包后的本地页面里走真实 Capacitor 桥，不连业务服务器。 */
@RunWith(AndroidJUnit4.class)
public final class ShellTest {
    private static String evaluate(ActivityScenario<MainActivity> scenario, String script) throws Exception {
        var result = new ArrayBlockingQueue<String>(1);
        scenario.onActivity(a -> a.getBridge().getWebView().evaluateJavascript(script, result::offer));
        return result.poll(3, TimeUnit.SECONDS);
    }

    private static void waitFor(ActivityScenario<MainActivity> scenario, String condition) throws Exception {
        long end = SystemClock.elapsedRealtime() + 10_000;
        do {
            if ("true".equals(evaluate(scenario, condition))) return;
            SystemClock.sleep(50);
        } while (SystemClock.elapsedRealtime() < end);
        fail("页面条件未满足 " + condition);
    }

    private static boolean ready(ActivityScenario<MainActivity> scenario) throws Exception {
        var missing = new AtomicBoolean();
        scenario.onActivity(a -> {
            missing.set(a.getBridge() == null);
            if (missing.get()) assertTrue(a.findViewById(R.id.webview_missing).isShown());
        });
        if (missing.get()) return false;
        waitFor(scenario, "document.readyState === 'complete' && location.protocol === 'https:'");
        if ("true".equals(evaluate(scenario, "location.pathname === '/webview-error.html'"))) {
            waitFor(scenario, "document.body.innerText.indexOf('WebView') >= 0");
            return false;
        }
        waitFor(scenario, "document.documentElement.classList.contains('native-bars') && !!document.querySelector('.login')");
        return true;
    }

    private static final String TEST_SERVER = "https://localhost";

    // 由本机 WebView 返回示例数据。业务代码仍然经过真实的路由、查询缓存和原生桥。
    private static void openTestPage(ActivityScenario<MainActivity> scenario, String route) throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        var prints = new AtomicInteger();
        scenario.onActivity(a -> a.getBridge().getWebView().setWebViewClient(new BridgeWebViewClient(a.getBridge()) {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                String path = request.getUrl().getPath();
                if (path == null || !path.startsWith("/api/")) return super.shouldInterceptRequest(view, request);
                String data = switch (path) {
                    case "/api/me" -> route.equals("/") ? """
                        {"account":{"id":1},"company":null,"companies":[],"invites":[]}
                        """ : """
                        {"account":{"id":1},"companies":[],"invites":[],"company":{"id":2,"name":"测试企业",
                         "today":"2026-01-01","now":"2026-01-01T12:30:00","expires":"2027-01-01","settings":{},
                         "member":{"name":"测试","perms":["product.view","product.edit","stock.view"],"see_cost":false,"own_only":false}}}
                        """;
                    case "/api/docs/6", "/api/docs/6/act" -> {
                        if ("POST".equals(request.getMethod())) prints.incrementAndGet();
                        yield """
                            {"id":6,"no":"RK-6","type":"stock_in","status":"draft","date":"2026-01-01",
                             "created_at":"2026-01-01T12:00:00","total":"3","goods":"3","discount":"0","fee":"0",
                             "can":{"turn":[]},"money":[],"after":[],"printed":PRINTS,
                             "lines":[{"n":1,"name":"测试商品","qty":"1","unit":"瓶","factor":"1","base":"1",
                             "price":"3","net":"3","amount":"3"}]}
                            """.replace("PRINTS", Integer.toString(prints.get()));
                    }
                    case "/api/products" -> """
                        {"total":1,"rows":[{"id":1,"image":7,"name":"测试商品","unit":"瓶","units":[],
                         "stock":"10","low_stock":"0","trade_price":"3","retail_price":"4","active":true}]}
                        """;
                    case "/api/files/7" -> "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'/>";
                    default -> "{\"rows\":[]}";
                };
                return new WebResourceResponse(path.startsWith("/api/files/") ? "image/svg+xml" : "application/json",
                    "utf-8", new ByteArrayInputStream(data.getBytes(StandardCharsets.UTF_8)));
            }
        }));
        SessionStore.write(context, TEST_SERVER, UUID.randomUUID().toString());
        evaluate(scenario, "localStorage.setItem('erp.server',location.origin);location.replace('" + route + "')");
    }

    private static void failSessionRefresh(ActivityScenario<MainActivity> scenario, int status) throws Exception {
        evaluate(scenario, """
            const request = window.fetch
            window.fetch = (url, options) => url.endsWith('/api/me')
              ? Promise.resolve(new Response(JSON.stringify({error:'会话测试错误'}),{
                    status:STATUS, headers:{'Content-Type':'application/json'}}))
              : request(url, options)
            const now = Date.now
            Date.now = () => now() + 70000
            window.dispatchEvent(new Event('visibilitychange'))
            """.replace("STATUS", Integer.toString(status)));
    }

    @Test public void productErrorIsVisibleAboveSheet() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            openTestPage(scenario, "/products?open=new");
            waitFor(scenario, "!!document.querySelector('dialog[open] footer .main')");
            evaluate(scenario, "document.querySelector('dialog[open] footer .main').click()");
            waitFor(scenario, "document.querySelector('.toast.bad span')?.textContent === '请填商品名称'");
            // 旧 WebView 即使能读出文字，提示也可能位于弹窗背后。实际检查文字上下边缘。
            assertEquals("true", evaluate(scenario, """
                (() => {
                    const msg = document.querySelector('.toast.bad span')
                    const r = msg.getBoundingClientRect()
                    msg.style.pointerEvents = 'auto'
                    const visible = [r.top + 1, r.bottom - 2].every(y =>
                        document.elementFromPoint(r.left + r.width / 2, y) === msg)
                    msg.style.pointerEvents = ''
                    return visible
                })()
                """));
            evaluate(scenario, "localStorage.removeItem('erp.server')");
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void expiredSessionReleasesBusinessImages() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            openTestPage(scenario, "/products");
            waitFor(scenario, "document.querySelector('img.thumb')?.src.startsWith('blob:')");
            evaluate(scenario, """
                const image = document.querySelector('img.thumb').src
                const revoke = URL.revokeObjectURL.bind(URL)
                URL.revokeObjectURL = url => { if (url === image) window.released = true; revoke(url) }
                """);
            failSessionRefresh(scenario, 401);
            waitFor(scenario, "window.released && !!document.querySelector('input[autocomplete=username]')");
            assertNull(SessionStore.read(context, TEST_SERVER));
            evaluate(scenario, "localStorage.removeItem('erp.server')");
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void sessionErrorReleasesSystemBack() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            openTestPage(scenario, "/products");
            waitFor(scenario, "document.querySelector('img.thumb')?.src.startsWith('blob:')");
            scenario.onActivity(a -> assertTrue(a.getOnBackPressedDispatcher().hasEnabledCallbacks()));
            failSessionRefresh(scenario, 403);
            waitFor(scenario, "document.querySelector('.center-page')?.innerText.includes('会话测试错误')");
            scenario.onActivity(a -> {
                assertEquals(View.GONE, a.findViewById(R.id.toolbar).getVisibility());
                assertEquals(View.GONE, a.findViewById(R.id.tabs).getVisibility());
                assertFalse(a.getOnBackPressedDispatcher().hasEnabledCallbacks());
            });
            evaluate(scenario, "localStorage.removeItem('erp.server')");
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void confirmedPrintUpdatesDetailOnReturn() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            openTestPage(scenario, "/doc/6");
            waitFor(scenario, "document.querySelector('.facts')?.innerText.includes('0 次')");
            evaluate(scenario, "document.querySelector('a[href=\"/print/doc/6\"]').click()");
            waitFor(scenario, "!!document.querySelector('.print-bar .main')");
            // 模拟系统已接单，计数与返回仍走页面和上面的接口。
            evaluate(scenario, """
                const cap = window.Capacitor, invoke = cap.nativePromise, request = window.fetch
                cap.nativePromise = (name, ...rest) => name === 'ErpPrinter'
                    ? Promise.resolve({submitted:true}) : invoke(name, ...rest)
                window.fetch = (url, options) => {
                    if (url.endsWith('/docs/6/act')) window.recorded = JSON.parse(options.body).do
                    if (window.recorded && url.endsWith('/docs/6')) window.fetched = true
                    return request(url, options)
                }
                document.querySelector('.print-bar .main').click()
                """);
            waitFor(scenario, "window.recorded === 'printed' && !document.querySelector('.print-bar .main').disabled");
            scenario.onActivity(a -> a.getOnBackPressedDispatcher().onBackPressed());
            waitFor(scenario, "window.fetched && document.querySelector('.facts')?.innerText.includes('1 次')");
            evaluate(scenario, "localStorage.removeItem('erp.server')");
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void logoutDoesNotWaitForNetwork() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            openTestPage(scenario, "/");
            waitFor(scenario, "document.body?.innerText.includes('退出登录')");
            evaluate(scenario, """
                window.fetch = (url, options) => {
                    if (url.endsWith('/api/logout') && options.keepalive) sessionStorage.setItem('revoking', 'yes')
                    return new Promise(() => {})
                }
                document.querySelector('button.link').click()
                """);
            waitFor(scenario, "document.querySelector('input[autocomplete=username]') !== null");
            assertEquals("true", evaluate(scenario, "sessionStorage.getItem('revoking') === 'yes'"));
            assertNull(SessionStore.read(context, TEST_SERVER));
            evaluate(scenario, "localStorage.removeItem('erp.server');sessionStorage.removeItem('revoking')");
        } finally {
            SessionStore.clear(context);
        }
    }

    @Test public void scannerOnlyDeliversForegroundEventsUntilDisabled() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        String action = "com.example.scanner.BARCODE";
        String input = "window.Capacitor.Plugins.ErpInput";
        Intent event = new Intent(action).setPackage(context.getPackageName());
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            evaluate(scenario, "window.codes = []; " + input + ".addListener('barcode', x => codes.push(x.code))"
                + ".then(()=>" + input + ".listen({enabled:true,action:'" + action + "',extra:'scan'}))"
                + ".then(()=>window.listening = true)");
            waitFor(scenario, "window.listening === true");
            evaluate(scenario, input + ".listen({enabled:true,action:'android.wrong',extra:'n'})"
                + ".catch(e=>window.invalidAction=e.message)");
            waitFor(scenario, "window.invalidAction && window.invalidAction.indexOf('广播')>=0");
            context.sendBroadcast(new Intent(action + ".other").setPackage(context.getPackageName()).putExtra("scan", "wrong"));
            context.sendBroadcast(new Intent(event).putExtra("bad", "wrong"));
            context.sendBroadcast(new Intent(event).putExtra("scan", "A01"));
            waitFor(scenario, "codes.join(',') === 'A01'");
            scenario.moveToState(androidx.lifecycle.Lifecycle.State.CREATED);
            context.sendBroadcast(new Intent(event).putExtra("scan", "in-background"));
            scenario.moveToState(androidx.lifecycle.Lifecycle.State.RESUMED);
            context.sendBroadcast(new Intent(event).putExtra("scan", "A02"));
            waitFor(scenario, "codes.join(',') === 'A01,A02'");
            evaluate(scenario, input + ".listen({enabled:false}).then(()=>window.listening=false)");
            waitFor(scenario, "window.listening === false");
            context.sendBroadcast(new Intent(event).putExtra("scan", "disabled"));
            SystemClock.sleep(200);
            assertEquals("2", evaluate(scenario, "codes.length"));
        }
    }

    @Test public void radioRejectsSendWhenNoPrinterIsConnected() throws Exception {
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            String radio = "window.Capacitor.Plugins.ErpRadio";
            evaluate(scenario, radio + ".disconnect().then(()=>" + radio + ".status()).then(s=>window.printerState=s)");
            waitFor(scenario, "window.printerState && printerState.connected === false && printerState.busy === false");
            evaluate(scenario, radio + ".send({address:'',data:'QUJD'}).catch(e=>window.radioError=e.message)");
            waitFor(scenario, "window.radioError && window.radioError.indexOf('请先连接')>=0");
        }
    }

    @Test public void faceLoginStaysOffWhenNothingIsEnrolled() throws Exception {
        var context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assumeTrue(BiometricManager.from(context).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) != BiometricManager.BIOMETRIC_SUCCESS);
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            String face = "window.Capacitor.Plugins.FaceLogin";
            evaluate(scenario, face + ".check().then(r=>window.faceKind=r)");
            waitFor(scenario, "window.faceKind && faceKind.ok === false && faceKind.kind === 'none' && faceKind.name.length > 0");
            evaluate(scenario, face + ".load({key:'none|1',reason:'登录'}).then(r=>window.faceKey=r)");
            waitFor(scenario, "window.faceKey && faceKey.missing === true");
            evaluate(scenario, face + ".save({key:'none|1',value:'钥匙'}).catch(e=>window.faceError=e.message)");
            waitFor(scenario, "window.faceError && faceError.indexOf('录入了指纹') >= 0");
            assertFalse(FaceVault.prefs(context).contains("none|1"));
        }
    }

    @Test public void imageShareWritesOnlyPngAndReloadCancelsPartialFile() throws Exception {
        var test = InstrumentationRegistry.getInstrumentation();
        var context = test.getTargetContext();
        var dir = new File(context.getCacheDir(), "outgoing");
        var before = dir.listFiles();
        int size = before == null ? 0 : before.length;
        var chooser = test.addMonitor(new IntentFilter(Intent.ACTION_CHOOSER), null, true);
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            String share = "window.Capacitor.Plugins.ErpShare";
            String write = share + ".begin().then(()=>" + share + ".write(";
            evaluate(scenario, write + "{data:'QUJD',last:true})).catch(e=>window.imageFailed=true)");
            waitFor(scenario, "window.imageFailed === true");
            assertEquals(0, chooser.getHits());
            assertEquals(size, dir.listFiles().length);
            evaluate(scenario, write + "{data:'iVBORw0KGgo=',last:false})).then(()=>window.uploaded=true)");
            waitFor(scenario, "window.uploaded === true");
            assertEquals(size+1, dir.listFiles().length);
            evaluate(scenario, "location.reload()");
            waitFor(scenario, "window.uploaded === undefined");
            assertTrue(ready(scenario));
            evaluate(scenario, share + ".cancel().then(()=>window.cancelled=true)");
            waitFor(scenario, "window.cancelled === true");
            assertEquals(size, dir.listFiles().length);
            assertEquals(0, chooser.getHits());
        } finally {
            test.removeMonitor(chooser);
        }
    }

    @Test public void reloadReleasesPartialExport() throws Exception {
        var test = InstrumentationRegistry.getInstrumentation();
        var context = test.getTargetContext();
        File file = File.createTempFile("export-", ".xlsx", context.getExternalFilesDir(Environment.DIRECTORY_PICTURES));
        var uri = FileProvider.getUriForFile(context, context.getPackageName() + ".fileprovider", file);
        // 只替换系统选择器的返回值。选择、分块写和页面重载都经过应用的真实桥。
        IntentFilter export = new IntentFilter(Intent.ACTION_CREATE_DOCUMENT);
        export.addCategory(Intent.CATEGORY_OPENABLE);
        export.addDataType("*/*");
        var result = new Instrumentation.ActivityResult(Activity.RESULT_OK, new Intent().setData(uri));
        var mock = test.addMonitor(export, result, true);
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            String choose = "window.Capacitor.Plugins.ErpDevice.createFile({name:'测试.xlsx'}).then(() => " +
                "window.Capacitor.Plugins.ErpDevice.writeFile(";
            evaluate(scenario, choose + "{data:'QUJD',last:false})).then(()=>window.first=true)");
            waitFor(scenario, "window.first === true");
            evaluate(scenario, "location.reload()");
            waitFor(scenario, "window.first === undefined");
            assertTrue(ready(scenario));
            evaluate(scenario, choose + "{data:'RA==',last:true})).then(()=>window.second=true)");
            waitFor(scenario, "window.second === true");
            assertArrayEquals(new byte[] { 'D' }, Files.readAllBytes(file.toPath()));
        } finally {
            test.removeMonitor(mock);
            Files.deleteIfExists(file.toPath());
        }
    }

    @Test public void canLeaveServerRequiringUpgrade() throws Exception {
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            assumeTrue(ready(scenario));
            // 在调试包的登录页模拟 /open 拒绝低版本。改服务器后不应跳回同一个升级页。
            evaluate(scenario, """
                window.fetch = async () => new Response(JSON.stringify({code:'upgrade', need:'99.0.0'}), {
                    status:426, headers:{'Content-Type':'application/json'}
                })
                const field = document.querySelector('input[inputmode=url]')
                field.focus()
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field,'http://127.0.0.1:1')
                field.dispatchEvent(new Event('input',{bubbles:true}))
                field.blur()
                """);
            waitFor(scenario, "document.body.innerText.includes('99.0.0')");
            evaluate(scenario, "document.querySelector('.login button').click()");
            waitFor(scenario, "document.querySelector('input[inputmode=url]')?.value === ''");
        }
    }

    @Test public void pageDrivesNativeBarsAndReceivesClicks() throws Exception {
        try (var scenario = ActivityScenario.launch(MainActivity.class)) {
            if (!ready(scenario)) return;
            scenario.onActivity(a -> assertEquals(View.GONE, a.findViewById(R.id.tabs).getVisibility()));
            evaluate(scenario, """
                window.testBars = Capacitor.Plugins.Bars
                testBars.addListener('tab', e => window.selectedTab = e.id)
                testBars.addListener('back', () => window.wentBack = true)
                testBars.setPage({nav:true,title:'测试企业',tabs:true,tab:'stock',back:true,systemBack:true})
                  .then(() => testBars.setTabs({items:[{id:'stock',title:'库存'},{id:'more',title:'更多'}]}))
                  .then(() => window.barsReady = true)
                """);
            waitFor(scenario, "window.barsReady === true");
            scenario.onActivity(a -> {
                Toolbar top = a.findViewById(R.id.toolbar);
                LinearLayout tabs = a.findViewById(R.id.tabs);
                assertEquals("测试企业", top.getTitle());
                assertNotNull(top.getNavigationIcon());
                assertEquals(View.VISIBLE, tabs.getVisibility());
                assertEquals(2, tabs.getChildCount());
                assertTrue(tabs.getChildAt(0).isSelected());
                tabs.getChildAt(1).performClick();
                assertFalse(tabs.getChildAt(1).isSelected());
                a.getOnBackPressedDispatcher().onBackPressed();
            });
            waitFor(scenario, "window.selectedTab === 'more' && window.wentBack === true");
            evaluate(scenario, "testBars.setPage({nav:true,back:false,tabs:true,modal:true}).then(() => window.panelReady = true)");
            waitFor(scenario, "window.panelReady === true");
            scenario.onActivity(a -> {
                assertNull(((Toolbar) a.findViewById(R.id.toolbar)).getNavigationIcon());
                assertEquals(View.GONE, a.findViewById(R.id.tabs).getVisibility());
            });
        }
    }
}
