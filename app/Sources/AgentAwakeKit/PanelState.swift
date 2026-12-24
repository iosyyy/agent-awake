import Foundation

/// Everything the panel and the menu bar show, worked out from one report. No views in here, so it can be tested.
public struct PanelState: Equatable, Sendable {
    /// What a session, or everything together, is up to: gives the face and the colour.
    public enum Mood: Int, CaseIterable, Sendable { case wait, offline, work, background, done, rest, timer, low, off }

    public struct Session: Equatable, Identifiable, Sendable {
        public var id: String
        public var agent: String
        public var title: String
        public var name: String
        public var mood: Mood
        public var what: String
        public var seconds: Int
        public var pid: Int?
    }

    /// What the app noticed by itself; the tool does not know these.
    public struct Noticed: Equatable, Sendable {
        public var finished: [Report.Agent] = []
        public var offline: Set<String> = []  // agents whose service does not answer
        public var summary: Summary?
        public init(finished: [Report.Agent] = [], offline: Set<String> = [], summary: Summary? = nil) {
            (self.finished, self.offline, self.summary) = (finished, offline, summary)
        }
    }

    public struct TimerCard: Equatable, Sendable {
        public var left: String
        public var length: String
        public var share: Double  // of the whole time that is left, from 0 to 1
    }

    public enum Chip: CaseIterable, Sendable {
        case halfHour, hour, fourHours, until

        public var title: String {
            switch self {
            case .halfHour: return tr("%ld min", 30)
            case .hour: return tr("%ld h", 1)
            case .fourHours: return tr("%ld h", 4)
            case .until: return tr("Until…")
            }
        }

        /// What to pass to `agent-awake timer`; nil for tr("Until…"), which asks for a time first.
        public var length: String? {
            switch self {
            case .halfHour: return "30m"
            case .hour: return "1h"
            case .fourHours: return "4h"
            case .until: return nil
            }
        }
    }

    /// The one thing to do about a problem: the blue button of the panel.
    public enum Step: Equatable, Sendable {
        case setUp, review, updateTool

        public var title: String {
            switch self {
            case .setUp: return tr("Set Up Agents…")
            case .review: return tr("Review Agents…")
            case .updateTool: return tr("Update the Tool")
            }
        }
    }

    public var title = tr("Checking…")
    public var detail = ""
    public var look = Icon.Look.sleep
    public var enabled = true
    public var step: Step?
    public var menuBarText = ""
    public var chip: Chip?
    // The panel's own words, shorter than `title` and `detail`.
    public var mood = Mood.rest
    public var headline = tr("Checking…")
    public var note = ""
    public var timer: TimerCard?
    public var sessions: [Session] = []
    public var summary: Summary?
    public var lidCovered = false
    public var keepDisplayOn = false
    public var ready = false

    public init() {}

    public init(failure: String, detail: String, step: Step? = nil) {
        (title, headline) = (failure, failure)
        (self.detail, note) = (detail, detail)
        self.step = step
        (look, mood) = (.warning, .low)
    }

    public static var notSetUp: PanelState {
        PanelState(failure: tr("Not set up yet"), detail: tr("Choose your agents to get started"), step: .setUp)
    }

    var warning: Bool { look == .warning }
    var awake: Bool { look == .awake }
    /// What the menu bar shows.
    public var icon: Icon.Look { mood == .wait ? .waiting : mood == .offline ? .warning : look }

