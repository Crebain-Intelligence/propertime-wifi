import AppKit
import Foundation
import UserNotifications

func postNotification(title: String, message: String, completion: @escaping () -> Void = {}) {
    let center = UNUserNotificationCenter.current()
    center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
        guard granted else { return completion() }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = message
        content.sound = .default
        let request = UNNotificationRequest(
            identifier: UUID().uuidString,
            content: content,
            trigger: nil
        )
        center.add(request) { _ in completion() }
    }
}

if CommandLine.arguments.count >= 4 && CommandLine.arguments[1] == "--notify" {
    let semaphore = DispatchSemaphore(value: 0)
    postNotification(title: CommandLine.arguments[2], message: CommandLine.arguments[3]) {
        semaphore.signal()
    }
    _ = semaphore.wait(timeout: .now() + 10)
} else {
    ProperTimeWiFiApp.main()
}

