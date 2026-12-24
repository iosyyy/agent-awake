import AppKit
import Foundation
import Testing

@testable import AgentAwakeKit

// `now` is Sunday, 17 March 2030, 17:46:40 UTC.
private let midnight = 1_900_000_000 - 17 * 3600 - 46 * 60 - 40

private func span(_ agent: String, _ from: Double, _ to: Double, goingOn: Bool = false) -> History.Span {
    .init(
        agent: agent, title: agent == "timer" ? "Timer" : agent, start: midnight + Int(from * 3600),
        end: midnight + Int(to * 3600), goingOn: goingOn)
}

private func state(
    _ report: Report = report(), _ spans: [History.Span] = [], _ sleeps: [History.Sleep] = []
) -> SettingsState {
    var history = History()
    (history.spans, history.sleeps) = (spans, sleeps)
    return SettingsState(report, history, now: now, calendar: utc)
}

@Test func theDayCountsOverlappingWorkOnce() {
    let day = state(
        report(known: [known(), known("Codex")]),
        [span("claude", -2, 1), span("codex", 9, 11), span("timer", 12, 12.5), span("claude", 10, 12)])
    #expect(day.lanes.map(\.id) == ["claude", "codex", "timer"])
    #expect(day.lanes.map(\.total) == ["3 h", "2 h", "30 min"])
    #expect(day.today == "4 h 30 min in all")
    #expect(day.lanes[0].bars[0] == .init(from: 0, to: 1.0 / 24))  // the part before midnight belongs to yesterday
    #expect(day.agents.map(\.today) == ["3 h", "2 h"])
    #expect(day.week == "4 h 30 min")  // the week began at that midnight
}

@Test func anEmptyDay() {
    let empty = state()
    #expect(empty.lanes.isEmpty && empty.today.isEmpty && empty.week.isEmpty && empty.sleeps == 0)
}

@Test func sleepsOfThisWeek() {
    let sleeps = [
        History.Sleep(start: midnight - 90000, end: midnight - 80000, cause: "idle"),
        History.Sleep(start: midnight + 3600, end: midnight + 3600 + 540, cause: "chosen"),
    ]
    let week = state(report(), [span("claude", 0, 3)], sleeps)
    #expect(week.sleeps == 1)
    #expect(week.lastSleep == "Sunday 01:00, for 9 min: you chose Sleep")
}

@Test func whatAnAgentIsDoing() {
    let cards = state(
        report(
            agents: [agent("a"), agent("b"), agent("c", of: "Codex"), agent("d", of: "Pi")],
            known: [
                known(), known("Codex"), known("Pi"), known("Cursor", installed: false), known("Kiro", installed: false, older: true),
                known("Qoder", waiting: true, command: "qoder trust"), known("Trae", found: false, installed: false),
                known("Grok Build", installed: false, unreadable: true), known("Hermes Agent", waiting: true),
            ]), [span("codex", 17.5, 17.77, goingOn: true)])
    #expect(cards.agents.map(\.status) == [
        "2 sessions working", "Working for 16 min", "1 session working", "Not set up", "An older setup is in the way",
        "Run qoder trust", "Its settings file cannot be read", "Skips the hooks until you trust them",
    ])
    #expect(cards.agents.filter(\.bad).count == 4 && cards.problems == 4)
    #expect(cards.agents[4].help == .replaceOlder && cards.agents[5].help == .copy(command: "qoder trust"))
    #expect(cards.agents.filter(\.on).map(\.title) == ["Claude Code", "Codex", "Pi", "Qoder", "Hermes Agent"])
    #expect(cards.others == ["Trae"])
    #expect(cards.agents[1].monogram == "Cx")
}

@Test func noAgentIsAProblemToo() {
    let none = state(report(known: [known(installed: false)]))
    #expect(none.nothingSetUp && none.problems == 1)
}

@Test func whatTheSettingsLeadTo() {
    func results(_ report: Report) -> [String] { state(report).outcomes.map(\.result) }
    #expect(results(report()) == ["Stays awake", "Sleeps", "Sleeps", "Sleeps"])
    let all = Report.Settings(waitMinutes: 15, lowBatteryPercent: 30, onlyWhileCharging: true)
    #expect(results(report(lid: true, settings: all)) == ["Stays awake", "Stays awake", "Sleeps", "Sleeps in 15 min"])
    #expect(state(report(settings: all)).outcomes[2].what == "You unplug the charger")
    #expect(results(report(lid: true, settings: .init(enabled: false, waitMinutes: 15))) == Array(repeating: "Sleeps", count: 4))
}

