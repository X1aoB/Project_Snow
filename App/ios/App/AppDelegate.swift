import UIKit
import UserNotifications

@main
final class AppDelegate: UIResponder, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    let vault = DeviceVault()
    lazy var push = PushCoordinator(vault: vault)
    lazy var cloudAlerts = CloudAlerts(vault: vault)
    lazy var letters = DeviceLetters(vault: vault)

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        cloudAlerts.register()
        letters.register()
        // Only our private staging area can survive an interrupted export.
        try? FileManager.default.removeItem(at: ExportFile.workspace)
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) {
        push.registered(token)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        push.failed()
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        accept(response)
        completionHandler()
    }

    func accept(_ response: UNNotificationResponse) {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier else { return }
        let request = response.notification.request
        if request.trigger is UNPushNotificationTrigger {
            if let id = request.content.userInfo["event_id"] as? String { push.open(id) }
            return
        }
        guard let source = LocalNotice.Source(rawValue: request.identifier),
              request.content.userInfo.count == 1,
              let ticket = request.content.userInfo["ticket"] as? String else { return }
        switch source {
        case .records, .letter: guard request.trigger == nil else { return }
        case .reminder: guard request.trigger is UNTimeIntervalNotificationTrigger else { return }
        }
        push.openNotice(source, ticket: ticket)
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private var terminal: TerminalController?
    private let shield = UIView()

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let app = UIApplication.shared.delegate as? AppDelegate,
              let scene = scene as? UIWindowScene else { return }
        let terminal = TerminalController(vault: app.vault, push: app.push, cloudAlerts: app.cloudAlerts,
                                          letters: app.letters)
        self.terminal = terminal
        let window = UIWindow(windowScene: scene)
        window.rootViewController = UINavigationController(rootViewController: terminal)
        window.makeKeyAndVisible()
        self.window = window
        shield.frame = window.bounds
        shield.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        shield.backgroundColor = .systemBackground
        if let response = options.notificationResponse { app.accept(response) }
    }

    func sceneWillResignActive(_ scene: UIScene) {
        terminal?.foreground(false)
        window?.addSubview(shield)
    }

    func sceneWillEnterForeground(_ scene: UIScene) {
        terminal?.cloudAlerts.foreground()
        terminal?.letters.foreground()
    }

    func sceneDidBecomeActive(_ scene: UIScene) {
        shield.removeFromSuperview()
        terminal?.letters.activated()
        terminal?.foreground(true)
    }

    func sceneDidEnterBackground(_ scene: UIScene) {
        terminal?.exports.cancel()
        terminal?.cloudAlerts.background()
        terminal?.letters.background()
    }
}
