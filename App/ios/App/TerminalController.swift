import UIKit
import SafariServices
import WebKit

final class TerminalController: UIViewController, WKNavigationDelegate, WKUIDelegate {
    let vault: DeviceVault
    let push: PushCoordinator
    let cloudAlerts: CloudAlerts
    let letters: DeviceLetters
    let assets = ResidentAssets()
    let playback = Playback()
    let exports = FileExportController()
    private(set) var web: WKWebView!
    private let activity = UIActivityIndicatorView(style: .large)
    private let retry = UIButton(type: .system)
    private(set) var document = UUID()
    var revision = UUID()
    var scope: String?
    var checkingUpdate = false

    init(vault: DeviceVault, push: PushCoordinator, cloudAlerts: CloudAlerts, letters: DeviceLetters) {
        self.vault = vault
        self.push = push
        self.cloudAlerts = cloudAlerts
        self.letters = letters
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError() }

    override func viewDidLoad() {
        super.viewDidLoad()
        title = "小吉终端"
        view.backgroundColor = .systemBackground
        configureNavigation()

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.limitsNavigationsToAppBoundDomains = true
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = [.video]
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.applicationNameForUserAgent = "ProjectSnowIOS/2.1.0"
        let controller = config.userContentController
        if let file = Bundle.main.url(forResource: "WebBridge", withExtension: "js"),
           let code = try? String(contentsOf: file, encoding: .utf8) {
            controller.addUserScript(WKUserScript(source: code, injectionTime: .atDocumentStart,
                                                   forMainFrameOnly: true, in: .page))
            controller.addScriptMessageHandler(Bridge(self), contentWorld: .page, name: "projectSnowIOS")
        }
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.scrollView.keyboardDismissMode = .interactive
        web.allowsLinkPreview = false
        web.isOpaque = false

        retry.setTitle("暂时无法连接，点此重新载入", for: .normal)
        retry.addAction(UIAction { [weak self] _ in self?.loadSite() }, for: .touchUpInside)
        retry.isHidden = true
        for child in [web!, activity, retry] {
            child.translatesAutoresizingMaskIntoConstraints = false
            view.addSubview(child)
        }
        let safe = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: safe.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: safe.trailingAnchor),
            web.topAnchor.constraint(equalTo: safe.topAnchor),
            web.bottomAnchor.constraint(equalTo: view.keyboardLayoutGuide.topAnchor),
            activity.centerXAnchor.constraint(equalTo: safe.centerXAnchor),
            activity.centerYAnchor.constraint(equalTo: safe.centerYAnchor),
            retry.centerXAnchor.constraint(equalTo: safe.centerXAnchor),
            retry.centerYAnchor.constraint(equalTo: safe.centerYAnchor)
        ])

        playback.onChange = { [weak self] state in self?.send(["type": "audio", "state": state]) }
        push.onArrival = { [weak self] id in self?.send(["type": "arrival", "eventId": id]) }
        push.onNotice = { [weak self] ticket in self?.send(["type": "arrival", "ticket": ticket]) }
        push.onStatus = { [weak self] text in self?.notice(text) }
        push.onChange = { [weak self] in self?.send(["type": "notifications"]) }
        loadSite()
    }

    private func configureNavigation() {
        let bell = UIBarButtonItem(image: UIImage(systemName: "bell"), style: .plain,
                                   target: self, action: #selector(toggleNotifications))
        bell.accessibilityLabel = "来信提醒"
        let menu = UIMenu(children: [
            UIAction(title: "检查更新", image: UIImage(systemName: "arrow.down.circle")) { [weak self] _ in
                self?.checkForUpdate()
            },
            UIAction(title: "隐私与素材说明", image: UIImage(systemName: "hand.raised")) { [weak self] _ in
                self?.openSitePage("/privacy/")
            },
            UIAction(title: "访问官网", image: UIImage(systemName: "safari")) { [weak self] _ in
                self?.openSitePage("/official/")
            }
        ])
        let more = UIBarButtonItem(image: UIImage(systemName: "ellipsis.circle"), menu: menu)
        more.accessibilityLabel = "更多"
        navigationItem.leftBarButtonItem = bell
        navigationItem.rightBarButtonItem = more
    }

    @objc private func toggleNotifications() {
        Task { _ = await confirmNotifications(!push.enabled) }
    }

    func foreground(_ active: Bool) {
        guard isViewLoaded else { return }
        if active {
            send(["type": "resume"])
        } else {
            playback.suspend()
            send(["type": "pause", "handoff": cloudAlerts.resign()])
        }
        push.foreground(active)
    }

    func send(_ detail: [String: String]) {
        guard SnowPolicy.document(web.url) else { return }
        // Structured arguments, never interpolation into JavaScript source.
        web.callAsyncJavaScript(
            "window.dispatchEvent(new CustomEvent('projectsnow:ios', { detail: payload }));",
            arguments: ["payload": detail], in: nil, in: .page, completionHandler: { _ in })
    }

    func notice(_ message: String) {
        guard presentedViewController == nil, view.window != nil else { return }
        let dialog = UIAlertController(title: "小吉终端", message: message, preferredStyle: .alert)
        dialog.addAction(UIAlertAction(title: "知道了", style: .default))
        present(dialog, animated: true)
    }

    private func openSitePage(_ path: String) {
        openInformation(URL(string: SnowPolicy.origin + path))
    }

    private func openInformation(_ target: URL?) {
        guard let url = target, SnowPolicy.external(url),
              presentedViewController == nil else { return }
        present(SFSafariViewController(url: url), animated: true)
    }

    private func loadSite() {
        retry.isHidden = true
        activity.startAnimating()
        web.load(URLRequest(url: SnowPolicy.home, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30))
    }

    private func invalidate() {
        exports.cancel()
        playback.suspend()
        document = UUID()
        revision = UUID()
        scope = nil
        cloudAlerts.detach()
        letters.detach()
        push.documentChanged()
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        guard action.request.httpMethod == "GET" else { return decisionHandler(.cancel) }
        if action.targetFrame?.isMainFrame == true && SnowPolicy.document(url) {
            return decisionHandler(.allow)
        }
        if action.targetFrame?.isMainFrame == false && SnowPolicy.frame(url) {
            return decisionHandler(.allow)
        }
        if action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
           SnowPolicy.document(webView.url) {
            openInformation(url)
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let url = response.response.url
        if !response.isForMainFrame { return decisionHandler(SnowPolicy.frame(url) ? .allow : .cancel) }
        guard SnowPolicy.document(url), let http = response.response as? HTTPURLResponse,
              (200...299).contains(http.statusCode), http.mimeType == "text/html" else {
            disconnected()
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        invalidate()
        activity.startAnimating()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        activity.stopAnimating()
        retry.isHidden = true
        web.isHidden = false
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { disconnected() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { disconnected() }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        disconnected()
    }

    private func disconnected() {
        invalidate()
        activity.stopAnimating()
        web.isHidden = true
        retry.isHidden = false
    }

    // Still images use WKWebView's user-operated file input panel. Live camera
    // and microphone capture are not a capability of the chat bridge.
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(.deny)
    }
}