    public init(
        _ report: Report, _ noticed: Noticed = Noticed(), now: Date = Date(), calendar: Calendar = .current,
        iconText: Preferences.IconText = .timer
    ) {
        let broken = report.agents.filter(\.needsAttention)
        let nothingSetUp = broken.isEmpty && !report.agents.contains(where: \.installed)
        if report.installed["watchdog"] == false {
            self = .notSetUp
            return
        }
        ready = true
        enabled = report.settings.enabled
        lidCovered = report.settings.closedLid
        keepDisplayOn = report.settings.keepDisplayOn
        guard enabled else {
            (title, detail, look) = (tr("Turned off"), tr("Agents do not keep your Mac awake"), .off)
            (headline, note, mood) = (title, tr("Your Mac sleeps as usual"), .off)
            return
        }
        let working = report.working
        step = nothingSetUp ? .setUp : broken.isEmpty ? nil : .review

        var end = ""
        var left = ""
        if let timer = report.timer {
            left = Self.countdown(timer.endsAt - Int(now.timeIntervalSince1970))
            end = Self.clock(Date(timeIntervalSince1970: TimeInterval(timer.endsAt)), calendar)
            self.timer = TimerCard(
                left: left, length: Self.length(timer.length),
                share: min(1, max(0, (Double(timer.endsAt) - now.timeIntervalSince1970) / Double(max(1, timer.length)))))
            chip = [1800: .halfHour, 3600: .hour, 14400: .fourHours][timer.length] ?? .until
        }

        if let problem = report.problem {
            warn(tr("Cannot keep your Mac awake"), problem)
        } else if !report.heldBack.isEmpty {
            switch report.heldBack {
            case "battery":
                warn(
                    tr("Stopped: battery at %ld%%", report.batteryPercent ?? report.settings.lowBatteryPercent),
                    tr("Connect the charger to continue"))
            case "unplugged":
                (title, detail) = (tr("Your Mac can sleep"), tr("Agents count only while it is charging"))
            default: warn(tr("Stopped: too hot"), tr("Continues when your Mac has cooled down"))
            }
        } else if working.isEmpty && report.timer == nil && report.waitRemaining == nil {
            if nothingSetUp {
                warn(Self.notSetUp.title, Self.notSetUp.detail)
            } else if !broken.isEmpty, !report.agents.contains(where: { $0.installed && !$0.needsAttention }) {
                warn(
                    tr("Your agents are not connected"),
                    broken.count == 1
                        ? tr("1 agent needs your attention") : tr("%ld agents need your attention", broken.count))
            } else {
                (title, detail) = (tr("Your Mac can sleep"), tr("No agent is working"))
            }
        } else if report.sessionRemaining ?? 0 <= 0 {
            warn(tr("Your Mac may sleep"), tr("Nothing keeps it awake right now"))
        } else {
            (title, look) = (tr("Staying awake"), .awake)
            if !working.isEmpty {
                detail = Self.sentence(working)
                if report.timer != nil { detail = tr("%@, and until %@", detail, end) }
            } else if report.timer != nil {
                detail = tr("%@ left", left)
            } else {
                detail = tr("All agents are done. Sleeps in %@", Self.length(report.waitRemaining ?? 0))
            }
            if !report.closedLidProblem.isEmpty {
                warn(tr("Awake only with the lid open"), tr("macOS refused the closed-lid switch"))
            } else if let waiting = report.agents.first(where: { $0.installed && $0.waiting }) {
                detail = tr("%@. %@ needs your OK.", detail, waiting.title)
            }
        }
        sessions = Self.sessions(working, noticed, awake: report.sessionRemaining ?? 0 > 0)
        summary = noticed.summary
        speak(report, end)
        switch iconText {
        case .nothing: break
        case .timer: menuBarText = left
        case .agents: menuBarText = working.isEmpty ? "" : "\(working.count)"
        }
    }

    private mutating func warn(_ title: String, _ detail: String) {
        (self.title, self.detail, look) = (title, detail, .warning)
    }

    static func sentence(_ working: [Report.Agent]) -> String {
        let kinds = Set(working.map(\.agent)).count
        if working.count == 1 { return tr("%@ is working", working[0].title) }
        return kinds == 1
            ? tr("%ld sessions of %@ are working", working.count, working[0].title)
            : tr("%ld sessions of %ld agents are working", working.count, kinds)
    }

