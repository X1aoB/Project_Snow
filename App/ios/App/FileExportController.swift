import UIKit

/// A single native approval is valid for one file in the current document and
/// session. Bridge.bind and navigation both invalidate the entire operation.
@MainActor
final class FileExportController: NSObject, UIDocumentPickerDelegate, UIAdaptivePresentationControllerDelegate {
    private var ticket: String?
    private var file: ExportFile?
    private var busy = false
    private var sharing = false
    private var sheet: UIViewController?
    private var waiting: CheckedContinuation<String, Never>?
    private var timeout: Task<Void, Never>?

    private func integer(_ value: Any?) -> Int? {
        guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return n as? Int
    }

    private func expire(after seconds: UInt64) {
        timeout?.cancel()
        let issued = ticket
        timeout = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: seconds * 1_000_000_000) }
            catch { return }
            guard let self, !Task.isCancelled, self.ticket == issued else { return }
            self.cancel()
        }
    }

    private func respond(_ value: String) {
        let continuation = waiting
        waiting = nil
        sheet = nil
        continuation?.resume(returning: value)
    }

    func cancel() {
        ticket = nil
        busy = false
        sharing = false
        timeout?.cancel()
        timeout = nil
        file = nil
        sheet?.dismiss(animated: false)
        respond("failed")
    }

    private func show(_ dialog: UIViewController, on host: TerminalController) async -> String {
        guard host.view.window != nil, host.presentedViewController == nil,
              UIApplication.shared.applicationState == .active else { return "failed" }
        return await withCheckedContinuation { reply in
            waiting = reply
            sheet = dialog
            host.present(dialog, animated: true)
            dialog.presentationController?.delegate = self
        }
    }

    private func begin(_ request: ExportRequest, on host: TerminalController) async -> String {
        guard ticket == nil else { return "failed" }
        let id = UUID().uuidString.lowercased()
        ticket = id
        expire(after: 120)
        let size = ByteCountFormatter.string(fromByteCount: Int64(request.size), countStyle: .file)
        let note = request.canShare
            ? "图片可能包含聊天内容，请确认可以分享给所选对象。"
            : "文件可能含聊天记录或恢复码。请只存到你信任的位置。"
        let prompt = UIAlertController(title: request.canShare ? "保存或分享图片？" : "保存文件？",
            message: "\(request.name)（\(size)）\n\(note)", preferredStyle: .alert)
        func add(_ title: String, _ result: String, _ style: UIAlertAction.Style = .default) {
            prompt.addAction(UIAlertAction(title: title, style: style) { [weak self, weak prompt] _ in
                guard let self, let prompt, self.sheet === prompt else { return }
                self.respond(result)
            })
        }
        add("取消", "cancelled", .cancel)
        add("选择位置", "approved")
        if request.canShare { add("分享图片", "share") }
        let answer = await show(prompt, on: host)
        guard ticket == id else { return "failed" }
        guard answer == "approved" || (answer == "share" && request.canShare) else { cancel(); return answer }
        sharing = answer == "share"
        // A small text file may finish in the same frame as UIAlert dismissal.
        for _ in 0..<40 {
            guard host.presentedViewController === prompt, ticket == id else { break }
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        guard ticket == id else { return "failed" }
        guard SnowPolicy.document(host.web.url), host.presentedViewController == nil,
              UIApplication.shared.applicationState == .active else { cancel(); return "failed" }
        do { file = try ExportFile(request) }
        catch { cancel(); return "failed" }
        expire(after: 300)
        return id
    }

    func handle(_ args: [String: Any], on host: TerminalController) async -> Any {
        guard let op = args["op"] as? String else { return "failed" }
        if op == "begin" {
            guard args.count == 4, let name = args["name"] as? String, let mime = args["mime"] as? String,
                  let size = integer(args["size"]), let request = ExportRequest(name: name, mime: mime, size: size)
            else { return "failed" }
            return await begin(request, on: host)
        }
        guard let id = args["id"] as? String, ticket == id, let file else { return "failed" }
        if op == "abort", args.count == 2 { cancel(); return true }
        // The JavaScript sender awaits each acknowledgement. Enforce that
        // again here so callers cannot enqueue unbounded work on the actor.
        guard !busy, sheet == nil else { return "failed" }
        busy = true
        defer { if ticket == id { busy = false } }
        do {
            if op == "write", args.count == 4, let offset = integer(args["offset"]),
               let encoded = args["encoded"] as? String {
                try await file.append(offset: offset, encoded: encoded)
                return ticket == id
            }
            guard op == "finish", args.count == 2 else { throw ExportFile.Failure.invalid }
            let source = try await file.seal()
            guard ticket == id else { return "failed" }
            guard SnowPolicy.document(host.web.url) else { cancel(); return "failed" }
            expire(after: 300)
            let result: String
            if sharing && source.pathExtension == "png" {
                let panel = UIActivityViewController(activityItems: [source], applicationActivities: nil)
                if let popover = panel.popoverPresentationController {
                    popover.sourceView = host.view
                    popover.sourceRect = CGRect(x: host.view.bounds.midX, y: host.view.bounds.midY, width: 1, height: 1)
                    popover.permittedArrowDirections = []
                }
                panel.completionWithItemsHandler = { [weak self, weak panel] _, done, _, error in
                    Task { @MainActor in
                        guard let self, let panel, self.ticket == id, self.sheet === panel else { return }
                        self.respond(error != nil ? "failed" : done ? "shared" : "cancelled")
                    }
                }
                result = await show(panel, on: host)
            } else {
                let picker = UIDocumentPickerViewController(forExporting: [source], asCopy: true)
                picker.delegate = self
                result = await show(picker, on: host)
            }
            guard ticket == id else { return "failed" }
            cancel()
            return result
        } catch {
            if ticket == id { cancel() }
            return "failed"
        }
    }

    func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
        guard sheet === controller else { return }
        respond(urls.count == 1 && urls[0].isFileURL ? "saved" : "failed")
    }

    func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        if sheet === controller { respond("cancelled") }
    }

    func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
        if sheet === presentationController.presentedViewController { respond("cancelled") }
    }
}
