import SwiftUI

struct SetupAssistant: View {
    @ObservedObject var model: AppModel

    private enum Step: Int {
        case network = 1, account, reporting
    }
    private final class Navigation: ObservableObject {
        @Published var step: Step = .network
        @Published var showFeedback = false
    }
    @StateObject private var navigation = Navigation()
    private var step: Step { navigation.step }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Text("Setup Assistant").font(.headline)
                Spacer()
                Text("Step \(step.rawValue) of 3").foregroundStyle(.secondary)
            }
            ProgressView(value: Double(step.rawValue), total: 3)

            switch step {
            case .network:
                Label("Choose your work Wi-Fi", systemImage: "wifi").font(.title2)
                Text("Save your office network here. You can also enable automatic reporting away from the office in step 3.")
                Button("Use Current Wi-Fi") {
                    navigation.showFeedback = true
                    model.captureCurrentNetwork()
                }
                LabeledContent("Selected Wi-Fi", value: model.networkConfigured
                    ? (model.selectedNetworkName ?? "Name unavailable") : "None selected")
                if model.networkConfigured && model.selectedNetworkName == nil {
                    Text(model.networkNameHint).font(.callout).foregroundStyle(.secondary)
                    Button("Show Wi-Fi Name") { model.revealNetworkName() }
                }
            case .account:
                Label("Connect your ProperTime account", systemImage: "person.crop.circle").font(.title2)
                Text("Sign in through the browser window that opens. The app keeps this session for future punches.")
                Button(model.loggedIn ? "Sign In Again" : "Sign In") {
                    navigation.showFeedback = true
                    model.signIn()
                }
                if model.loggedIn {
                    PageCheckControl(model: model)
                }
            case .reporting:
                Text("Review your reporting settings").font(.title2)
                ReportingSettings(model: model, inSetup: true)
                if !model.serviceRunning {
                    Text("After setup, use Start Automation in the main window to begin reporting.")
                        .foregroundStyle(.secondary)
                }
            }

            if navigation.showFeedback && !(step == .account && model.pageCheck != .idle) {
                HStack {
                    if model.isBusy { ProgressView().controlSize(.small) }
                    Text(model.message).font(.callout).textSelection(.enabled)
                }
            }
            Spacer(minLength: 12)
            Divider()
            HStack {
                Button("Set Up Later") { model.showingSetup = false }
                Spacer()
                if step != .network {
                    Button("Back") { move(to: step == .reporting ? .account : .network) }
                }
                Button(step == .reporting ? "Finish Setup" : "Continue") {
                    switch step {
                    case .network: move(to: .account)
                    case .account: move(to: .reporting)
                    case .reporting:
                        navigation.showFeedback = true
                        model.finishSetup()
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(step == .network && !model.networkConfigured ||
                          step == .account && !model.loggedIn ||
                          step == .reporting && !model.assignment.isValid)
            }
        }
        .disabled(model.isBusy)
        .padding(26)
        .onAppear { model.refreshNetworkName() }
        .frame(width: 600, height: 600)
    }

    private func move(to next: Step) {
        navigation.showFeedback = false
        navigation.step = next
    }
}
