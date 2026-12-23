import Foundation
import Testing

@testable import AgentAwakeKit

private func one(
    _ id: String, found: Bool = true, installed: Bool = false, older: Bool = false, waiting: Bool = false
) -> Report.Setup {
    Report.Setup(
        id: id, title: id.uppercased(), found: found, installed: installed, otherCopy: older, waiting: waiting,
        unreadable: false, file: "", step: waiting ? "step" : "", stepCommand: "")
}

private func report(_ agents: Report.Setup...) throws -> Report {
    let json = """
        {"version":"0.1.0","settings":{"keep_display_on":false,"closed_lid":false,"enabled":true,"wait_minutes":0,"low_battery_percent":10,"only_while_charging":false},"problem":null,"session_remaining":null,
         "closed_lid_problem":"","held_back":"","battery_percent":null,
         "timer":null,"leases":[],"installed":{"watchdog":false},"agents":[]}
        """
    var report = try Report.decode(Data(json.utf8))
    report.agents = agents
    return report
}

@Test func theFirstVisitOffersWhatIsOnThisMac() throws {
    let state = SetupState(try report(one("a", found: false), one("b"), one("c")))
    #expect(state.rows.map(\.id) == ["b", "c", "a"])
    #expect(state.chosen == ["b", "c"] && state.canInstall && state.removed.isEmpty)
}

@Test func aLaterVisitShowsWhatIsInstalled() throws {
    var state = SetupState(try report(one("a", installed: true), one("b"), one("c", installed: true)))
    #expect(state.chosen == ["a", "c"])
    state.choose("a", false)
    state.choose("b", true)
    #expect(state.chosen == ["b", "c"] && state.removed == ["a"])
}

@Test func nothingChosenIsNothingToInstall() throws {
    var state = SetupState(try report(one("a")))
    state.choose("a", false)
    #expect(!state.canInstall)
    #expect(!SetupState().canInstall)
}

@Test func anOlderSetupMattersOnlyForAChosenAgent() throws {
    var state = SetupState(try report(one("a", older: true), one("b")))
    #expect(state.olderIsInTheWay)
    state.choose("a", false)
    #expect(!state.olderIsInTheWay)
}

@Test func theStepsComeOneAfterTheOther() throws {
    let both = try report(one("a", waiting: true), one("b", waiting: true))
    var state = SetupState(both)
    state.proceed(both)
    #expect(state.step == .oneStep(id: "a", title: "A", text: "step", command: "") && state.dot == 1 && state.moreSteps)
    state.postpone()
    state.proceed(both)
    #expect(state.step == .oneStep(id: "b", title: "B", text: "step", command: "") && !state.moreSteps)
    state.proceed(try report(one("a", waiting: true), one("b")))
    #expect(state.step == .done && state.dot == 2)
}

@Test func anAgentThatWasNotChosenHasNoStep() throws {
    let known = try report(one("a", waiting: true), one("b"))
    var state = SetupState(known)
    state.choose("a", false)
    state.proceed(known)
    #expect(state.step == .done)
}

/// A stand-in for the program inside the app: writes down what it was asked.
@MainActor private func setUp(_ answer: String) throws -> (SetupModel, URL) {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let program = folder.appendingPathComponent("agent-awake")
    let script = """
        #!/bin/sh
        [ "$1" = status ] && exec cat "$(dirname "$0")/answer"
        echo "$*" >> "$(dirname "$0")/asked"
        """
    try script.write(to: program, atomically: true, encoding: .utf8)
    try answer.write(to: folder.appendingPathComponent("answer"), atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: program.path)
    let tool = Tool(environment: ["AGENT_AWAKE_HOME": "/nonexistent"], bundled: program)
    return (SetupModel(tool: tool, finished: {}), folder.appendingPathComponent("asked"))
}

@MainActor private func wait(for condition: () -> Bool) async throws {
    for _ in 0..<200 where !condition() { try await Task.sleep(for: .milliseconds(50)) }
    #expect(condition())
}

@MainActor @Test func installingRunsTheProgramInTheApp() async throws {
    let answer = """
        {"version":"0.1.0","settings":{"keep_display_on":false,"closed_lid":false,"enabled":true,"wait_minutes":0,"low_battery_percent":10,"only_while_charging":false},"problem":null,"session_remaining":null,
         "closed_lid_problem":"","held_back":"","battery_percent":null,
         "timer":null,"leases":[],"installed":{"watchdog":true},"agents":[
         {"id":"claude","title":"Claude Code","found":true,"installed":true,"other_copy":false,"waiting":false,"unreadable":false,"file":"","step":"","step_command":""},
         {"id":"codex","title":"Codex","found":true,"installed":false,"other_copy":true,"waiting":false,"unreadable":false,"file":"","step":"","step_command":""}]}
        """
    let (model, asked) = try setUp(answer)
    model.begin()
    try await wait { !model.state.rows.isEmpty }
    model.choose("claude", false)
    model.choose("codex", true)
    model.install()
    #expect(model.state.step == .olderSetup)  // asks before it replaces anything
    #expect(!FileManager.default.fileExists(atPath: asked.path))
    model.replaceOlderSetup()
    try await wait { model.state.step == .done }
    let lines = try String(contentsOf: asked, encoding: .utf8)
    #expect(lines == "uninstall --agent claude\ninstall --agent codex --replace-other-copy\n")
}
