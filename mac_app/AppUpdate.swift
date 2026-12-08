import AppKit
import Foundation

extension AppModel {
    var updateMenuTitle: String {
        if installingUpdate { return "Installing Update…" }
        if checkingForUpdate { return "Checking for Updates…" }
        if let availableVersion { return "Update to \(availableVersion)…" }
        return "Check for Updates…"
    }

    func checkForUpdate(automatic: Bool = false) {
        guard !checkingForUpdate, !installingUpdate else { return }
        checkingForUpdate = true
        runUpdater("check") { success, output in
            self.checkingForUpdate = false
            guard success else {
                if !automatic { self.updateAlert("Couldn’t check for updates", output) }
                return
            }
            self.availableVersion = output.isEmpty ? nil : output
            guard !automatic else { return }
            guard !output.isEmpty else {
                self.updateAlert("You’re up to date", "ProperTime Wi-Fi \(self.installedVersion) is installed.")
                return
            }
            let alert = NSAlert()
            alert.messageText = "Install ProperTime Wi-Fi \(output)?"
            alert.informativeText = "The app will download the update and reopen. Your settings and attendance history will be kept."
            alert.addButton(withTitle: "Install and Relaunch")
            alert.addButton(withTitle: "Later")
            NSApp.activate(ignoringOtherApps: true)
            if alert.runModal() == .alertFirstButtonReturn {
                self.installUpdate(output)
            }
        }
    }

    private var installedVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
    }

    private func installUpdate(_ version: String) {
        guard !isBusy else {
            updateAlert("An action is in progress", "Finish the current action, then check for updates again.")
            return
        }
        installingUpdate = true
        message = "Installing ProperTime Wi-Fi \(version)…"
        runUpdater("install", arguments: [version]) { success, output in
            self.installingUpdate = false
            if success {
                NSApp.terminate(nil)
            } else {
                self.message = "Update could not be installed."
                self.updateAlert(self.message, output)
            }
        }
    }

    private func updateAlert(_ title: String, _ detail: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    private func runUpdater(_ command: String, arguments: [String] = [],
                            completion: @escaping (Bool, String) -> Void) {
        guard let script = Bundle.main.url(forResource: "updater", withExtension: "py") else {
            completion(false, "The update helper is missing. Reinstall the app from GitHub Releases.")
            return
        }
        let args = ["-I", script.path, command, Bundle.main.bundlePath, installedVersion] + arguments
        DispatchQueue.global(qos: .utility).async {
            let process = Process()
            let output = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = args
            process.standardOutput = output
            process.standardError = output
            do {
                try process.run()
                let data = output.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                let result = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                DispatchQueue.main.async { completion(process.terminationStatus == 0, result) }
            } catch {
                DispatchQueue.main.async { completion(false, error.localizedDescription) }
            }
        }
    }
}
