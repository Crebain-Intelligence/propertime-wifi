import AppKit
import Darwin
import Sparkle

final class AppUpdates: NSObject, SPUUpdaterDelegate {
    private weak var model: AppModel?
    private var controller: SPUStandardUpdaterController?
    private var observation: NSKeyValueObservation?
    private var updatePending = false
    private var browserLock: Int32 = -1

    init(model: AppModel) { self.model = model }

    func start() {
        let controller = SPUStandardUpdaterController(startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
        self.controller = controller
        observation = controller.updater.observe(\.canCheckForUpdates, options: [.initial, .new]) { [weak self] updater, _ in
            self?.model?.canCheckForUpdates = updater.canCheckForUpdates
        }
    }

    func check() {
        NSApp.activate(ignoringOtherApps: true)
        controller?.checkForUpdates(nil)
    }

    func updater(_ updater: SPUUpdater, willInstallUpdate item: SUAppcastItem) {
        updatePending = true
    }

    func updater(_ updater: SPUUpdater, willInstallUpdateOnQuit item: SUAppcastItem,
                 immediateInstallationBlock: @escaping () -> Void) -> Bool {
        updatePending = true
        return false
    }

    func updater(_ updater: SPUUpdater, didAbortWithError error: Error) {
        updatePending = false
        if browserLock >= 0 { close(browserLock); browserLock = -1 }
        model?.installingUpdate = false
        model?.resumeServiceAfterUpdate()
    }

    func prepareForTermination() -> NSApplication.TerminateReply {
        guard updatePending, let model else { return .terminateNow }
        // Keep the lock through process exit so a report cannot start during the handoff.
        let lock = open(model.supportDirectory.appendingPathComponent("browser.lock").path, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        guard lock >= 0, !model.isBusy, flock(lock, LOCK_EX | LOCK_NB) == 0 else {
            if lock >= 0 { close(lock) }
            let alert = NSAlert()
            alert.messageText = "Couldn’t pause attendance for the update"
            alert.informativeText = "Finish any reporting or sign-in in progress, then retry the update."
            alert.runModal()
            return .terminateCancel
        }
        do {
            try model.stopServiceForUpdate()
            browserLock = lock
            model.installingUpdate = true
            return .terminateNow
        } catch {
            close(lock)
            model.resumeServiceAfterUpdate()
            NSAlert(error: error).runModal()
            return .terminateCancel
        }
    }
}
