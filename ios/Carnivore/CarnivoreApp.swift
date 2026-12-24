import SwiftUI

@main
struct CarnivoreApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var computerStore = ComputerStore()
    @StateObject private var sessionStore = AppSessionStore()
    @StateObject private var lockManager = AppLockManager.shared
    @StateObject private var theme = ThemeStore.shared

    var body: some Scene {
        WindowGroup {
            RootShellView(
                computerStore: computerStore,
                sessionStore: sessionStore,
                lockManager: lockManager
            )
            .environmentObject(theme)
            .preferredColorScheme(theme.palette.isDark ? .dark : .light)
            .onOpenURL { url in
                TapRouter.shared.handleURL(url)
            }
        }
    }
}
