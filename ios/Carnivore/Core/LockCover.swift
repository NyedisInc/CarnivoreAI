import Combine
import SwiftUI
import UIKit

@MainActor
final class LockCover {
    private(set) var window: UIWindow?
    private let lock: AppLockManager
    private var inFront = false
    private var locked = false
    private var watches: Set<AnyCancellable> = []

    init(lock: AppLockManager) {
        self.lock = lock
        NotificationCenter.default.publisher(for: UIScene.willConnectNotification).sink { [weak self] note in
            if let scene = note.object as? UIWindowScene, scene.session.role == .windowApplication { self?.attach(to: scene) }
        }.store(in: &watches)
        on(UIScene.willDeactivateNotification) { $0.setInFront(false) }
        on(UIScene.didEnterBackgroundNotification) { $0.lock.didEnterBackground() }
        on(UIScene.didActivateNotification) {
            $0.lock.didBecomeActive()
            $0.setInFront(true)
        }
        lock.$isLocked.sink { [weak self] in
            self?.locked = $0
            self?.refresh()
        }.store(in: &watches)
    }

    private func on(_ name: Notification.Name, _ act: @escaping (LockCover) -> Void) {
        NotificationCenter.default.publisher(for: name).sink { [weak self] note in
            guard let self, let scene = self.window?.windowScene, note.object as? UIWindowScene === scene else { return }
            act(self)
        }.store(in: &watches)
    }

    func attach(to scene: UIWindowScene) {
        let cover = UIWindow(windowScene: scene)
        cover.windowLevel = UIWindow.Level(rawValue: UIWindow.Level.alert.rawValue + 1)
        cover.backgroundColor = .black
        cover.accessibilityViewIsModal = true
        cover.rootViewController = UIHostingController(rootView: PrivacyShieldView(lock: lock))
        window = cover
        setInFront(scene.activationState == .foregroundActive)
    }

    private func setInFront(_ value: Bool) {
        inFront = value
        refresh()
    }

    private func refresh() {
        guard let window, let scene = window.windowScene else { return }
        let others = scene.windows.filter { $0 !== window }
        others.forEach { $0.accessibilityElementsHidden = locked }
        if locked {
            others.forEach { $0.endEditing(true) }
            window.makeKeyAndVisible()
            return
        }
        if window.isKeyWindow { others.first { $0.windowLevel == .normal }?.makeKey() }
        window.isHidden = inFront
    }
}
