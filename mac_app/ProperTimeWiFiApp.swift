import AppKit
import CoreLocation
import CoreWLAN
import SystemConfiguration
import SwiftUI
import SQLite3
import UserNotifications

private let serviceLabel = "com.local.propertime-wifi"
private let appLoginLabel = "com.local.propertime-wifi-ui"

struct ConfigDocument: Codable {
    var enabled: Bool
    var start_request: String?
    var target_ssid: String
    var target_network_id: String
    var timezone: String
    var propertime_url: String
    var project: String
    var task: String
    var client: String
    var first_exit_after_hours: Int
    var exit_refresh_minutes: Int
    var remote_enabled: Bool?
    var remote_hours: Int?
    var remote_activity_minutes: Int?
    var office_delay_minutes: Int?
    var return_idle_minutes: Int?
    var wifi_poll_seconds: Int
    var headless: Bool?
    var notify_on_success: Bool
    var ui: [String: String]
}

enum PageCheck: Equatable {
    case idle, checking, connected, failed(String)
}

private func reportingDate(timezone: String) -> String {
    let format = DateFormatter()
    format.locale = Locale(identifier: "en_US_POSIX")
    // Resolve the same macOS zone file as the reporting engine and browser.
    var identifier = timezone
    if identifier.isEmpty {
        let local = URL(fileURLWithPath: "/etc/localtime").resolvingSymlinksInPath().path
        let root = URL(fileURLWithPath: "/usr/share/zoneinfo").resolvingSymlinksInPath().path + "/"
        if local.hasPrefix(root), FileManager.default.isReadableFile(atPath: local) {
            identifier = String(local.dropFirst(root.count))
        }
    }
    format.timeZone = TimeZone(identifier: identifier) ?? TimeZone(secondsFromGMT: 0)!
    format.dateFormat = "yyyy-MM-dd"
    return format.string(from: Date())
}

struct AttendanceSummary: Equatable {
    var entry: String?
    var exit: String?
    var mode: String?
    var unavailable = false

    static func today(in database: URL, day: String) -> Self {
        guard FileManager.default.fileExists(atPath: database.path) else { return Self() }
        var connection: OpaquePointer?
        defer { sqlite3_close(connection) }
        // SQLite may need to recreate WAL sidecars after the service stops.
        // Open the existing database without CREATE and restrict all SQL to reads.
        guard sqlite3_open_v2(database.path, &connection, SQLITE_OPEN_READWRITE, nil) == SQLITE_OK,
              sqlite3_exec(connection, "PRAGMA query_only = ON", nil, nil, nil) == SQLITE_OK
        else { return Self(unavailable: true) }

        let columns = "PRAGMA table_info(daily_state)"
        var columnStatement: OpaquePointer?
        defer { sqlite3_finalize(columnStatement) }
        var hasActiveEntry = false
        if sqlite3_prepare_v2(connection, columns, -1, &columnStatement, nil) == SQLITE_OK {
            while sqlite3_step(columnStatement) == SQLITE_ROW {
                if let name = sqlite3_column_text(columnStatement, 1),
                   String(cString: name) == "active_entry_time" {
                    hasActiveEntry = true
                    break
                }
            }
        }
        let entryColumn = hasActiveEntry ? "COALESCE(active_entry_time, entry_time)" : "entry_time"
        let hasSessions = sqlite3_table_column_metadata(connection, nil, "work_session", "mode",
                                                         nil, nil, nil, nil, nil) == SQLITE_OK
        let mode = hasSessions
            ? "(SELECT mode FROM work_session WHERE work_date = daily_state.work_date)" : "NULL"
        let query = "SELECT \(entryColumn), latest_exit_time, \(mode) FROM daily_state WHERE work_date = ?"
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(connection, query, -1, &statement, nil) == SQLITE_OK
        else { return Self(unavailable: true) }

        return day.withCString { day in
            guard sqlite3_bind_text(statement, 1, day, -1, nil) == SQLITE_OK
            else { return Self(unavailable: true) }
            defer { sqlite3_clear_bindings(statement) }
            switch sqlite3_step(statement) {
            case SQLITE_ROW:
                let entry = sqlite3_column_text(statement, 0).map { String(cString: $0) }
                let exit = sqlite3_column_text(statement, 1).map { String(cString: $0) }
                let mode = sqlite3_column_text(statement, 2).map { String(cString: $0) }
                // Older caches can retain the previous interval’s exit after a new entry.
                guard let entry, let exit, exit.compare(entry, options: .numeric) == .orderedDescending else {
                    return Self(entry: entry, mode: mode)
                }
                return Self(entry: entry, exit: exit, mode: mode)
            case SQLITE_DONE:
                return Self()
            default:
                return Self(unavailable: true)
            }
        }
    }
}

enum ManualAction: String {
    case entry = "manual-entry"
    case exit = "manual-exit"

    var title: String { self == .entry ? "Entry" : "Exit" }
}

enum ManualFeedback {
    case busy(String)
    case success(String)
    case failure(String)
}

