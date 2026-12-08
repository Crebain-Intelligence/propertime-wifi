import AppKit
import Foundation
import UserNotifications

if CommandLine.arguments.count >= 4 && CommandLine.arguments[1] == "--notify" {
    let title = CommandLine.arguments[2]
    let message = CommandLine.arguments[3]
    let center = UNUserNotificationCenter.current()
    let semaphore = DispatchSemaphore(value: 0)

    center.requestAuthorization(options: [.alert, .sound]) { _, _ in
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = message
        content.sound = .default
        let request = UNNotificationRequest(
            identifier: UUID().uuidString,
            content: content,
            trigger: nil
        )
        center.add(request) { _ in semaphore.signal() }
    }
    _ = semaphore.wait(timeout: .now() + 10)
} else {
    ProperTimeWiFiApp.main()
}

