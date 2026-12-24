import SwiftUI
import XCTest
@testable import Carnivore

@MainActor
final class AppLockTests: XCTestCase {
    private var asked = 0
    private var answer = OwnerCheck.confirmed
    private var clock = ContinuousClock.now
    private var suite = UserDefaults()
    private var covers: [LockCover] = []

    private func makeLock(_ name: String = UUID().uuidString) -> AppLockManager {
        suite = UserDefaults(suiteName: "applock-test-\(name)")!
        return AppLockManager(defaults: suite, now: { self.clock }) { _ in
            self.asked += 1
            return self.answer
        }
    }

    private func makeCover(_ lock: AppLockManager) throws -> (LockCover, UIWindowScene) {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let cover = LockCover(lock: lock)
        cover.attach(to: scene)
        covers.append(cover)
        return (cover, scene)
    }

    private func appRoot(_ scene: UIWindowScene) throws -> UIViewController {
        try XCTUnwrap(scene.windows.first { $0.windowLevel == .normal }?.rootViewController)
    }

    private func present(_ shown: UIViewController, on presenter: UIViewController) async {
        await withCheckedContinuation { done in presenter.present(shown, animated: false) { done.resume() } }
    }

    private func touched(_ scene: UIWindowScene, _ point: CGPoint) -> UIWindow? {
        scene.windows.filter { !$0.isHidden }.sorted { $0.windowLevel > $1.windowLevel }.first { $0.hitTest(point, with: nil) != nil }
    }