final class AppModel: NSObject, ObservableObject, NSWindowDelegate, CLLocationManagerDelegate {
    @Published var editingAssignment = false
    @Published var assignment = AssignmentSelection()
    @Published private(set) var assignmentError: String?
    var project: String { config?.project ?? "" }
    var task: String { config?.task ?? "" }
    var hasAssignment: Bool {
        !project.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            !task.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    var canSaveAssignment: Bool {
        showingSetup || editingAssignment ? assignment.isValid : hasAssignment
    }
    @Published var firstExitHours = 6
    @Published var refreshMinutes = 15
    @Published var showRemoteSettings = false
    @Published var remoteEnabled = true
    @Published var remoteHours = 9
    @Published var remoteActivityMinutes = 10
    @Published var officeDelayMinutes = 10
    @Published var returnIdleMinutes = 15

    var reportingSummary: String {
        switch attendance.mode {
        case "remote": return "Remote work · One continuous session"
        case "office": return "Office Wi-Fi · Automatic exit updates"
        case "waiting": return "Waiting to start the office interval"
        case "cancelled": return "Office entry cancelled · Wi-Fi disconnected"
        case "away": return "Office interval complete"
        case "return": return "Remote work after the office"
        case "done": return "Reporting complete for today"
        case "opening_remote", "opening_office", "opening_return": return "Confirming entry with ProperTime"
        default: return remoteEnabled ? "Office Wi-Fi and remote activity" : "Office Wi-Fi only"
        }
    }

    @Published var notificationsEnabled = true
    @Published private(set) var manualFeedback: ManualFeedback?
    @Published private(set) var triggerConnected: Bool?
    @Published var networkConfigured = false
    @Published private(set) var selectedNetworkName: String?
    @Published private(set) var networkNameHint = ""
    private var locationManager: CLLocationManager?
    @Published private(set) var attendance = AttendanceSummary()
    @Published var loggedIn = false
    @Published var serviceRunning = false
    @Published private(set) var pausedToday = false

    var automationStatus: String {
        if serviceRunning && !loggedIn { return "Sign-in needed" }
        if pausedToday { return serviceRunning ? "Paused today" : "Stopped · Paused today" }
        return serviceRunning ? "Running" : "Stopped"
    }

    var pauseButtonTitle: String {
        if pausedToday { return serviceRunning ? "Resume Automation" : "Clear Today’s Pause" }
        return "Pause Automation for Today"
    }

    @Published var startAtLogin = true
    @Published var canCheckForUpdates = false
    @Published var installingUpdate = false
    @Published var isBusy = false
    @Published var pageCheck: PageCheck = .idle
    @Published var showingReleaseNotes = false
    @Published var showingSetup = false
    @Published var message = "Finish setup, then start the automation."

    private var config: ConfigDocument?
    private var statusTimer: Timer?
    lazy var updates = AppUpdates(model: self)
    private weak var mainWindow: NSWindow?
    private var clock: StatusClock?

    var supportDirectory: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/ProperTimeWiFi", isDirectory: true)
    }

