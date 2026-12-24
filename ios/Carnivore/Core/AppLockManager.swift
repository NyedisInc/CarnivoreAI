import LocalAuthentication
import SwiftUI

enum AppLockTimeout: Int, CaseIterable, Identifiable, Sendable {
    case immediate = 0
    case oneMinute = 60
    case fiveMinutes = 300

    var id: Int { rawValue }

    var label: String {
        switch self {
        case .immediate: return "Immediately"
        case .oneMinute: return "After 1 min"
        case .fiveMinutes: return "After 5 min"
        }
    }
}

enum OwnerCheck: Equatable, Sendable {
    case confirmed
    case noPasscode
    case refused(String)
}

@MainActor
final class AppLockManager: ObservableObject {
    static let shared = AppLockManager()

    private static let enabledKey = "security.applock.enabled.v1"
    private static let timeoutKey = "security.applock.timeout.v1"

    @Published private(set) var isEnabled: Bool
    @Published private(set) var timeout: AppLockTimeout
    @Published private(set) var isLocked: Bool = false
    @Published private(set) var isAuthenticating: Bool = false
    @Published private(set) var lastError: String?

    private let defaults: UserDefaults
    private let askOwner: @MainActor (String) async -> OwnerCheck
    private let now: () -> ContinuousClock.Instant
    private var backgroundedAt: ContinuousClock.Instant?
    private var askWhenActive = true

    init(defaults: UserDefaults = .standard,
         now: @escaping () -> ContinuousClock.Instant = { .now },
         askOwner: @escaping @MainActor (String) async -> OwnerCheck = AppLockManager.askPhone) {
        self.defaults = defaults
        self.now = now
        self.askOwner = askOwner
        let runningTests = ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil
        let enabled = defaults.object(forKey: Self.enabledKey) as? Bool ?? true
        let rawTimeout = defaults.object(forKey: Self.timeoutKey) as? Int ?? AppLockTimeout.immediate.rawValue
        self.isEnabled = enabled
        self.timeout = AppLockTimeout(rawValue: rawTimeout) ?? .immediate
        self.isLocked = enabled && !runningTests
    }

    var biometricLabel: String {
        let context = LAContext()
        var err: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &err) else {
            return "Passcode"
        }
        switch context.biometryType {
        case .faceID: return "Face ID"
        case .touchID: return "Touch ID"
        case .opticID: return "Optic ID"
        default: return "Passcode"
        }
    }

    var biometricIcon: String {
        let context = LAContext()
        var err: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &err) else {
            return "lock.fill"
        }
        switch context.biometryType {
        case .faceID: return "faceid"
        case .touchID: return "touchid"
        case .opticID: return "opticid"
        default: return "lock.fill"
        }
    }

    func setEnabled(_ on: Bool) async {
        if isEnabled && !on { guard await mayLoosen() else { return } }
        isEnabled = on
        defaults.set(on, forKey: Self.enabledKey)
    }

    func setTimeout(_ new: AppLockTimeout) async {
        if new.rawValue > timeout.rawValue { guard await mayLoosen() else { return } }
        timeout = new
        defaults.set(new.rawValue, forKey: Self.timeoutKey)
    }

    func didEnterBackground() {
        if backgroundedAt == nil { backgroundedAt = now() }
        askWhenActive = true
        if timeout == .immediate { lockNow() }
    }

    func didBecomeActive() {
        if let left = backgroundedAt, left.duration(to: now()) >= .seconds(timeout.rawValue) { lockNow() }
        backgroundedAt = nil
        guard isLocked, askWhenActive else { return }
        askWhenActive = false
        Task { await unlock() }
    }

    func lockNow() {
        guard isEnabled, !isLocked else { return }
        lastError = nil
        isLocked = true
    }

    func unlock() async {
        guard isLocked, await confirmOwner(reason: Strings.appLockReasonOpen) else { return }
        isLocked = false
    }

    private func mayLoosen() async -> Bool {
        guard !isLocked else { return false }
        return await confirmOwner(reason: Strings.appLockReasonChange) && !isLocked
    }

    private func confirmOwner(reason: String) async -> Bool {
        guard !isAuthenticating else { return false }
        isAuthenticating = true
        lastError = nil
        defer { isAuthenticating = false }
        switch await askOwner(reason) {
        case .confirmed:
            Haptics.success()
            return true
        case .noPasscode:
            lastError = Strings.appLockNoPasscode
            return true
        case .refused(let message):
            Haptics.error()
            lastError = message
            return false
        }
    }

    static func askPhone(reason: String) async -> OwnerCheck {
        let context = LAContext()
        context.localizedCancelTitle = Strings.appCancel
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            if let error, error.domain == LAError.errorDomain, error.code == LAError.passcodeNotSet.rawValue { return .noPasscode }
            return .refused(error?.localizedDescription ?? Strings.appLockNotConfirmed)
        }
        do {
            let ok = try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)
            return ok ? .confirmed : .refused(Strings.appLockNotConfirmed)
        } catch {
            return .refused(Strings.appLockNotConfirmed)
        }
    }
}

struct PrivacyShieldView: View {
    @ObservedObject var lock: AppLockManager
    @ObservedObject private var theme = ThemeStore.shared

    var body: some View {
        let p = theme.palette
        let locked = lock.isLocked
        ZStack {
            p.page.ignoresSafeArea()
            VStack(spacing: 0) {
                HStack {
                    Image("CarnivoreWordmark")
                        .resizable()
                        .interpolation(.high)
                        .scaledToFit()
                        .frame(height: 20)
                    Spacer()
                    Text(locked ? "LOCKED" : "PROTECTED")
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .tracking(1.4)
                        .foregroundStyle(p.accent)
                }
                .padding(.horizontal, 14)
                .frame(height: 40)
                .background(p.ground)

                Rectangle().fill(p.line).frame(height: 1)

                VStack(spacing: 18) {
                    Image("CarnivoreMark")
                        .resizable()
                        .interpolation(.high)
                        .scaledToFit()
                        .frame(width: 44, height: 44)
                        .padding(.top, 8)

                    Text(locked ? "Session locked on this device." : "Session hidden while inactive.")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(p.textMuted)
                        .multilineTextAlignment(.center)

                    if locked {
                        Button { Task { await lock.unlock() } } label: {
                            HStack(spacing: 8) {
                                Image(systemName: lock.biometricIcon)
                                    .font(.system(size: 14, weight: .medium))
                                Text(Strings.fill(Strings.appUnlockWith, ["label": lock.biometricLabel]))
                                    .font(.system(size: 13, weight: .semibold, design: .monospaced))
                            }
                            .foregroundStyle(p.success)
                            .frame(maxWidth: .infinity)
                            .frame(minHeight: 44)
                            .background(p.success.opacity(0.12))
                            .overlay(RoundedRectangle(cornerRadius: 2).stroke(p.success, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                    }

                    if locked, let error = lock.lastError {
                        Text(error)
                            .font(.system(size: 12, design: .monospaced))
                            .foregroundStyle(p.danger)
                            .multilineTextAlignment(.center)
                            .padding(8)
                            .frame(maxWidth: .infinity)
                            .overlay(RoundedRectangle(cornerRadius: 2).stroke(p.danger, lineWidth: 1))
                    }
                }
                .padding(16)
            }
            .frame(maxWidth: 360)
            .background(p.card)
            .overlay(RoundedRectangle(cornerRadius: 2).stroke(p.line, lineWidth: 1))
            .padding(.horizontal, 20)
        }
        .preferredColorScheme(p.isDark ? .dark : .light)
    }
}
