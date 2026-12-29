// swift run Snapshots <folder> [language, such as zh-Hans]: draws the panel, the settings and the setup window in every state, light and dark, to PNG files.
import AgentAwakeKit
import AppKit
import SwiftUI

let now = Date(timeIntervalSince1970: 1_900_000_000)
let timer = #"{"remaining":5040,"length":9000,"ends_at":1900005040}"#
func lease(
    _ id: String, _ agent: String, _ folder: String, _ minutes: Int, doing: String = "", waiting: String = "", asked: Int = 0,
    tasks: Int = 0
) -> String {
    let title = ["claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"][agent]!
    return """
        {"name":"\(id)","agent":"\(agent)","title":"\(title)","folder":"\(folder)","idle_seconds":3,"live":true,"pid":1,
         "background_tasks":\(tasks),"turn_ended":\(tasks > 0),"working_seconds":\(minutes * 60),"waiting":"\(waiting)",
         "waiting_seconds":\(asked * 60),"doing":"\(doing)"}
        """
}
let first = lease("a", "claude", "web-shop", 48, doing: "command")
let second = lease("b", "codex", "docs-site", 12, doing: "edit")
let third = lease("c", "claude", "customer-portal-migration-2026", 65, tasks: 1)
let asking = lease("a", "claude", "web-shop", 48, doing: "command", waiting: "approval", asked: 3)
let agents = [first, second, third].joined(separator: ",")
let working = [first, lease("d", "claude", "web-shop", 5, doing: "think"), lease("c", "codex", "api-server", 9, doing: "read")]
    .joined(separator: ",")
/// Dozens of sessions, a few of which wait.
func crowd(_ count: Int) -> String {
    let folders = ["web-shop", "docs-site", "api-server", "customer-portal-migration-2026", "mobile-app", "infra", "data-jobs"]
    let work = ["command", "edit", "search", "think"], kinds = ["codex", "claude", "claude", "gemini"]
    return (0..<count).map { index in
        let waits = count > 12 ? [2, 9, 17, 23, 30].contains(index) : [1, 6].contains(index)
        return lease(
            "s\(index)", waits ? "claude" : kinds[index % 4], folders[(index * index + index / 3) % 7], index * 7 % 55 + 2,
            doing: work[index % 4], waiting: waits ? (index % 2 == 0 ? "answer" : "approval") : "", asked: index % 9 + 1)
    }
    .joined(separator: ",")
}