    private var pauseURL: URL { supportDirectory.appendingPathComponent("paused-date") }
    private var configURL: URL { supportDirectory.appendingPathComponent("config.json") }
    private var loginMarkerURL: URL { supportDirectory.appendingPathComponent("login.ok") }
    private var launchAgentURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(serviceLabel).plist")
    }

    private var appLoginAgentURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(appLoginLabel).plist")
    }

    private var engineURL: URL {
        Bundle.main.resourceURL!.appendingPathComponent("engine", isDirectory: true)
    }

    private var pythonURL: URL {
        URL(fileURLWithPath: "/usr/bin/python3")
    }

    private var appExecutableURL: URL {
        Bundle.main.executableURL!
    }

    override init() {
        super.init()
        startAtLogin = UserDefaults.standard.object(forKey: "startAtLogin") as? Bool ?? true
        prepareConfiguration()
        reloadConfiguration()
        refreshStatus()
        let defaults = UserDefaults.standard
        if defaults.object(forKey: "setupFinished") == nil {
            // Recognize installations configured before the assistant existed.
            defaults.set(networkConfigured && loggedIn, forKey: "setupFinished")
        }
        showingSetup = !defaults.bool(forKey: "setupFinished") && !serviceRunning
        resumeServiceAfterUpdate()
        statusTimer = Timer.scheduledTimer(withTimeInterval: 4, repeats: true) { [weak self] _ in
            self?.refreshStatus()
        }
    }

    func attachMainWindow(_ window: NSWindow) {
        guard mainWindow !== window else { return }
        if clock == nil {
            clock = StatusClock(model: self)
            updates.start()
        }
        mainWindow = window
        window.delegate = self
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        hideToMenuBar()
        return false
    }

    func windowDidMiniaturize(_ notification: Notification) {
        hideToMenuBar()
    }

    func hideToMenuBar() {
        guard let clock, let mainWindow else { return }
        clock.show()
        mainWindow.orderOut(nil)
        NSApp.setActivationPolicy(.accessory)
        message = "Running from the menu bar."
    }

    func showReleaseNotes() {
        showMainWindow()
        showingReleaseNotes = true
    }

    func showMainWindow() {
        guard let mainWindow else { return }
        NSApp.setActivationPolicy(.regular)
        if mainWindow.isMiniaturized { mainWindow.deminiaturize(nil) }
        mainWindow.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    deinit {
        statusTimer?.invalidate()
    }

    func captureCurrentNetwork() {
        pageCheck = .idle
        performEngineCommand("capture-network", busyMessage: "Capturing the current Wi-Fi…") { success, output in
            self.reloadConfiguration()
            self.message = success
                ? "Current Wi-Fi saved as the trigger network."
                : self.clean(output, fallback: "Could not identify the current Wi-Fi.")
        }
    }

    func revealNetworkName() {
        let manager = locationManager ?? CLLocationManager()
        locationManager = manager
        manager.delegate = self
        if manager.authorizationStatus == .notDetermined {
            networkNameHint = "Allow location access when prompted to read the Wi-Fi name."
            manager.requestWhenInUseAuthorization()
        } else {
            refreshNetworkName()
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        if manager.authorizationStatus != .notDetermined { refreshNetworkName() }
    }

    func refreshNetworkName() {
        guard let config else { return }
        let id = config.target_network_id
        let saved = UserDefaults.standard.dictionary(forKey: "selectedNetworkDisplay")
        let cached = !id.isEmpty && saved?["profile"] as? String == id ? saved?["name"] as? String : nil
        selectedNetworkName = usableSSID(config.target_ssid) ?? cached
        guard networkConfigured else { triggerConnected = nil; return }
        guard let interface = CWWiFiClient.shared().interface(), let device = interface.interfaceName,
              let store = SCDynamicStoreCreate(nil, "ProperTime Wi-Fi" as CFString, nil, nil) else {
            triggerConnected = nil
            networkNameHint = "Connect to the selected Wi-Fi to read its name."
            return
        }
        func connectedProfile() -> String? {
            let key = "State:/Network/Interface/\(device)/AirPort" as CFString
            return (SCDynamicStoreCopyValue(store, key) as? [String: Any])?["ProfileID"] as? String
        }
        let profile = connectedProfile()
        let targetName = usableSSID(config.target_ssid)
        let currentName = (selectedNetworkName == nil || targetName != nil) ? usableSSID(interface.ssid()) : nil
        if !interface.powerOn() || interface.wlanChannel() == nil {
            triggerConnected = false
        } else if (!id.isEmpty && profile == id) || (targetName != nil && currentName == targetName) {
            triggerConnected = true
        } else if (!id.isEmpty && profile != nil) || (targetName != nil && currentName != nil) {
            triggerConnected = false
        } else {
            triggerConnected = nil
        }
        guard selectedNetworkName == nil, !id.isEmpty else { return }
        guard profile == id else {
            networkNameHint = "Reconnect to the selected Wi-Fi to read its name."
            return
        }
        if let name = currentName, connectedProfile() == id {
            selectedNetworkName = name
            UserDefaults.standard.set(["profile": id, "name": name], forKey: "selectedNetworkDisplay")
        } else if locationManager?.authorizationStatus == .denied || locationManager?.authorizationStatus == .restricted {
            networkNameHint = "Allow ProperTime Wi-Fi in System Settings → Privacy & Security → Location Services to show its name."
        } else {
            networkNameHint = "macOS may require location access to show the Wi-Fi name."
        }
    }

    private func usableSSID(_ value: String?) -> String? {
        guard let value, !value.isEmpty, value != "<redacted>" else { return nil }
        return value
    }

    func signIn() {
        pageCheck = .idle
        guard networkConfigured else {
            message = "Capture the trigger Wi-Fi before signing in."
            return
        }
        performEngineCommand("login-auto", busyMessage: "Complete sign-in in the browser window…") { success, output in
            self.loggedIn = FileManager.default.fileExists(atPath: self.loginMarkerURL.path)
            self.message = success
                ? "ProperTime sign-in saved."
                : self.clean(output, fallback: "ProperTime sign-in did not complete.")
        }
    }

    func checkProperTimePage() {
        guard !isBusy else { return }
        guard networkConfigured, loggedIn else {
            pageCheck = .failed("Save your Wi-Fi and sign in, then try again.")
            return
        }
        pageCheck = .checking
        performEngineCommand("check-page", busyMessage: "Checking the ProperTime page…") { success, output in
            let reason = self.clean(output, fallback: "Try again or sign in again.")
            self.pageCheck = success ? .connected : .failed(reason)
            self.message = success ? "ProperTime page check passed." : "ProperTime page check failed."
        }
    }

    func loadAssignments(refresh: Bool = false) {
        guard !isBusy else { return }
        let keepDraft = refresh && !assignment.project.isEmpty
        let previousProject = keepDraft ? assignment.project : project
        let previousTask = keepDraft ? assignment.task : task
        assignment = AssignmentSelection()
        assignmentError = nil
        guard networkConfigured, loggedIn else {
            assignmentError = "Open Setup to select Wi-Fi and sign in to ProperTime."
            return
        }
        performEngineCommand("list-assignments", busyMessage: "Loading projects and tasks…") { success, output in
            self.message = ""
            // The shared engine pipe can include a navigation retry warning before the JSON.
            let result = self.clean(output, fallback: "Could not load projects and tasks. Try again.")
            guard success, let projects = try? JSONDecoder().decode(
                [AssignmentSelection.Project].self, from: Data(result.utf8)
            ), !projects.isEmpty else {
                self.assignmentError = success ? "Could not read the project list. Try again." : result
                return
            }
            self.assignment = AssignmentSelection(projects: projects, project: previousProject, task: previousTask)
        }
    }

    func performManualUpdate(_ action: ManualAction, fromMenu: Bool = false) {
        func finish(_ success: Bool, _ detail: String) {
            self.manualFeedback = success ? .success(detail) : .failure("\(action.title) failed. \(detail)")
            self.message = ""
            if fromMenu {
                let title = success ? "\(action.title) confirmed" : "\(action.title) update failed"
                postNotification(title: title, message: detail)
            }
        }

        guard !isBusy, !installingUpdate else {
            return finish(false, "Another update is in progress. Try again shortly.")
        }
        guard loggedIn else {
            return finish(false, "Sign in to ProperTime before updating attendance.")
        }
        if action == .exit && attendance.entry == nil {
            return finish(false, "Record or confirm today’s entry before updating the exit.")
        }
        guard saveSettings() else { return finish(false, message) }
        let progress = action == .entry ? "Recording today’s entry…" : "Updating today’s exit and task row…"
        manualFeedback = .busy(progress)
        performEngineCommand(action.rawValue, arguments: fromMenu ? ["--app-notifies"] : [],
                             busyMessage: progress) { success, output in
            self.refreshStatus()
            let fallback = success
                ? "\(action.title) update completed."
                : "Check Today in ProperTime before retrying. See Logs for details."
            finish(success, self.clean(output, fallback: fallback))
        }
    }

    @discardableResult
    func saveSettings() -> Bool {
        guard var updated = config else {
            message = "Could not read settings. Check Advanced Config."
            return false
        }
        guard canSaveAssignment else {
            message = "Choose a project and task to save your settings."
            return false
        }
        if showingSetup || editingAssignment {
            updated.project = assignment.project
            updated.task = assignment.task
        }
        updated.first_exit_after_hours = firstExitHours
        updated.exit_refresh_minutes = refreshMinutes
        updated.remote_enabled = remoteEnabled
        updated.remote_hours = remoteHours
        updated.remote_activity_minutes = remoteActivityMinutes
        updated.office_delay_minutes = officeDelayMinutes
        updated.return_idle_minutes = returnIdleMinutes
        updated.notify_on_success = notificationsEnabled
        do {
            try writeConfig(updated)
            config = updated
            message = "Settings saved."
            return true
        } catch {
            message = "Could not save settings: \(error.localizedDescription)"
            return false
        }
    }

    func finishSetup() {
        guard networkConfigured, loggedIn, saveSettings() else { return }
        UserDefaults.standard.set(true, forKey: "setupFinished")
        showingSetup = false
        editingAssignment = false
        message = serviceRunning ? "Setup saved." : "Setup complete. Choose Start Automation when you’re ready."
    }

    func setStartAtLogin(_ enabled: Bool) {
        startAtLogin = enabled
        UserDefaults.standard.set(enabled, forKey: "startAtLogin")
        do {
            try updateAppLoginAgent(enabled: enabled)
            if serviceRunning {
                try installLaunchAgent()
                serviceRunning = true
            }
            message = enabled
                ? "Automation and the menu bar will start when you log in."
                : "Automatic startup is disabled."
        } catch {
            startAtLogin.toggle()
            UserDefaults.standard.set(startAtLogin, forKey: "startAtLogin")
            message = "Could not change startup setting: \(error.localizedDescription)"
        }
    }

    func toggleDailyPause() {
        guard let config else { return }
        do {
            if pausedToday {
                try FileManager.default.removeItem(at: pauseURL)
                pausedToday = false
                message = serviceRunning ? "Normal reporting has resumed." : "Today’s pause cleared. Automation is stopped."
            } else {
                let day = reportingDate(timezone: config.timezone)
                try day.write(to: pauseURL, atomically: true, encoding: .utf8)
                pausedToday = true
                message = "Paused attendance updates for \(day)."
            }
            clock?.refresh()
        } catch {
            message = "Could not change today’s pause: \(error.localizedDescription)"
        }
    }

    func startAutomation() {
        guard networkConfigured else {
            message = "Capture the trigger Wi-Fi first."
            return
        }
        guard loggedIn else {
            message = "Sign in to ProperTime first."
            return
        }
        guard saveSettings() else { return }
        guard var updated = config else { return }
        updated.enabled = true
        updated.start_request = reportingDate(timezone: updated.timezone) + "/" + UUID().uuidString
        updated.notify_on_success = notificationsEnabled
        do {
            try writeConfig(updated)
            config = updated
            try updateAppLoginAgent(enabled: startAtLogin)
            try installLaunchAgent()
            serviceRunning = true
            message = "Automation is running in the background."
        } catch {
            message = "Could not start automation: \(error.localizedDescription)"
        }
    }

    func stopAutomation() {
        _ = runSync(
            executable: URL(fileURLWithPath: "/bin/launchctl"),
            arguments: ["bootout", "gui/\(getuid())/\(serviceLabel)"]
        )
        if var updated = config {
            updated.enabled = false
            updated.start_request = nil
            try? writeConfig(updated)
            config = updated
        }
        refreshStatus()
        message = "Automation stopped."
    }

    func testNotification() {
        postNotification(title: "ProperTime Wi-Fi", message: "Notifications are working.")
        message = "Sent a test notification."
    }

    func openLogs() {
        let url = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/ProperTimeWiFi", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        NSWorkspace.shared.open(url)
    }

    func openProperTime() {
        guard let address = config?.propertime_url, let url = URL(string: address),
              let scheme = url.scheme?.lowercased(), ["https", "http"].contains(scheme),
              url.host != nil else {
            message = "Check the ProperTime URL in Advanced Config."
            return
        }
        if !NSWorkspace.shared.open(url) {
            message = "Could not open ProperTime in your default browser."
        }
    }

    func openAdvancedConfig() {
        NSWorkspace.shared.open(configURL)
    }

    func refreshToday() {
        if let config {
            let day = reportingDate(timezone: config.timezone)
            let paused = (try? String(contentsOf: pauseURL, encoding: .utf8)) == day
            if paused != pausedToday { pausedToday = paused }
            let latest = AttendanceSummary.today(in: supportDirectory.appendingPathComponent("state.sqlite3"), day: day)
            if latest != attendance { attendance = latest }
        }
    }

    func refreshStatus() {
        refreshNetworkName()
        refreshToday()
        loggedIn = FileManager.default.fileExists(atPath: loginMarkerURL.path)
        let result = runSync(
            executable: URL(fileURLWithPath: "/bin/launchctl"),
            arguments: ["print", "gui/\(getuid())/\(serviceLabel)"]
        )
        serviceRunning = result.status == 0
        clock?.refresh()
    }

    private func prepareConfiguration() {
        do {
            try FileManager.default.createDirectory(at: supportDirectory, withIntermediateDirectories: true)
            let defaults = UserDefaults.standard
            let migrationKey = "appliedBackgroundReportingDefault"
            if !FileManager.default.fileExists(atPath: configURL.path) {
                let template = engineURL.appendingPathComponent("config.example.json")
                try FileManager.default.copyItem(at: template, to: configURL)
            } else if !defaults.bool(forKey: migrationKey) {
                // Older app installs copied an explicit false from the bundled template.
                let data = try Data(contentsOf: configURL)
                if var settings = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                   settings["headless"] as? Bool == false {
                    settings["headless"] = true
                    let updated = try JSONSerialization.data(withJSONObject: settings, options: [.prettyPrinted, .sortedKeys])
                    try updated.write(to: configURL, options: .atomic)
                }
            }
            defaults.set(true, forKey: migrationKey)
        } catch {
            message = "Could not prepare app data: \(error.localizedDescription)"
        }
    }

    private func reloadConfiguration() {
        do {
            let data = try Data(contentsOf: configURL)
            let loaded = try JSONDecoder().decode(ConfigDocument.self, from: data)
            config = loaded
            editingAssignment = !hasAssignment
            firstExitHours = loaded.first_exit_after_hours
            refreshMinutes = loaded.exit_refresh_minutes
            remoteEnabled = loaded.remote_enabled ?? true
            remoteHours = loaded.remote_hours ?? 9
            remoteActivityMinutes = loaded.remote_activity_minutes ?? 10
            officeDelayMinutes = loaded.office_delay_minutes ?? 10
            returnIdleMinutes = loaded.return_idle_minutes ?? 15
            notificationsEnabled = loaded.notify_on_success
            networkConfigured = !loaded.target_network_id.isEmpty || !loaded.target_ssid.isEmpty
            refreshNetworkName()
            loggedIn = FileManager.default.fileExists(atPath: loginMarkerURL.path)
        } catch {
            message = "Could not read configuration: \(error.localizedDescription)"
        }
    }

    private func writeConfig(_ document: ConfigDocument) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(document)
        try data.write(to: configURL, options: .atomic)
    }

    private func performEngineCommand(
        _ command: String,
        arguments: [String] = [],
        busyMessage: String,
        completion: @escaping (Bool, String) -> Void
    ) {
        guard !isBusy else { return }
        isBusy = true
        message = busyMessage
        let process = Process()
        let pipe = Pipe()
        process.executableURL = pythonURL
        process.arguments = ["-m", "propertime_wifi.main", command, "--config", configURL.path] + arguments
        process.currentDirectoryURL = engineURL
        process.environment = engineEnvironment()
        process.standardOutput = pipe
        process.standardError = pipe
        do {
            try process.run()
            // Drain while running so a long browser error cannot fill the pipe.
            DispatchQueue.global(qos: .userInitiated).async {
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                let output = String(decoding: data, as: UTF8.self)
                DispatchQueue.main.async {
                    self.isBusy = false
                    completion(process.terminationStatus == 0, output)
                }
            }
        } catch {
            isBusy = false
            completion(false, error.localizedDescription)
        }
    }

    private let resumeKey = "resumeServiceAfterAppUpdate"

    func stopServiceForUpdate() throws {
        guard (NSDictionary(contentsOf: launchAgentURL)?["WorkingDirectory"] as? String) == engineURL.path else { return }
        let tool = URL(fileURLWithPath: "/bin/launchctl")
        let job = "gui/\(getuid())/\(serviceLabel)"
        guard runSync(executable: tool, arguments: ["print", job]).status == 0 else { return }
        UserDefaults.standard.set(Bundle.main.bundlePath, forKey: resumeKey)
        let result = runSync(executable: tool, arguments: ["bootout", job])
        if result.status != 0 {
            throw NSError(domain: "ProperTimeWiFi", code: Int(result.status), userInfo: [
                NSLocalizedDescriptionKey: clean(result.output, fallback: "Could not stop the attendance service for the update.")
            ])
        }
    }

    func resumeServiceAfterUpdate() {
        guard UserDefaults.standard.string(forKey: resumeKey) == Bundle.main.bundlePath else { return }
        do {
            let tool = URL(fileURLWithPath: "/bin/launchctl")
            if runSync(executable: tool, arguments: ["print", "gui/\(getuid())/\(serviceLabel)"]).status != 0 {
                try installLaunchAgent()
            }
            UserDefaults.standard.removeObject(forKey: resumeKey)
        } catch {
            message = "Could not restart attendance after the update: \(error.localizedDescription)"
        }
    }

    private func installLaunchAgent() throws {
        let logs = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/ProperTimeWiFi", isDirectory: true)
        try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(
            at: launchAgentURL.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        let plist: [String: Any] = [
            "Label": serviceLabel,
            "ProgramArguments": [
                pythonURL.path,
                "-m",
                "propertime_wifi.main",
                "run",
                "--config",
                configURL.path,
            ],
            "WorkingDirectory": engineURL.path,
            "RunAtLoad": startAtLogin,
            "KeepAlive": startAtLogin,
            "ThrottleInterval": 30,
            "StandardOutPath": logs.appendingPathComponent("launch-agent.stdout.log").path,
            "StandardErrorPath": logs.appendingPathComponent("launch-agent.stderr.log").path,
            "EnvironmentVariables": [
                "PROPERTIME_NOTIFICATION_COMMAND": appExecutableURL.path,
                "PYTHONPATH": "\(engineURL.appendingPathComponent("vendor").path):\(engineURL.path)",
            ],
        ]
        let data = try PropertyListSerialization.data(
            fromPropertyList: plist,
            format: .xml,
            options: 0
        )
        try data.write(to: launchAgentURL, options: .atomic)

        _ = runSync(
            executable: URL(fileURLWithPath: "/bin/launchctl"),
            arguments: ["bootout", "gui/\(getuid())/\(serviceLabel)"]
        )
        let result = runSync(
            executable: URL(fileURLWithPath: "/bin/launchctl"),
            arguments: ["bootstrap", "gui/\(getuid())", launchAgentURL.path]
        )
        if result.status != 0 {
            throw NSError(
                domain: "ProperTimeWiFi",
                code: Int(result.status),
                userInfo: [NSLocalizedDescriptionKey: clean(result.output, fallback: "launchctl failed")]
            )
        }
        if !startAtLogin {
            let kickstart = runSync(
                executable: URL(fileURLWithPath: "/bin/launchctl"),
                arguments: ["kickstart", "gui/\(getuid())/\(serviceLabel)"]
            )
            if kickstart.status != 0 {
                throw NSError(
                    domain: "ProperTimeWiFi",
                    code: Int(kickstart.status),
                    userInfo: [NSLocalizedDescriptionKey: clean(kickstart.output, fallback: "launchctl kickstart failed")]
                )
            }
        }
    }

    private func updateAppLoginAgent(enabled: Bool) throws {
        try FileManager.default.createDirectory(
            at: appLoginAgentURL.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        _ = runSync(
            executable: URL(fileURLWithPath: "/bin/launchctl"),
            arguments: ["bootout", "gui/\(getuid())/\(appLoginLabel)"]
        )
        if !enabled {
            if FileManager.default.fileExists(atPath: appLoginAgentURL.path) {
                try FileManager.default.removeItem(at: appLoginAgentURL)
            }
            return
        }
        let plist: [String: Any] = [
            "Label": appLoginLabel,
            "ProgramArguments": [
                "/usr/bin/open",
                "-gj",
                Bundle.main.bundlePath,
            ],
            "RunAtLoad": true,
            "LimitLoadToSessionType": "Aqua",
        ]
        let data = try PropertyListSerialization.data(
            fromPropertyList: plist,
            format: .xml,
            options: 0
        )
        try data.write(to: appLoginAgentURL, options: .atomic)
    }

    private func runSync(executable: URL, arguments: [String]) -> (status: Int32, output: String) {
        let process = Process()
        let pipe = Pipe()
        process.executableURL = executable
        process.arguments = arguments
        process.standardOutput = pipe
        process.standardError = pipe
        do {
            try process.run()
            process.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            return (process.terminationStatus, String(data: data, encoding: .utf8) ?? "")
        } catch {
            return (-1, error.localizedDescription)
        }
    }

    private func engineEnvironment() -> [String: String] {
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = "\(engineURL.appendingPathComponent("vendor").path):\(engineURL.path)"
        return environment
    }

    private func clean(_ output: String, fallback: String) -> String {
        let lines = output
            .split(separator: "\n")
            .map(String.init)
            .filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        return lines.last ?? fallback
    }
}

struct StatusPill: View {
    let active: Bool
    let activeText: String
    let inactiveText: String

    var body: some View {
        HStack(spacing: 7) {
            Circle()
                .fill(active ? Color.green : Color.secondary.opacity(0.55))
                .frame(width: 9, height: 9)
            Text(active ? activeText : inactiveText)
                .font(.subheadline.weight(.medium))
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 6)
        .background(.quaternary, in: Capsule())
    }
}

struct TodayTimesRow: View {
    let attendance: AttendanceSummary
    let openProperTime: () -> Void

    var body: some View {
        HStack(spacing: 16) {
            timeField("Entry", time: attendance.entry, placeholder: "—")
            timeField("Latest exit", time: attendance.exit, placeholder: "")
            Spacer(minLength: 0)
            Button("Open ProperTime", action: openProperTime)
                .help("Open the reporting site in your default browser for manual changes.")
        }
    }

    private func timeField(_ label: String, time: String?, placeholder: String) -> some View {
        let value = attendance.unavailable ? "Unavailable" : time
        return HStack(spacing: 6) {
            Text(label)
            Text(value ?? placeholder)
                .monospacedDigit()
                .padding(.horizontal, 6)
                .frame(minWidth: 82, minHeight: 26)
                .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 5))
                .overlay {
                    RoundedRectangle(cornerRadius: 5).strokeBorder(.secondary.opacity(0.45))
                }
        }
        .fixedSize()
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(label))
        .accessibilityValue(Text(value ?? "No time recorded"))
    }
}

