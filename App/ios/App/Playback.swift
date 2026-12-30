import AVFAudio
import Foundation

/// Audio remains in the web player. Native only owns the iOS audio session and
/// tells the player when its route was lost. Never repeat a synthesis request.
final class Playback: NSObject {
    private let session = AVAudioSession.sharedInstance()
    private var active = false
    private var interrupted = false
    var onChange: ((String) -> Void)?

    override init() {
        super.init()
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(interruption(_:)),
                           name: AVAudioSession.interruptionNotification, object: session)
        center.addObserver(self, selector: #selector(route(_:)),
                           name: AVAudioSession.routeChangeNotification, object: session)
    }

    deinit { NotificationCenter.default.removeObserver(self) }

    @discardableResult
    func setActive(_ play: Bool) -> Bool {
        do {
            if play {
                try session.setCategory(.playback, mode: .spokenAudio)
                try session.setActive(true)
                interrupted = false
            } else if active {
                try session.setActive(false, options: .notifyOthersOnDeactivation)
            }
            active = play
            return true
        } catch { return false }
    }

    func suspend() {
        if active { onChange?("interrupted") }
        interrupted = false
        setActive(false)
    }

    @objc private func interruption(_ note: Notification) {
        guard let raw = (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? NSNumber)?.uintValue,
              let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            if type == .began && self.active {
                self.interrupted = true
                self.active = false
                self.onChange?("interrupted")
            } else if type == .ended && self.interrupted {
                self.interrupted = false
                self.onChange?("resumeAvailable")
            }
        }
    }

    @objc private func route(_ note: Notification) {
        guard let raw = (note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? NSNumber)?.uintValue,
              AVAudioSession.RouteChangeReason(rawValue: raw) == .oldDeviceUnavailable else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self, self.active else { return }
            self.onChange?("routeLost")
            self.setActive(false)
        }
    }
}
