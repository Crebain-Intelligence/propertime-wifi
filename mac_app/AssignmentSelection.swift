import Foundation

private extension Array {
    var onlyOption: Element? { count == 1 ? first : nil }
}

struct AssignmentSelection {
    struct Project: Decodable {
        let project: String
        let tasks: [String]
    }

    let projects: [Project]
    var project: String {
        didSet {
            if project != oldValue { task = tasks.onlyOption ?? "" }
        }
    }
    var task: String

    var tasks: [String] {
        projects.first { $0.project == project }?.tasks ?? []
    }

    var isValid: Bool {
        !project.isEmpty && !task.isEmpty && tasks.contains(task)
    }

    init(projects: [Project] = [], project: String = "", task: String = "") {
        self.projects = projects
        // Older versions accepted typed names and matched them case-insensitively.
        let match = projects.first { $0.project.caseInsensitiveCompare(project) == .orderedSame }
        let selected = match ?? projects.onlyOption
        self.project = selected?.project ?? ""
        // Never carry a task from a removed project into a different project.
        let savedTask = match?.tasks.first { $0.caseInsensitiveCompare(task) == .orderedSame }
        self.task = savedTask ?? selected?.tasks.onlyOption ?? ""
    }
}