struct ContentView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                header
                GroupBox {
                    VStack(spacing: 12) {
                        TodayTimesRow(attendance: model.attendance, openProperTime: model.openProperTime)
                        Divider()
                        HStack {
                            Text("Manual update")
                                .foregroundStyle(.secondary)
                            Spacer()
                            Button("Entry") { model.performManualUpdate(.entry) }
                                .disabled(model.isBusy || !model.loggedIn || !model.canSaveAssignment)
                                .help("Confirm an open entry or start a new interval after the latest exit.")
                            Button("Exit") { model.performManualUpdate(.exit) }
                                .disabled(model.isBusy || !model.loggedIn || !model.canSaveAssignment || model.attendance.entry == nil)
                                .help("Close the open interval or replace its latest exit and task row.")
                        }
                        if let feedback = model.manualFeedback {
                            HStack(alignment: .firstTextBaseline) {
                                switch feedback {
                                case .busy(let text):
                                    ProgressView().controlSize(.small)
                                    Text(text)
                                case .success(let text):
                                    Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                                    Text(text)
                                case .failure(let text):
                                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                                    Text(text)
                                    Spacer()
                                    Button("Logs…") { model.openLogs() }
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .textSelection(.enabled)
                        }
                    }
                    .monospacedDigit()
                    .padding(.vertical, 4)
                } label: {
                    HStack {
                        Text("Today")
                        Spacer()
                        Button(model.pauseButtonTitle) { model.toggleDailyPause() }
                            .font(.callout)
                    }
                }
                setup
                ReportingSettings(model: model)
                controls
                Text(model.message)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 2)
            }
            .padding(26)
        }
        .frame(width: 600, height: 680)
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 14) {
            Image(systemName: "clock.badge.checkmark")
                .font(.system(size: 34, weight: .medium))
                .foregroundStyle(.blue)
            VStack(alignment: .leading, spacing: 3) {
                Text("ProperTime Wi-Fi")
                    .font(.title2.weight(.semibold))
                HStack(spacing: 8) {
                    Text(ReleaseNotes.versionLabel).foregroundStyle(.secondary)
                    Button("What’s New…") { model.showReleaseNotes() }
                        .buttonStyle(.link)
                }
                .font(.callout)
                Text(model.reportingSummary)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            StatusPill(
                active: model.serviceRunning && model.loggedIn && !model.pausedToday,
                activeText: "Running",
                inactiveText: model.automationStatus
            )
        }
    }

    private var setup: some View {
        GroupBox("Setup") {
            VStack(spacing: 13) {
                HStack {
                    Label("Trigger Wi-Fi", systemImage: "wifi")
                    Spacer()
                    if let name = model.selectedNetworkName {
                        Text(name).lineLimit(1).textSelection(.enabled).help(name)
                    } else if model.networkConfigured {
                        Text("Name unavailable").foregroundStyle(.secondary)
                            .help(model.networkNameHint)
                    } else {
                        Text("None selected").foregroundStyle(.secondary)
                    }
                    if model.networkConfigured {
                        StatusPill(
                            active: model.triggerConnected == true,
                            activeText: "Connected",
                            inactiveText: model.triggerConnected == nil ? "Unknown" : "Not connected"
                        ).fixedSize()
                    }
                }
                Divider()
                HStack {
                    Label("ProperTime account", systemImage: "person.crop.circle")
                    Spacer()
                    StatusPill(
                        active: model.loggedIn,
                        activeText: "Signed in",
                        inactiveText: "Sign-in needed"
                    )
                }
                HStack {
                    PageCheckStatus(result: model.pageCheck)
                    Spacer()
                    Button("Setup") { model.showingSetup = true }
                        .disabled(model.isBusy)
                }
            }
            .padding(.vertical, 6)
        }
    }

}

