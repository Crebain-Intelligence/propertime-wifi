import Foundation

@main
struct AssignmentSelectionTests {
    static func main() throws {
        let json = """
        [{"project":"Alpha","tasks":["Design","Shared"]},
         {"project":"Beta","tasks":["בדיקה","Shared"]},
         {"project":"Gamma","tasks":[]}]
        """
        let projects = try JSONDecoder().decode([AssignmentSelection.Project].self, from: Data(json.utf8))
        var selection = AssignmentSelection(projects: projects)
        precondition(!selection.isValid && selection.tasks.isEmpty)
        selection = AssignmentSelection(projects: projects, project: "alpha", task: "SHARED")
        precondition(selection.isValid && selection.project == "Alpha" && selection.task == "Shared")
        selection.project = "Beta"
        precondition(selection.task.isEmpty && !selection.isValid)
        precondition(selection.tasks == ["בדיקה", "Shared"])
        selection.task = "Design"
        precondition(!selection.isValid)
        selection.task = "בדיקה"
        precondition(selection.isValid)
        selection.project = "Gamma"
        precondition(!selection.isValid && selection.tasks.isEmpty)
        let stale = AssignmentSelection(projects: projects, project: "Alpha", task: "Removed")
        precondition(stale.project == "Alpha" && stale.task.isEmpty && !stale.isValid)

        let solo = AssignmentSelection.Project(project: "Solo", tasks: ["Shared"])
        let fresh = AssignmentSelection(projects: [solo])
        precondition(fresh.project == "Solo" && fresh.task == "Shared" && fresh.isValid)
        let oneProject = AssignmentSelection(projects: [projects[0]])
        precondition(oneProject.project == "Alpha" && oneProject.task.isEmpty && !oneProject.isValid)
        let replaced = AssignmentSelection(projects: [projects[0]], project: "Removed", task: "Shared")
        precondition(replaced.project == "Alpha" && replaced.task.isEmpty)
        selection = AssignmentSelection(projects: projects + [solo])
        precondition(selection.project.isEmpty && selection.task.isEmpty)
        selection.project = "Solo"
        precondition(selection.task == "Shared" && selection.isValid)
        selection.project = "Alpha"
        precondition(selection.task.isEmpty && !selection.isValid)
        let refreshed = AssignmentSelection(projects: projects + [solo], project: "Solo", task: "Removed")
        precondition(refreshed.task == "Shared" && refreshed.isValid)
    }
}
