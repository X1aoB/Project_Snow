import WebKit
import UIKit

@MainActor
final class Bridge: NSObject, WKScriptMessageHandlerWithReply {
    private weak var host: TerminalController?
    private var transfers = 0

    init(_ host: TerminalController) { self.host = host }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        let frame = message.frameInfo
        guard let host, message.name == "projectSnowIOS", message.webView === host.web,
              frame.isMainFrame, frame.securityOrigin.protocol == "https",
              frame.securityOrigin.host == SnowPolicy.home.host, [0, 443].contains(frame.securityOrigin.port),
              SnowPolicy.document(frame.request.url), SnowPolicy.document(host.web.url),
              let object = message.body as? [String: Any], object.count == 3,
              let version = object["v"] as? NSNumber, CFGetTypeID(version) != CFBooleanGetTypeID(), version == 1,
              let action = object["action"] as? String, let args = object["args"] as? [String: Any],
              JSONSerialization.isValidJSONObject(args),
              let data = try? JSONSerialization.data(withJSONObject: args), data.count <= 24576 else {
            return replyHandler(nil, "unavailable")
        }
        let document = host.document, revision = host.revision
        let sessionBound = ["export", "notifications", "noticeState", "reminder", "records", "takeNotice",
                            "vault", "localLetters"].contains(action)
        Task { @MainActor in
            guard document == host.document, SnowPolicy.document(host.web.url),
                  !sessionBound || revision == host.revision else { return replyHandler(nil, "unavailable") }
            let response = await self.run(action, args, host)
            guard document == host.document, SnowPolicy.document(host.web.url),
                  !sessionBound || revision == host.revision else {
                return replyHandler(nil, "unavailable")
            }
            replyHandler(response, nil)
        }
    }

    private func bool(_ value: Any?) -> Bool? {
        guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
        return number.boolValue
    }

    private func run(_ action: String, _ args: [String: Any], _ host: TerminalController) async -> Any {
        switch action {
        case "ready" where args.isEmpty:
            host.push.listenerReady()
            return true
        case "session":
            return await bind(args, host)
        case "vault":
            guard let scope = host.scope else { return NSNull() }
            do { return try host.vault.line(args, scope: scope, willChange: host.letters.lineChanging) }
            catch { return NSNull() }
        case "notifications" where args.isEmpty:
            guard host.scope?.hasPrefix("account:") == true else { return NSNull() }
            // This reports the device's choice for this account. Checking
            // the choice never asks for OS permission or registers a token.
            return ["enabled": host.push.enabled]
        case "notifications" where args.count == 1:
            guard let enabled = bool(args["enabled"]) else { return false }
            return await host.confirmNotifications(enabled)
        case "noticeState" where args.isEmpty:
            guard host.scope?.hasPrefix("account:") == true,
                  let state = await host.push.noticeState() else { return NSNull() }
            return state
        case "records":
            return await host.cloudAlerts.action(args, host: host)
        case "localLetters":
            return await host.letters.action(args, host: host)
        case "takeNotice" where args.count == 1:
            guard host.scope?.hasPrefix("account:") == true,
                  UIApplication.shared.applicationState == .active,
                  let ticket = args["ticket"] as? String, SnowPolicy.uuid(ticket),
                  let tap = host.push.takeNotice(ticket) else { return NSNull() }
            switch tap.source {
            case .records: guard host.cloudAlerts.acceptsTap() else { return NSNull() }
            case .reminder: guard host.push.reminder.enabled else { return NSNull() }
            case .letter: guard host.letters.acceptsTap() else { return NSNull() }
            }
            return tap.destination(now: Int64(Date().timeIntervalSince1970 * 1000))
        case "reminder" where args.count == 1:
            guard host.scope?.hasPrefix("account:") == true else { return false }
            if let enabled = bool(args["enabled"]) {
                return await host.confirmReminder(enabled)
            }
            guard let number = args["at"] as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  let at = number as? Int64, (0...9_007_199_254_740_991).contains(at) else { return false }
            return await host.push.reminder.schedule(at)
        case "audio" where args.count == 1:
            guard let active = bool(args["active"]),
                  !active || UIApplication.shared.applicationState == .active else { return false }
            return host.playback.setActive(active)
        case "update" where args.isEmpty:
            host.checkForUpdate()
            return true
        case "export":
            return await host.exports.handle(args, on: host)
        case "asset" where args.count == 1:
            guard let path = args["path"] as? String, SnowPolicy.mime(path) != nil,
                  let assets = host.assets, transfers < 3 else { return NSNull() }
            transfers += 1
            defer { transfers -= 1 }
            guard let file = await assets.read(path) else { return NSNull() }
            return file
        default:
            return NSNull()
        }
    }

    private func bind(_ args: [String: Any], _ host: TerminalController) async -> Bool {
        host.exports.cancel()
        let revision = UUID()
        host.revision = revision
        host.scope = nil
        host.cloudAlerts.detach()
        if args.isEmpty {
            host.letters.beginBinding(nil)
            host.cloudAlerts.bind(nil)
            host.push.leave()
            return true
        }
        // Don't leave a timer live while the next identity awaits verification.
        host.push.beginBinding()
        let binding: AccountBinding?
        let scope: String
        if args.count == 2, let owner = args["history_scope"] as? String,
           let session = args["session_id"] as? String, let account = AccountBinding(owner: owner, session: session) {
            binding = account
            scope = "account:" + owner
        } else if args.count == 1, let guest = args["guest"] as? String,
                  SnowPolicy.matches(guest, "(?::[a-f0-9]{32})?") {
            binding = nil
            scope = "guest" + guest
        } else {
            host.letters.beginBinding(nil)
            return false
        }

        host.letters.beginBinding(binding)
        let verified = await PrivateHTTP.shared.verify(binding)
        guard host.revision == revision, SnowPolicy.document(host.web.url) else { return false }
        guard verified else {
            host.letters.beginBinding(nil)
            host.push.documentChanged()
            return false
        }
        host.scope = scope
        host.letters.verified(binding)
        host.cloudAlerts.bind(binding)
        host.push.bind(binding)
        return true
    }
}