struct PageCheckControl: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button("Check ProperTime Page") { model.checkProperTimePage() }
                .disabled(model.isBusy || !model.loggedIn)
            PageCheckStatus(result: model.pageCheck)
        }
    }
}

struct PageCheckStatus: View {
    let result: PageCheck

    var body: some View {
        Group {
            switch result {
            case .idle: EmptyView()
            case .checking:
                HStack { ProgressView().controlSize(.small); Text("Checking connection…") }
            case .connected:
                Label("Connected · Today’s reporting page opened.", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green)
            case .failed(let reason):
                Label("Page check failed. " + reason, systemImage: "exclamationmark.triangle.fill")
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
        }
    }
}

struct ReportingSettings: View {
    @ObservedObject var model: AppModel
    var inSetup = false

    private var remoteSettings: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Remote work").font(.headline)
            Text("New remote entries start Sunday through Thursday, 06:00–22:00. The first session must fit before midnight.")
                .foregroundStyle(.secondary)
            Stepper("Start after \(model.remoteActivityMinutes) min of activity",
                    value: $model.remoteActivityMinutes, in: 1...60)
            Stepper("Finish after \(model.remoteHours) hours, including breaks",
                    value: $model.remoteHours, in: 1...23)
            Divider()
            Text("Office Wi-Fi ends remote work immediately.").font(.callout)
            Stepper("Wait \(model.officeDelayMinutes) min before office entry",
                    value: $model.officeDelayMinutes, in: 1...60)
            Stepper("End return trip after \(model.returnIdleMinutes) min idle",
                    value: $model.returnIdleMinutes, in: 1...120)
            Text(inSetup ? "Finish Setup to save changes." : "Choose Save Settings to apply changes.")
                .font(.callout).foregroundStyle(.secondary)
        }
        .frame(width: 340, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(20)
    }

