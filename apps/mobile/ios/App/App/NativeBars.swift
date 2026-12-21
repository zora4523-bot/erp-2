import UIKit
import Capacitor

/// 半原生外壳：顶上是 iOS 的导航栏，底下是 iOS 的标签栏，中间是和网页、安卓、Windows 共用的页面。
/// 网页每换一页就调用 Bars.setPage，告诉这里标题、要不要返回按钮、要不要标签栏；
/// 用户点了标签、点了返回，或从屏幕左边缘往右滑，这里通知网页去跳转。
/// 始终只有一个网页视图，切换标签不会重新加载。
final class ShellViewController: UINavigationController, UITabBarDelegate {
    private let web = WebViewController()
    private let tabs = UITabBar()
    private var ids: [String] = []
    private var page = Page()
    private var backShown = false
    private static let tabHeight: CGFloat = 49
    private lazy var backItem = UIBarButtonItem(image: UIImage(systemName: "chevron.backward"), style: .plain, target: self, action: #selector(tapBack))

    /// 网页最后一次报来的页面状态。标签换了也照着它重新画，两边不会对不上
    private struct Page {
        var title = ""
        var back = false
        var nav = false
        var tabs = false
        var tab: String?
        var modal = false
    }

    init() {
        super.init(nibName: nil, bundle: nil)
        viewControllers = [web]
        web.bars.shell = self
    }

    required init?(coder: NSCoder) {
        fatalError("只用代码创建")
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.tintColor = UIColor(red: 27 / 255, green: 98 / 255, blue: 201 / 255, alpha: 1)      // 和网页的主色一样

        // 页面在导航栏和标签栏底下滚动，两条栏一直是半透明的磨砂底，不随滚动位置变透明
        let top = UINavigationBarAppearance()
        top.configureWithDefaultBackground()
        navigationBar.standardAppearance = top
        navigationBar.scrollEdgeAppearance = top
        navigationBar.compactAppearance = top
        let bottom = UITabBarAppearance()
        bottom.configureWithDefaultBackground()
        tabs.standardAppearance = bottom
        tabs.scrollEdgeAppearance = bottom

        setNavigationBarHidden(true, animated: false)      // 登录页不要导航栏，登录以后由网页打开
        tabs.delegate = self
        tabs.isHidden = true
        tabs.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(tabs)
        NSLayoutConstraint.activate([
            tabs.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            tabs.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            tabs.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            tabs.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -Self.tabHeight),
        ])

        let edge = UIScreenEdgePanGestureRecognizer(target: self, action: #selector(swipeBack(_:)))
        edge.edges = .left
        view.addGestureRecognizer(edge)
    }

    func setTabs(_ items: [(id: String, title: String, icon: String)]) {
        ids = items.map(\.id)
        tabs.items = items.enumerated().map { index, item in
            UITabBarItem(title: item.title, image: UIImage(systemName: item.icon), tag: index)
        }
        render()      // 换了标签（比如权限变了），按最后一次的页面状态重新选中
    }

    func setPage(title: String, back: Bool, nav: Bool, showTabs: Bool, tab: String?, modal: Bool) {
        page = Page(title: title, back: back, nav: nav, tabs: showTabs, tab: tab, modal: modal)
        render()
    }

    private func render() {
        web.navigationItem.title = page.title
        backShown = page.back && page.nav      // 导航栏藏起来的页面（登录、打印），右滑也不算返回
        web.navigationItem.leftBarButtonItem = backShown ? backItem : nil
        if page.nav == isNavigationBarHidden {
            setNavigationBarHidden(!page.nav, animated: false)
        }
        let shown = page.tabs && !page.modal && !ids.isEmpty      // 页面弹出面板时先收起标签栏，不然会压住面板底部
        tabs.isHidden = !shown
        tabs.selectedItem = page.tab.flatMap { ids.firstIndex(of: $0) }.flatMap { tabs.items?[$0] }
        // 标签栏盖在网页底部，用“安全区”告诉网页让出这一截，页面里现成的刘海屏留白就会让开
        web.additionalSafeAreaInsets.bottom = shown ? Self.tabHeight : 0
    }

    func tabBar(_ tabBar: UITabBar, didSelect item: UITabBarItem) {
        guard ids.indices.contains(item.tag) else { return }
        web.bars.send("tab", ["id": ids[item.tag]])
    }

    @objc private func tapBack() {
        web.bars.send("back")
    }

    @objc private func swipeBack(_ gesture: UIScreenEdgePanGestureRecognizer) {
        if gesture.state == .ended, backShown, gesture.translation(in: view).x > 80 {
            web.bars.send("back")
        }
    }
}

/// 装网页的那一层，顺便把下面的插件登记上
final class WebViewController: CAPBridgeViewController {
    let bars = BarsPlugin()
    private let updater = UpdaterPlugin()

    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(bars)
        bridge?.registerPluginInstance(FaceLoginPlugin())      // 面容 ID 登录和记住密码，见 FaceLogin.swift
        bridge?.registerPluginInstance(ScanPlugin())
        bridge?.registerPluginInstance(SessionVaultPlugin())
        bridge?.registerPluginInstance(FileExportPlugin())
        bridge?.registerPluginInstance(PrintPlugin())
        bridge?.registerPluginInstance(updater)      // 远程下发页面，见 Updater.swift
    }

    /// 冷启动时 Capacitor 在这里换到上次记住的那一版页面。先把文件夹不完整的那一版忘掉，免得白屏
    override func updateAppLocationIfNeeded() {
        UpdaterPlugin.forgetBroken()
        super.updateAppLocationIfNeeded()
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        updater.checkWithdrawn()      // 用的是下发的页面，就在后台问一下这一版撤回了没有
    }
}

/// 网页调用的插件。方法：setTabs、setPage；发给网页的事件：tab（点了哪个标签）、back（要返回）
@objc(BarsPlugin)
public class BarsPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "BarsPlugin"
    public let jsName = "Bars"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "setTabs", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setPage", returnType: CAPPluginReturnPromise),
    ]
    weak var shell: ShellViewController?

    @objc func setTabs(_ call: CAPPluginCall) {
        let items = (call.getArray("items", JSObject.self) ?? []).map {
            (id: $0["id"] as? String ?? "", title: $0["title"] as? String ?? "", icon: $0["icon"] as? String ?? "circle")
        }
        DispatchQueue.main.async {
            self.shell?.setTabs(items)
            call.resolve()
        }
    }

    @objc func setPage(_ call: CAPPluginCall) {
        let title = call.getString("title") ?? ""
        let back = call.getBool("back") ?? false
        let nav = call.getBool("nav") ?? false
        let tabs = call.getBool("tabs") ?? false
        let tab = call.getString("tab")
        let modal = call.getBool("modal") ?? false
        DispatchQueue.main.async {
            self.shell?.setPage(title: title, back: back, nav: nav, showTabs: tabs, tab: tab, modal: modal)
            call.resolve()
        }
    }

    func send(_ event: String, _ data: [String: Any] = [:]) {
        notifyListeners(event, data: data)
    }
}
