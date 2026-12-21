import AppKit

final class StatusClock: NSObject, NSMenuDelegate {
    private unowned let model: AppModel
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private var lastMinute: Int?
    private var lastStatus: String?

    init(model: AppModel) {
        self.model = model
        super.init()
        item.autosaveName = "ProperTimeClock"
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.delegate = self
        item.menu = menu
        item.button?.setAccessibilityLabel("ProperTime Wi-Fi clock")
        show()
    }

    func show() {
        item.isVisible = true
        refresh()
    }

    func refresh() {
        let now = Date()
        let minute = Int(now.timeIntervalSince1970 / 60)
        let status = model.automationStatus
        guard minute != lastMinute || status != lastStatus else { return }
        lastMinute = minute
        lastStatus = status
        item.button?.toolTip = "ProperTime Wi-Fi · \(status)"
        item.button?.image = Self.clockImage(at: now, running: model.serviceRunning && !model.pausedToday)
    }

    private static func clockImage(at date: Date, running: Bool) -> NSImage {
        let parts = Calendar.current.dateComponents([.hour, .minute], from: date)
        let minutes = CGFloat(parts.minute ?? 0)
        let hours = CGFloat((parts.hour ?? 0) % 12) + minutes / 60
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
            NSColor.black.set()
            let face = NSBezierPath(ovalIn: NSRect(x: 1.5, y: 1.5, width: 15, height: 15))
            face.lineWidth = 1.6
            face.stroke()
            func hand(_ turns: CGFloat, _ length: CGFloat) {
                let angle = turns * 2 * .pi
                let path = NSBezierPath()
                path.lineWidth = 1.6
                path.lineCapStyle = .round
                path.move(to: NSPoint(x: 9, y: 9))
                path.line(to: NSPoint(x: 9 + length * sin(angle), y: 9 + length * cos(angle)))
                path.stroke()
            }
            hand(hours / 12, 3.7)
            hand(minutes / 60, 5.6)
            if running {
                NSBezierPath(ovalIn: NSRect(x: 13, y: 1, width: 4, height: 4)).fill()
            }
            return true
        }
        image.isTemplate = true
        return image
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        model.refreshToday()
        menu.removeAllItems()
        func add(_ title: String, _ action: Selector?) -> NSMenuItem {
            let row = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
            row.target = self
            return row
        }
        _ = add("Open ProperTime Wi-Fi", #selector(openWindow))
        let today = model.attendance
        if today.unavailable {
            add("Attendance unavailable", nil).isEnabled = false
        } else if let entry = today.entry {
            add("Latest entry  ·  \(entry)", nil).isEnabled = false
            if let exit = today.exit {
                add("Latest exit  ·  \(exit)", nil).isEnabled = false
            }
        }
        if !today.unavailable {
            let action: ManualAction = today.entry == nil ? .entry : .exit
            let row = add("Mark \(action.title) Now", #selector(markNow(_:)))
            row.representedObject = action
            row.isEnabled = model.loggedIn && !model.isBusy && model.canSaveAssignment
        }
        menu.addItem(.separator())
        add(model.automationStatus, nil).isEnabled = false
        add(model.serviceRunning ? "Stop Automation" : "Start Automation", #selector(toggleService))
            .isEnabled = model.serviceRunning || (model.networkConfigured && model.loggedIn &&
                !model.isBusy && !model.showingSetup && model.canSaveAssignment)
        _ = add(model.pauseButtonTitle, #selector(togglePause))
        add("Start at Login", #selector(toggleLogin)).state = model.startAtLogin ? .on : .off
        menu.addItem(.separator())
        add(ReleaseNotes.versionLabel, nil).isEnabled = false
        _ = add("What’s New…", #selector(showReleaseNotes))
        add("Check for Updates…", #selector(checkForUpdates))
            .isEnabled = !model.isBusy && model.canCheckForUpdates && !model.installingUpdate
        _ = add("Quit", #selector(quit))
        if model.installingUpdate {
            for item in menu.items { item.isEnabled = false }
        }
    }

    @objc private func showReleaseNotes() { model.showReleaseNotes() }
    @objc private func checkForUpdates() { model.updates.check() }
    @objc private func markNow(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? ManualAction else { return }
        model.performManualUpdate(action, fromMenu: true)
    }
    @objc private func openWindow() { model.showMainWindow() }
    @objc private func toggleService() {
        if model.serviceRunning { model.stopAutomation() }
        else { model.startAutomation() }
    }
    @objc private func togglePause() { model.toggleDailyPause() }
    @objc private func toggleLogin() { model.setStartAtLogin(!model.startAtLogin) }
    @objc private func quit() { NSApp.terminate(nil) }
}