    var body: some View {
        GroupBox("Reporting") {
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 12) {
                if inSetup || model.editingAssignment {
                    GridRow {
                        Text("Project")
                        HStack {
                            Picker("Project", selection: $model.assignment.project) {
                                Text(model.isBusy && model.assignment.projects.isEmpty ? "Loading projects…" : "Choose a project")
                                    .tag("").disabled(true)
                                ForEach(model.assignment.projects, id: \.project) { item in
                                    Text(item.project).tag(item.project)
                                }
                            }
                            .labelsHidden()
                            .frame(width: 260, alignment: .leading)
                            .help(model.assignment.project)
                            .disabled(model.assignment.projects.isEmpty || model.isBusy)
                            if model.isBusy && model.assignment.projects.isEmpty {
                                ProgressView().controlSize(.small).accessibilityLabel("Loading projects and tasks")
                            } else {
                                Button { model.loadAssignments(refresh: true) } label: {
                                    Image(systemName: "arrow.clockwise")
                                }
                                .help("Reload projects and tasks from ProperTime")
                                .accessibilityLabel("Reload projects and tasks")
                                .disabled(model.isBusy || !model.networkConfigured || !model.loggedIn)
                            }
                        }
                        .onAppear { model.loadAssignments() }
                    }
                    GridRow {
                        Text("Task")
                        HStack {
                            Picker("Task", selection: $model.assignment.task) {
                                Text(taskPrompt).tag("").disabled(true)
                                ForEach(model.assignment.tasks, id: \.self) { task in
                                    Text(task).tag(task)
                                }
                            }
                            .labelsHidden()
                            .frame(width: 260, alignment: .leading)
                            .help(model.assignment.task)
                            .disabled(model.assignment.tasks.isEmpty || model.isBusy)
                            if !inSetup {
                                if model.hasAssignment {
                                    Button("Cancel") { model.editingAssignment = false }
                                }
                                Button("Done") {
                                    if model.saveSettings() { model.editingAssignment = false }
                                }
                                .disabled(!model.assignment.isValid || model.isBusy)
                            }
                        }
                    }
                    if let error = model.assignmentError {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .font(.callout)
                            .foregroundStyle(.orange)
                            .fixedSize(horizontal: false, vertical: true)
                            .gridCellColumns(2)
                    }
                } else {
                    GridRow {
                        Text("Project / task")
                        HStack {
                            Text("\(model.project) / \(model.task)")
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                                .help("\(model.project) / \(model.task)")
                            Button("Edit…") { model.editingAssignment = true }
                                .disabled(model.isBusy)
                                .accessibilityLabel("Edit project and task")
                        }
                    }
                }
                GridRow {
                    Text("Remote work")
                    HStack {
                        Toggle("Detect Mac activity off office Wi-Fi", isOn: $model.remoteEnabled)
                        Button("Timing…") { model.showRemoteSettings = true }
                            .popover(isPresented: $model.showRemoteSettings) { remoteSettings }
                    }
                }
                GridRow {
                    Text("Office exit")
                    Stepper("After \(model.firstExitHours) hours", value: $model.firstExitHours, in: 1...24)
                }
                GridRow {
                    Text("Office updates")
                    Stepper("Every \(model.refreshMinutes) minutes", value: $model.refreshMinutes, in: 5...60, step: 5)
                }
                GridRow {
                    Text("Notifications")
                    HStack {
                        Toggle("Notify after every entry and exit update", isOn: $model.notificationsEnabled)
                        Button("Test") { model.testNotification() }
                    }
                }
                GridRow {
                    Text("Startup")
                    Toggle(
                        "Start automation and menu bar when I log in",
                        isOn: Binding(
                            get: { model.startAtLogin },
                            set: { model.setStartAtLogin($0) }
                        )
                    )
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 6)
        }
    }

