import Foundation
import Testing

@testable import AgentAwakeKit

let now = Date(timeIntervalSince1970: 1_900_000_000)
var utc: Calendar {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "UTC")!
    return calendar
}

func agent(
    _ name: String = "a", of kind: String = "Claude Code", idle: Int = 0, tasks: Int = 0, live: Bool = true,
    folder: String = "web-shop"
) -> Report.Agent {
    .init(
        name: name, agent: kind == "Claude Code" ? "claude" : kind.lowercased(), title: kind, folder: folder,
        idleSeconds: idle, live: live, backgroundTasks: tasks)
}

func known(
    _ title: String = "Claude Code", found: Bool = true, installed: Bool = true, older: Bool = false,
    waiting: Bool = false, unreadable: Bool = false, command: String = ""
) -> Report.Setup {
    .init(
        id: title == "Claude Code" ? "claude" : title.lowercased(), title: title, found: found, installed: installed,
        otherCopy: older, waiting: waiting, unreadable: unreadable, file: "/x/settings.json", step: "",
        stepCommand: command)
}

func report(
    agents: [Report.Agent] = [], left: Int? = nil, length: Int = 3600, held: String = "", session: Int? = 3000,
    problem: String? = nil, watchdog: Bool = true, lid: Bool = false, lidProblem: String = "",
    settings: Report.Settings = .init(), wait: Int? = nil, known: [Report.Setup] = [known()]
) -> Report {
    var settings = settings
    settings.closedLid = lid
    return Report(
        version: "0.1.0", problem: problem, sessionRemaining: session, closedLidProblem: lidProblem, settings: settings, waitRemaining: wait, heldBack: held,
        batteryPercent: 9, timer: left.map { Report.Timer(length: length, endsAt: 1_900_000_000 + $0) }, leases: agents,
        installed: ["watchdog": watchdog], agents: known)
}

private func state(
    agents: [Report.Agent] = [], left: Int? = nil, length: Int = 3600, held: String = "", session: Int? = 3000,
    problem: String? = nil, watchdog: Bool = true, lid: Bool = false, lidProblem: String = ""
) -> PanelState {
    PanelState(
        report(
            agents: agents, left: left, length: length, held: held, session: session, problem: problem,
            watchdog: watchdog, lid: lid, lidProblem: lidProblem), now: now, calendar: utc)
}

@Test func idle() {
    let state = state(session: nil)
    #expect(state.title == "Your Mac can sleep")
    #expect(!state.awake && !state.warning && state.menuBarText.isEmpty)
}

@Test func oneAndSeveralAgents() {
    #expect(state(agents: [agent()]).detail == "Claude Code is working")
    #expect(state(agents: [agent("a"), agent("b")]).detail == "2 sessions of Claude Code are working")
    #expect(state(agents: [agent(live: false)], session: nil).agents.isEmpty)
}

@Test func timerTexts() {
    let timer = state(left: 5040, length: 14400)
    #expect(timer.detail == "1:24 left")
    #expect(timer.menuBarText == "1:24")
    #expect(timer.chip == .fourHours)
    #expect(timer.timerText == "1:24 left. Press again to stop.")
    #expect(state(left: 59, length: 777).menuBarText == "0:01")
    #expect(state(left: 60, length: 777).chip == .until)
    #expect(state(agents: [agent()], left: 60).detail == "Claude Code is working, and until 17:47")
}

@Test func whatStopsIt() {
    let low = state(agents: [agent()], held: "battery", session: nil)
    #expect(low.title == "Stopped: battery at 9%")
    #expect(low.warning && !low.awake && low.menuBarText.isEmpty)
    #expect(state(agents: [agent()], held: "heat", session: nil).title == "Stopped: too hot")
    #expect(state(problem: "macOS refused").detail == "macOS refused")
    #expect(state(watchdog: false).title == "Not set up yet")
    #expect(!state(watchdog: false).ready)
}

@Test func neverClaimsToBeAwakeWithoutASession() {
    for session in [nil, -3] {  // the second is how the first versions of the tool said it
        let state = state(agents: [agent()], session: session)
        #expect(!state.awake && state.warning)
    }
}