    override func tearDown() async throws {
        covers.forEach { $0.window?.isHidden = true; $0.window?.windowScene = nil }
        covers = []
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            for window in scene.windows where window.windowLevel == .normal {
                window.accessibilityElementsHidden = false
                window.rootViewController?.dismiss(animated: false)
            }
        }
    }


    func testTheLockCoversAnOpenSheetAnAlertAndAFullScreenCover() async throws {
        let lock = makeLock()
        let (cover, scene) = try makeCover(lock)
        let sheet = UIViewController(), full = UIViewController()
        full.modalPresentationStyle = .fullScreen
        await present(full, on: try appRoot(scene))
        await present(sheet, on: full)
        await present(UIAlertController(title: "rename", message: nil, preferredStyle: .alert), on: sheet)
        let window = try XCTUnwrap(cover.window)
        let middle = CGPoint(x: window.bounds.midX, y: window.bounds.midY), low = CGPoint(x: 40, y: window.bounds.maxY - 60)
        XCTAssertTrue(window.isHidden)
        XCTAssertFalse(touched(scene, middle) === window, "the open app must be reachable, or the check below proves nothing")

        lock.lockNow()

        XCTAssertFalse(window.isHidden)
        XCTAssertTrue(window.isKeyWindow, "a hardware keyboard would still type into the app")
        XCTAssertTrue(touched(scene, middle) === window)
        XCTAssertTrue(touched(scene, low) === window)
        for other in scene.windows where !(other.rootViewController is UIHostingController<PrivacyShieldView>) {
            XCTAssertLessThan(other.windowLevel, window.windowLevel)
            XCTAssertTrue(other.accessibilityElementsHidden)
        }
        XCTAssertTrue(try XCTUnwrap(NotifyActions.topViewController()).view.window !== window)
    }

    func testAnOpenSheetKeepsItsTextAcrossALockAndLosesTheKeyboard() async throws {
        let lock = makeLock()
        let (cover, scene) = try makeCover(lock)
        let sheet = UIViewController(), field = UITextField(frame: CGRect(x: 20, y: 80, width: 200, height: 40))
        sheet.view.addSubview(field)
        await present(sheet, on: try appRoot(scene))
        XCTAssertTrue(field.becomeFirstResponder())
        field.insertText("half a sen")

        lock.lockNow()
        XCTAssertFalse(field.isFirstResponder)
        await lock.unlock()

        XCTAssertFalse(lock.isLocked)
        XCTAssertEqual(cover.window?.isHidden, true)
        XCTAssertTrue(field.window?.isKeyWindow ?? false)
        XCTAssertFalse(field.window?.accessibilityElementsHidden ?? true)
        XCTAssertEqual(field.text, "half a sen")
        XCTAssertNotNil(sheet.presentingViewController)
    }

    func testTheVeilIsUpWhenTheAppLeavesTheFrontEvenWithTheLockOff() async throws {
        let lock = makeLock()
        await lock.setEnabled(false)
        let (cover, scene) = try makeCover(lock)
        XCTAssertEqual(cover.window?.isHidden, true)
        NotificationCenter.default.post(name: UIScene.willDeactivateNotification, object: scene)
        XCTAssertEqual(cover.window?.isHidden, false)
        NotificationCenter.default.post(name: UIScene.didEnterBackgroundNotification, object: scene)
        NotificationCenter.default.post(name: UIScene.didActivateNotification, object: scene)
        XCTAssertEqual(cover.window?.isHidden, true)
        XCTAssertFalse(lock.isLocked)
    }

    func testDictationStopsWhenTheAppLocksAndThePageCannotRestartIt() {
        let lock = makeLock()
        var awake: [Bool] = [], said: [String?] = []
        let dictation = SpeechDictation(taskStarter: { _, _ in nil }, lock: lock, keepAwake: { awake.append($0) },
                                        report: { said.append($0["kind"]) })
        dictation.beginTask()
        XCTAssertEqual(awake.last, true)
        lock.lockNow()
        XCTAssertEqual(awake.last, false)
        XCTAssertEqual(said, ["end"])

        dictation.start()
        XCTAssertEqual(said, ["end", "error"], "a `ready` here means the microphone comes back on under the lock")
        XCTAssertFalse(dictation.isListening)
    }


    func testSwitchingTheLockOffNeedsTheOwner() async {
        let lock = makeLock("off")
        defer { suite.removePersistentDomain(forName: "applock-test-off") }
        answer = .refused("no")
        await lock.setEnabled(false)
        XCTAssertTrue(lock.isEnabled)
        XCTAssertEqual(lock.lastError, "no")
        XCTAssertTrue(makeLock("off").isEnabled)

        answer = .confirmed
        await lock.setEnabled(false)
        XCTAssertFalse(lock.isEnabled)
        XCTAssertFalse(makeLock("off").isEnabled)
        XCTAssertEqual(asked, 2)

        answer = .refused("no")
        await lock.setEnabled(true)
        XCTAssertTrue(lock.isEnabled, "switching the lock on asks nobody")
        XCTAssertEqual(asked, 2)
    }

    func testALongerDelayNeedsTheOwnerAndAShorterOneDoesNot() async {
        let lock = makeLock()
        answer = .refused("no")
        await lock.setTimeout(.fiveMinutes)
        XCTAssertEqual(lock.timeout, .immediate)
        answer = .confirmed
        await lock.setTimeout(.fiveMinutes)
        XCTAssertEqual(lock.timeout, .fiveMinutes)
        answer = .refused("no")
        await lock.setTimeout(.oneMinute)
        XCTAssertEqual(lock.timeout, .oneMinute)
        XCTAssertEqual(asked, 2)
    }

    func testTheSwitchNeverOpensALockedApp() async {
        let lock = makeLock()
        lock.lockNow()
        await lock.setEnabled(false)
        await lock.setTimeout(.fiveMinutes)
        XCTAssertTrue(lock.isLocked && lock.isEnabled)
        XCTAssertEqual(lock.timeout, .immediate)
        XCTAssertEqual(asked, 0)

        var late: AppLockManager!
        late = AppLockManager(defaults: suite, askOwner: { _ in
            late.lockNow()
            return .confirmed
        })
        await late.setEnabled(false)
        XCTAssertTrue(late.isLocked && late.isEnabled)
    }


    func testARefusedPromptKeepsTheLockAndASecondTryOpensIt() async {
        let lock = makeLock()
        lock.lockNow()
        answer = .refused("no")
        await lock.unlock()
        XCTAssertTrue(lock.isLocked)
        XCTAssertEqual(lock.lastError, "no")
        answer = .confirmed
        await lock.unlock()
        XCTAssertFalse(lock.isLocked)
        XCTAssertNil(lock.lastError)
    }

    func testAPhoneWithoutAPasscodeOpensAndSaysSo() async {
        let lock = makeLock()
        lock.lockNow()
        answer = .noPasscode
        await lock.unlock()
        XCTAssertFalse(lock.isLocked)
        XCTAssertEqual(lock.lastError, Strings.appLockNoPasscode)
    }

    func testTheDelayLocksOnTimeAndACancelledPromptDoesNotComeBackByItself() async throws {
        let lock = makeLock()
        await lock.setTimeout(.oneMinute)
        lock.didEnterBackground()
        clock = clock.advanced(by: .seconds(59))
        lock.didBecomeActive()
        XCTAssertFalse(lock.isLocked)

        lock.didEnterBackground()
        clock = clock.advanced(by: .seconds(60))
        answer = .refused("no")
        lock.didBecomeActive()
        XCTAssertTrue(lock.isLocked)
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(asked, 2)
        lock.didBecomeActive()
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(asked, 2)
    }

    func testOpeningTheAppHalfwayDoesNotRestartTheDelay() async {
        let lock = makeLock()
        await lock.setTimeout(.fiveMinutes)
        lock.didEnterBackground()
        clock = clock.advanced(by: .seconds(3600))
        lock.didEnterBackground()
        clock = clock.advanced(by: .seconds(1))
        answer = .refused("no")
        lock.didBecomeActive()
        XCTAssertTrue(lock.isLocked)
    }

    func testATappedNotificationWaitsUnderTheLockAndOpensAfterIt() async {
        let lock = makeLock()
        lock.lockNow()
        TapRouter.shared.tapped(userInfo: ["origin": "https://a.link.carnivore.ai", "path": "/session/ses_1"])
        await lock.unlock()
        XCTAssertFalse(lock.isLocked)
        XCTAssertEqual(TapRouter.shared.take(forOrigin: "https://a.link.carnivore.ai"), "/session/ses_1")
    }
}