@Test func theToolsRecordCanBeRead() throws {
    let json = """
        {"spans":[{"agent":"claude","title":"Claude Code","start":1,"end":2,"going_on":true}],
         "sleeps":[{"start":1,"end":2,"cause":"lid"}]}
        """
    let history = try History.decode(Data(json.utf8))
    #expect(history.spans[0].goingOn && history.sleeps[0].cause == "lid")
}

@Test func whatIsWorthTelling() {
    let working = report(agents: [agent()])
    #expect(News.between(working, working).isEmpty)
    #expect(News.between(working, report()) == [.done(sleeps: true)])
    #expect(News.between(working, report(wait: 300)) == [.done(sleeps: false)])
    #expect(News.between(working, report(left: 600)) == [.done(sleeps: false)])
    #expect(News.between(working, report(settings: .init(enabled: false))).isEmpty)
    #expect(News.between(working, report(agents: [agent()], held: "heat")) == [.letSleep(because: "heat")])
    #expect(News.between(working, report(agents: [agent()], held: "unplugged")).isEmpty)  // the user asked for that
    #expect(News.between(working, report(agents: [agent()], known: [known(waiting: true)])) == [.silent(agent: "Claude Code")])
    #expect(News.between(working, report(agents: [agent()], known: [known(installed: false)])).count == 1)
}

@Test func newerVersions() {
    for (version, newer) in [("0.2.0", true), ("0.1.0", false), ("0.1", false), ("0.1.1", true), ("0.10.0", true), ("0.0.9", false)] {
        #expect(Updates.isNewer(version, than: "0.1.0") == newer, "\(version)")
    }
    #expect(!Updates.isNewer(nil, than: "0.1.0") && !Updates.isNewer("9.x", than: "0.1.0"))
}

@Test func whatGitHubAnswers() {
    func read(_ text: String, _ status: Int = 200) -> Updates.Answer { Updates.read(Data(text.utf8), status: status) }
    #expect(read(#"{"tag_name":"v0.2.0"}"#) == .newest("0.2.0"))
    #expect(read(#"{"message":"Not Found"}"#, 404) == .nonePublished)
    #expect(read("<html>", 200) == .noAnswer && read("", 403) == .noAnswer)
    #expect(read(#"{"tag_name":"nightly"}"#) == .noAnswer)
}

@Test func shortcuts() {
    #expect(Shortcut(keyCode: 0, flags: [], characters: "a") == nil)
    #expect(Shortcut(keyCode: 0, flags: .shift, characters: "A") == nil)
    let all = Shortcut(keyCode: 0, flags: [.command, .option, .control, .shift], characters: "a")
    #expect(all?.title == "⌃⌥⇧⌘A")
    #expect(Shortcut(keyCode: 49, flags: .option, characters: " ")?.title == "⌥Space")
}

@Test @MainActor func preferencesAreKept() throws {
    let name = "agent-awake-tests-\(UUID().uuidString)"
    let store = try #require(UserDefaults(suiteName: name))
    defer { store.removePersistentDomain(forName: name) }
    let first = Preferences(store)
    #expect(first.lidSound.isEmpty)  // no sound that nobody asked for
    #expect(first.iconText == .timer && !first.tellWhenDone && !first.checksDaily && first.panelShortcut == nil)
    first.iconText = .agents
    first.tellSilent = true
    first.panelShortcut = Shortcut(keyCode: 0, flags: .command, characters: "a")
    let second = Preferences(store)
    #expect(second.iconText == .agents && second.tellSilent && second.panelShortcut?.title == "⌘A")
    second.reset()
    #expect(Preferences(store).iconText == .timer && Preferences(store).panelShortcut == nil)
}

@Test func everyLookIsDrawnDifferently() {
    let images = Icon.Look.allCases.compactMap { Icon.image($0).tiffRepresentation }
    #expect(images.count == 5 && Set(images).count == 5)
}