    private var taskPrompt: String {
        if model.assignment.project.isEmpty { return "Choose a project first" }
        return model.assignment.tasks.isEmpty ? "No tasks for this project" : "Choose a task"
    }
}

extension ContentView {
    fileprivate var controls: some View {
        HStack {
            Button("Save Settings") { model.saveSettings() }
                .disabled(model.isBusy || !model.canSaveAssignment)
            Button("Advanced Config…") { model.openAdvancedConfig() }
            Button("Logs…") { model.openLogs() }
            Button("Hide to Menu Bar") { model.hideToMenuBar() }
            Spacer()
            if model.serviceRunning {
                Button("Stop Automation", role: .destructive) { model.stopAutomation() }
            } else {
                Button("Start Automation") { model.startAutomation() }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.isBusy || !model.networkConfigured || !model.loggedIn || !model.canSaveAssignment)
            }
        }
    }
}

struct WindowAccessor: NSViewRepresentable {
    let onResolve: (NSWindow) -> Void

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            if let window = view.window { onResolve(window) }
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            if let window = nsView.window { onResolve(window) }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    weak var model: AppModel?

    func applicationWillFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void) {
        completion([.banner, .list, .sound])
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        model?.updates.prepareForTermination() ?? .terminateNow
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard let model else { return true }
        model.showMainWindow()
        return false
    }
}

struct ProperTimeWiFiApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()

    var body: some Scene {
        Window("ProperTime Wi-Fi", id: "main") {
            Group {
                if model.showingSetup {
                    SetupAssistant(model: model)
                } else {
                    ContentView(model: model)
                }
            }
            .disabled(model.installingUpdate)
            .sheet(isPresented: $model.showingReleaseNotes) { ReleaseNotesView() }
            .background(WindowAccessor { window in
                delegate.model = model
                model.attachMainWindow(window)
            })
        }
        .windowResizability(.contentSize)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("What’s New…") { model.showReleaseNotes() }
                    .disabled(model.installingUpdate)
                Button("Check for Updates…") { model.updates.check() }
                    .disabled(model.isBusy || !model.canCheckForUpdates || model.installingUpdate)
            }
        }

        Settings {
            VStack(alignment: .leading, spacing: 12) {
                Text("ProperTime Wi-Fi")
                    .font(.headline)
                Text("Use the main window to configure and control the automation.")
                    .foregroundStyle(.secondary)
            }
            .padding(24)
            .frame(width: 420)
        }
    }
}