extension TerminalController {
    func confirmNotifications(_ enabled: Bool) async -> Bool {
        await confirmNoticeChange(enabled, local: false)
    }

    func confirmReminder(_ enabled: Bool) async -> Bool {
        if !enabled {
            let result = push.reminder.disable()
            send(["type": "notifications"])
            return result
        }
        return await confirmNoticeChange(true, local: true)
    }

    private func confirmNoticeChange(_ enabled: Bool, local: Bool) async -> Bool {
        guard presentedViewController == nil, view.window != nil,
              UIApplication.shared.applicationState == .active else { return false }
        guard scope?.hasPrefix("account:") == true else {
            notice("请先登录小吉终端，再设置来信提醒。")
            return false
        }
        let revision = self.revision
        let consent = push.reminder.consentRevision
        let question = local ? "开启本机到时查看提醒？" : (enabled ? "开启来信推送？" : "关闭来信推送？")
        let text: String
        if local {
            text = "系统允许后，本机会在预计可查看时提醒你，届时可能还没有新消息。提醒不显示角色或正文，不需要登记推送，不会调用模型或开启后台计费。"
        } else {
            text = enabled
                ? "允许后，本机会把安装标识、推送环境、Apple 推送令牌及其摘要、授权编号发给小吉终端，与这次登录绑定。撤销时会核对原会话编号。锁屏不显示正文，开启推送不会授权后台付费调用。"
                : "本机将停止来信推送并申请撤销登记。本机到时查看提醒单独设置。已授权的后台来信仍可能产生费用，可在「通讯线路」关闭。"
        }
        let accepted: Bool = await withCheckedContinuation { continuation in
            let sheet = UIAlertController(title: question, message: text, preferredStyle: .alert)
            sheet.addAction(UIAlertAction(title: "取消", style: .cancel) { _ in continuation.resume(returning: false) })
            sheet.addAction(UIAlertAction(title: enabled ? "开启" : "关闭", style: .default) { _ in
                continuation.resume(returning: true)
            })
            present(sheet, animated: true)
        }
        guard accepted, revision == self.revision, UIApplication.shared.applicationState == .active else { return false }
        let acceptedChange: Bool
        if local {
            guard consent == push.reminder.consentRevision else { return false }
            acceptedChange = await push.reminder.enable()
        } else {
            acceptedChange = await push.setEnabled(enabled)
        }
        guard revision == self.revision else { return false }
        send(["type": "notifications"])
        return acceptedChange
    }

    func checkForUpdate() {
        guard !checkingUpdate, presentedViewController == nil else { return }
        guard let id = Bundle.main.object(forInfoDictionaryKey: "SnowStoreID") as? String,
              SnowPolicy.matches(id, "[1-9][0-9]{5,15}"),
              let current = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String else {
            notice("中国大陆 App Store 暂未提供可下载的版本。")
            return
        }
        checkingUpdate = true
        Task {
            defer { checkingUpdate = false }
            do {
                guard let (latest, notes) = try await PrivateHTTP.shared.storeVersion(id: id) else {
                    notice("中国大陆 App Store 暂未提供可下载的版本。")
                    return
                }
                guard SnowPolicy.newer(latest, than: current) else {
                    notice("当前版本为 " + current + "，暂时没有更新。")
                    return
                }
                guard presentedViewController == nil else { return }
                let alert = UIAlertController(title: "小吉终端 " + latest, message: notes, preferredStyle: .alert)
                alert.addAction(UIAlertAction(title: "稍后更新", style: .cancel))
                alert.addAction(UIAlertAction(title: "前往 App Store", style: .default) { _ in
                    if let url = URL(string: "https://apps.apple.com/cn/app/id" + id) {
                        UIApplication.shared.open(url)
                    }
                })
                present(alert, animated: true)
            } catch { notice("暂时无法检查更新，请稍后再试。") }
        }
    }
}
