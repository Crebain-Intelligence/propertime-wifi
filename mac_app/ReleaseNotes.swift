import SwiftUI

struct ReleaseNotes {
    let heading: String
    var changes: [String] = []

    static var versionLabel: String {
        guard let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String else {
            return "Version unavailable"
        }
        return "Version \(version)"
    }

    static let bundled: [ReleaseNotes] = {
        guard let url = Bundle.main.url(forResource: "CHANGELOG", withExtension: "md"),
              let source = try? String(contentsOf: url, encoding: .utf8) else { return [] }

        var releases: [ReleaseNotes] = []
        for line in source.components(separatedBy: .newlines) {
            if line.hasPrefix("## ") {
                releases.append(ReleaseNotes(heading: String(line.dropFirst(3))))
            } else if line.hasPrefix("- "), !releases.isEmpty {
                releases[releases.count - 1].changes.append(String(line.dropFirst(2)))
            } else if let dot = line.firstIndex(of: "."), Int(line[..<dot]) != nil,
                      line[dot...].hasPrefix(". "), !releases.isEmpty {
                releases[releases.count - 1].changes.append(String(line[dot...].dropFirst(2)))
            } else if line.first?.isWhitespace == true, let last = releases.last?.changes.indices.last {
                releases[releases.count - 1].changes[last] += " " + line.trimmingCharacters(in: .whitespaces)
            }
        }
        return releases
    }()
}

struct ReleaseNotesView: View {
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("What’s New").font(.title.bold()).accessibilityAddTraits(.isHeader)
            Text("ProperTime Wi-Fi · \(ReleaseNotes.versionLabel)").foregroundStyle(.secondary)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    if ReleaseNotes.bundled.isEmpty {
                        Text("Release notes are unavailable for this build.")
                    }
                    ForEach(ReleaseNotes.bundled, id: \.heading) { release in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(LocalizedStringKey(release.heading))
                                .font(.headline)
                                .accessibilityAddTraits(.isHeader)
                            ForEach(release.changes.indices, id: \.self) { index in
                                HStack(alignment: .firstTextBaseline, spacing: 8) {
                                    Text("\(index + 1).").accessibilityHidden(true)
                                    Text(LocalizedStringKey(release.changes[index]))
                                }
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 4)
                .textSelection(.enabled)
            }
            Divider()
            HStack {
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(22)
        .frame(width: 510, height: 440)
    }
}