    /// The head of the panel. It says first what needs the user.
    private mutating func speak(_ report: Report, _ end: String) {
        (headline, note, mood) = (title, detail, warning ? .low : .rest)
        if report.heldBack == "battery" {
            headline = tr("Battery at %ld%%", report.batteryPercent ?? report.settings.lowBatteryPercent)
        }
        guard awake else { return }
        let waiting = sessions.filter { $0.mood == .wait }.count
        let busy = sessions.filter { $0.mood != .done }.count
        if waiting > 0 {
            headline = tr("%ld waiting for you", waiting)
            note = busy > waiting ? tr("%ld more working", busy - waiting) : tr("Your Mac stays awake")
            mood = .wait
        } else if sessions.contains(where: { $0.mood == .offline }) {
            (headline, note) = (tr("No connection"), tr("Check the network or the proxy"))
            mood = .offline
        } else if busy > 0 {
            (headline, note, mood) = (tr("%ld working", busy), tr("Your Mac stays awake"), .work)
        } else if report.timer != nil {
            (headline, note, mood) = (tr("Awake until %@", end), tr("No agent is working"), .timer)
        } else {
            headline = tr("All agents are done")
            (note, mood) = (tr("Sleeps in %@", Self.length(report.waitRemaining ?? 0)), .done)
        }
        if let agent = report.agents.first(where: { $0.installed && $0.waiting }) {
            note = tr("%@ needs your OK", agent.title)
        }
    }

    /// Those that need the user come first; among those, the one that has waited longest.
    static func sessions(_ working: [Report.Agent], _ noticed: Noticed, awake: Bool) -> [Session] {
        func session(_ agent: Report.Agent, _ mood: Mood, _ what: String) -> Session {
            Session(
                id: agent.name, agent: agent.agent, title: agent.title,
                name: agent.folder.isEmpty ? agent.title : agent.folder, mood: mood, what: what,
                seconds: mood == .wait ? agent.waitingSeconds : agent.workingSeconds, pid: agent.pid)
        }
        let now = working.map { agent in
            if !agent.waiting.isEmpty { return session(agent, .wait, waitsFor(agent)) }
            if !awake { return session(agent, .rest, tr("the Mac may sleep")) }
            if noticed.offline.contains(agent.agent) { return session(agent, .offline, tr("no answer")) }
            return session(agent, agent.turnEnded ? .background : .work, doing(agent))
        }
        let names = Set(working.map(\.name))
        let done = noticed.finished.filter { !names.contains($0.name) }.map { session($0, .done, tr("done")) }
        return (now + done).sorted { ($0.mood.rawValue, -$0.seconds, $0.id) < ($1.mood.rawValue, -$1.seconds, $1.id) }
    }

    private static func waitsFor(_ agent: Report.Agent) -> String {
        if agent.waiting == "answer" { return tr("asked you something") }
        switch agent.doing {
        case "command": return tr("approve a command")
        case "edit": return tr("approve an edit")
        default: return tr("needs your OK")
        }
    }

    private static func doing(_ agent: Report.Agent) -> String {
        if agent.turnEnded && agent.backgroundTasks > 0 {
            return agent.backgroundTasks == 1 ? tr("1 background task") : tr("%ld background tasks", agent.backgroundTasks)
        }
        switch agent.doing {
        case "command": return tr("running a command")
        case "edit": return tr("changing files")
        case "read": return tr("reading files")
        case "search": return tr("searching")
        case "think": return tr("thinking")
        default: return agent.idleSeconds < 60 ? tr("active now") : tr("active %ld min ago", agent.idleSeconds / 60)
        }
    }

    /// Hours and minutes, rounded up: 1:00 until the last hour has begun.
    static func countdown(_ seconds: Int) -> String {
        let minutes = (max(0, seconds) + 59) / 60
        return String(format: "%d:%02d", minutes / 60, minutes % 60)
    }

    static func length(_ seconds: Int) -> String {
        let minutes = (seconds + 59) / 60
        if minutes < 60 { return tr("%ld min", minutes) }
        return minutes % 60 == 0 ? tr("%ld h", minutes / 60) : tr("%ld h %ld min", minutes / 60, minutes % 60)
    }

    public static func clock(_ date: Date, _ calendar: Calendar = .current) -> String {
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
    }
}