let claude = #"{"id":"claude","title":"Claude Code","found":true,"installed":true,"other_copy":false,"waiting":false,"unreadable":false,"file":"","step":"","step_command":""}"#
let codex = claude.replacingOccurrences(of: "claude", with: "codex").replacingOccurrences(of: "Claude Code", with: "Codex")
func offered(_ title: String, found: Bool = true) -> String {
    claude.replacingOccurrences(of: "claude", with: title.lowercased()).replacingOccurrences(of: "Claude Code", with: title)
        .replacingOccurrences(of: #""installed":true"#, with: #""installed":false"#)
        .replacingOccurrences(of: #""found":true"#, with: #""found":\#(found)"#)
}
let others = [
    "Antigravity", "CodeBuddy", "CodeWhale", "Copilot CLI", "Cursor", "DeepSeek Harness", "Grok Build", "Hermes Agent",
    "Kimi Code", "Kiro", "MiMo Code", "MiniMax Code", "OMP", "OpenClaw", "Pi", "Qoder", "QoderWork", "Qwen Code",
    "QwenWork", "Reasonix", "Trae", "WorkBuddy", "ZCode",
].map { offered($0, found: false) }

func report(
    agents: String = "", timer: String = "null", held: String = "", session: Int? = 3000, lid: Bool = false, refused: String = "",
    known: String = "\(claude),\(codex)", enabled: Bool = true, lidGuard: String = "no"
) -> Report {
    let json = """
        {"version":"0.1.0","problem":null,"session_remaining":\(session.map(String.init) ?? "null"),"closed_lid_problem":"\(refused)","lid_guard":"\(lidGuard)",
         "settings":{"enabled":\(enabled),"keep_display_on":false,"closed_lid":\(lid),"wait_minutes":0,"low_battery_percent":10,"only_while_charging":false},
         "wait_remaining":null,"held_back":"\(held)","battery_percent":10,"timer":\(timer),"leases":[\(agents)],"installed":{"watchdog":true},"agents":[\(known)]}
        """
    return try! Report.decode(Data(json.utf8))
}

let preferences = MainActor.assumeIsolated { Preferences(UserDefaults(suiteName: "agent-awake-snapshots")!) }
let language = MainActor.assumeIsolated {
    let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let language = Language(
        folder: app.appendingPathComponent("Languages"), store: UserDefaults(suiteName: "agent-awake-snapshots")!,
        domain: nil, ofTheMac: { ["en"] })
    language.choose(CommandLine.arguments.dropFirst(2).first)
    return language
}

@MainActor func draw(_ name: String, _ state: PanelState, dark: Bool, choosing: Date? = nil, filter: PanelState.Mood? = nil, into folder: URL) throws {
    let model = Model(fixed: state, choosingTime: choosing, preferences: preferences, language: language)
    try draw(name, PanelView(model: model, filter: filter).modifier(PanelGlass(.plain)), dark: dark, into: folder)
}

/// The pages of the settings window, with the same made-up day as in the design.
@MainActor func drawSettings(dark: Bool, into folder: URL) throws {
    var utc = Calendar(identifier: .gregorian)
    utc.timeZone = TimeZone(identifier: "UTC")!
    let midnight = Int(utc.startOfDay(for: now).timeIntervalSince1970)
    func span(_ agent: String, _ title: String, _ from: Double, _ hours: Double, _ goingOn: Bool = false) -> String {
        let start = midnight + Int(from * 3600)
        return #"{"agent":"\#(agent)","title":"\#(title)","start":\#(start),"end":\#(start + Int(hours * 3600)),"going_on":\#(goingOn)}"#
    }
    var spans: [String] = []
    spans.append(span("claude", "Claude Code", 8.9, 2.2))
    spans.append(span("claude", "Claude Code", 13.3, 1.1))
    spans.append(span("claude", "Claude Code", 14.7, 1.87))
    spans.append(span("codex", "Codex", 10.2, 0.8))
    spans.append(span("codex", "Codex", 15.95, 0.62, true))
    spans.append(span("timer", "Timer", 12.1, 1))
    let slept = #"{"start":\#(midnight + 1000),"end":\#(midnight + 1540),"cause":"chosen"}"#
    let record = #"{"spans":["# + spans.joined(separator: ",") + #"],"sleeps":["# + slept + "]}"
    let history = try History.decode(Data(record.utf8))
    let time = Date(timeIntervalSince1970: TimeInterval(midnight) + 16.6 * 3600)
    let gemini = offered("Gemini CLI"), open = offered("OpenCode")
    let known = ([claude, codex, gemini, open] + others).joined(separator: ",")
    let waiting = codex.replacingOccurrences(of: #""waiting":false"#, with: #""waiting":true"#)
    let older = offered("Claude Code").replacingOccurrences(of: #""other_copy":false"#, with: #""other_copy":true"#)
    let unreadable = offered("Codex").replacingOccurrences(of: #""unreadable":false"#, with: #""unreadable":true"#)
    let one = first
    func list(_ first: String...) -> String { (first + [gemini, open] + others).joined(separator: ",") }
    var states: [(String, Report, History)] = []
    states.append(("work", report(agents: working, known: known), history))
    states.append(("idle", report(session: nil, known: known), History()))
    states.append(("wait", report(agents: one, known: list(claude, waiting)), history))
    states.append(("none", report(session: nil, known: list(offered("Claude Code"), offered("Codex"))), History()))
    states.append(("err", report(session: nil, known: list(older, unreadable)), History()))
    states.append(("off", report(agents: working, session: nil, known: known, enabled: false), history))
    for (name, report, history) in states {
        for page in Model.Page.allCases where name == "work" || page == .overview || page == .agents {
            let model = Model(
                fixed: PanelState(report, now: time, calendar: utc), report: report, history: history, preferences: preferences, language: language)
            model.page = page
            try draw("settings-\(name)-\(page.rawValue)", SettingsView(model: model, now: time, calendar: utc), dark: dark, into: folder)
        }
    }
    for permission in ["no", "yes"] {
        let report = report(agents: working, lid: true, known: known, lidGuard: permission)
        let model = Model(
            fixed: PanelState(report, now: time, calendar: utc), report: report, history: history, preferences: preferences, language: language)
        model.page = .awake
        try draw("settings-guard-\(permission)", SettingsView(model: model, now: time, calendar: utc), dark: dark, into: folder)
    }
    preferences.newestVersion = "0.2.0"
    let report = report(agents: working, known: known)
    let model = Model(fixed: PanelState(report, now: time, calendar: utc), report: report, preferences: preferences, language: language)
    model.page = .updates
    try draw("settings-new-updates", SettingsView(model: model, now: time, calendar: utc), dark: dark, into: folder)
    try draw("new-version", PanelView(model: model).modifier(PanelGlass(.plain)), dark: dark, into: folder)
    preferences.newestVersion = nil
}

@MainActor func draw(_ name: String, _ content: some View, dark: Bool, into folder: URL) throws {
    let view = NSHostingView(rootView: content)
    let window = NSWindow(contentRect: .zero, styleMask: .borderless, backing: .buffered, defer: false)
    window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
    window.isOpaque = false
    window.backgroundColor = .clear
    window.contentView = view
    window.setContentSize(view.fittingSize)
    view.layoutSubtreeIfNeeded()
    RunLoop.main.run(until: Date().addingTimeInterval(0.2))
    let bitmap = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: Int(view.bounds.width) * 2, pixelsHigh: Int(view.bounds.height) * 2,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)!
    bitmap.size = view.bounds.size
    view.cacheDisplay(in: view.bounds, to: bitmap)
    try bitmap.representation(using: .png, properties: [:])!
        .write(to: folder.appendingPathComponent("\(name)-\(dark ? "dark" : "light").png"))
    print("\(name): \(Int(view.bounds.width))x\(Int(view.bounds.height))")
}

@MainActor func drawAll() throws {
    let folder = URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? "snapshots")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    NSApplication.shared.setActivationPolicy(.prohibited)
    var utc = Calendar(identifier: .gregorian)
    utc.timeZone = TimeZone(identifier: "UTC")!
    for dark in [false, true] {
        func state(_ report: Report, _ noticed: PanelState.Noticed = .init()) -> PanelState {
            PanelState(report, noticed, now: now, calendar: utc)
        }
        let finished = report(agents: [first, lease("e", "gemini", "api-server", 20)].joined(separator: ",")).leases
        try draw("wait", state(report(agents: [asking, second, third].joined(separator: ","))), dark: dark, into: folder)
        try draw("offline", state(report(agents: [first, second].joined(separator: ",")), .init(offline: ["claude"])), dark: dark, into: folder)
        try draw(
            "back",
            state(
                report(agents: second, lid: true),
                .init(finished: finished, summary: Summary(away: 4320, done: 2, working: 1, slept: 0, battery: 14))),
            dark: dark, into: folder)
        for count in [8, 32, 60] { try draw("crowd-\(count)", state(report(agents: crowd(count))), dark: dark, into: folder) }
        try draw("crowd-filter", state(report(agents: crowd(32))), dark: dark, filter: .work, into: folder)
        try draw("idle", state(report(session: nil)), dark: dark, into: folder)
        try draw("agents", state(report(agents: agents)), dark: dark, into: folder)
        try draw("timer", state(report(timer: timer)), dark: dark, into: folder)
        try draw("both", state(report(agents: agents, timer: timer)), dark: dark, into: folder)
        try draw("low", state(report(agents: agents, held: "battery", session: nil)), dark: dark, into: folder)
        try draw("lid", state(report(agents: agents, lid: true)), dark: dark, into: folder)
        try draw("refused", state(report(agents: agents, lid: true, refused: "x")), dark: dark, into: folder)
        try draw("until", state(report(agents: agents)), dark: dark, choosing: now, into: folder)
        try draw("merged", state(report(agents: working)), dark: dark, into: folder)
        try draw("off", state(report(agents: agents, session: nil, enabled: false)), dark: dark, into: folder)
        try draw("nothing", state(report(session: nil, known: offered("Codex"))), dark: dark, into: folder)
        try drawSettings(dark: dark, into: folder)
        try drawSetup(dark: dark, into: folder)
    }
}

/// The setup window; `found` is how many of the agents are on the pretend Mac.
@MainActor func drawSetup(dark: Bool, into folder: URL) throws {
    func setup(_ id: String, _ title: String, found: Bool = true, waiting: Bool = false, _ step: String = "", _ command: String = "") -> String {
        """
        {"id":"\(id)","title":"\(title)","found":\(found),"installed":false,"other_copy":false,"waiting":\(waiting),
         "unreadable":false,"file":"","step":"\(step)","step_command":"\(command)"}
        """
    }
    func state(_ agents: [String], then change: (inout SetupState, Report) -> Void = { _, _ in }) throws -> SetupState {
        let known = report(known: agents.joined(separator: ","))
        var state = SetupState(known)
        change(&state, known)
        return state
    }
    func page(_ name: String, _ state: SetupState) throws {
        try draw("setup-\(name)", SetupView(model: SetupModel(fixed: state)).modifier(WindowBackground()), dark: dark, into: folder)
    }
    let trust = "Codex skips new or changed hooks until you trust them. Open Settings, then Hooks."
    let two = [setup("claude", "Claude Code"), setup("codex", "Codex", waiting: true, trust)]
    let more = ["Cursor", "Gemini CLI", "GitHub Copilot CLI"].map { setup($0, $0) }
    let missing = ["Kimi Code", "Qwen Code", "Qoder", "Pi"].map { setup($0, $0, found: false) }
    try page("choose", state(two))
    try page("many", state(two + more + missing))
    try page("older", state(two) { state, _ in state.step = .olderSetup })
    try page("codex", state(two) { $0.proceed($1) })
    let enable = "Hermes loads a plugin once you enable it. Run this in Terminal:"
    try page("command", state([setup("hermes", "Hermes Agent", waiting: true, enable, "hermes plugins enable agent-awake")]) { $0.proceed($1) })
    try page("done", state([setup("claude", "Claude Code")]) { $0.proceed($1) })
}

try MainActor.assumeIsolated { try drawAll() }