@Test func agentRows() {
    #expect(PanelState.rows([agent(idle: 59)])[0].detail == "Claude Code, active now")
    #expect(PanelState.rows([agent(idle: 130)])[0].detail == "Claude Code, active 2 min ago")
    #expect(PanelState.rows([agent(tasks: 2)])[0].detail == "Claude Code, 2 background tasks")
    #expect(PanelState.rows([agent(folder: "")])[0].title == "Claude Code")
}

@Test func theToolsRealOutputCanBeRead() throws {
    let json = """
        {"version":"0.1.0","home":"/x","closed_lid_problem":"",
         "settings":{"keep_display_on":true,"closed_lid":false,"enabled":true,"wait_minutes":5,
         "low_battery_percent":20,"only_while_charging":false},"wait_remaining":null,"problem":null,"session_remaining":null,"held_back":"",
         "battery_percent":null,"timer":{"remaining":1,"length":60,"ends_at":1900000060},
         "leases":[{"name":"claude-s1","agent":"claude","title":"Claude Code","folder":"","pid":null,"idle_seconds":1,"live":true,
         "background_tasks":0,"turn_ended":false}],"installed":{"watchdog":true},
         "agents":[{"id":"codex","title":"Codex","found":true,"installed":true,"other_copy":false,"waiting":true,"unreadable":false,"file":"/x/hooks.json",
         "step":"Trust them.","step_command":"","tried":true}]}
        """
    let report = try Report.decode(Data(json.utf8))
    #expect(report.settings.keepDisplayOn && report.settings.waitMinutes == 5 && report.timer?.length == 60 && report.leases.count == 1)
}

@Test func closedLid() {
    #expect(!state().lidCovered && state(lid: true).lidCovered)
    let refused = state(agents: [agent()], lid: true, lidProblem: "refused")
    #expect(refused.title == "Awake only with the lid open")
    #expect(refused.warning)
}

@Test func sessionsOfOneAgentInOneProjectAreOneRow() {
    let rows = PanelState.rows([
        agent("a"), agent("b", of: "Codex", folder: "api-server"), agent("c", idle: 300), agent("d", folder: "docs"),
    ])
    #expect(rows.map(\.title) == ["web-shop", "api-server", "docs"])
    #expect(rows.map(\.detail) == ["Claude Code, 2 sessions", "Codex, active now", "Claude Code, active now"])
    #expect(PanelState.sentence([agent("a"), agent("b"), agent("c", of: "Codex")]) == "3 sessions of 2 agents are working")
}

@Test func turnedOff() {
    let off = PanelState(report(agents: [agent()], settings: .init(enabled: false)), now: now, calendar: utc)
    #expect(off.title == "Turned off" && off.look == .off && !off.enabled && off.ready)
    #expect(off.menuBarText.isEmpty)
}

@Test func whatTheBlueButtonOffers() {
    func state(_ agents: [Report.Setup], working: [Report.Agent] = []) -> PanelState {
        PanelState(report(agents: working, session: working.isEmpty ? -3 : 3000, known: agents), now: now, calendar: utc)
    }
    #expect(state([known()]).step == nil)
    let none = state([known(installed: false)])
    #expect(none.step == .setUp && none.title == "Not set up yet" && none.ready)
    let codex = state([known(), known("Codex", waiting: true)], working: [agent()])
    #expect(codex.step == .review && codex.detail == "Claude Code is working. Codex needs your OK.")
    let broken = state([known(installed: false, older: true), known("Codex", installed: false, unreadable: true)])
    #expect(broken.title == "Your agents are not connected" && broken.detail == "2 agents need your attention")
    #expect(broken.look == .warning && broken.step == .review)
}

@Test func theTimeAfterTheLastAgent() {
    let state = PanelState(report(wait: 290), now: now, calendar: utc)
    #expect(state.look == .awake && state.detail == "All agents are done. Sleeps in 5 min")
}

@Test func nextToTheIcon() {
    let both = report(agents: [agent("a"), agent("b")], left: 5040)
    let texts = Preferences.IconText.allCases.map { PanelState(both, now: now, calendar: utc, iconText: $0).menuBarText }
    #expect(texts == ["", "1:24", "2"])
    #expect(PanelState(report(session: nil), now: now, calendar: utc, iconText: .agents).menuBarText.isEmpty)
}
