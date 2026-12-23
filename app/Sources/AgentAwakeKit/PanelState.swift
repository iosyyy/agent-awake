import Foundation

/// Everything the panel and the menu bar show, worked out from one report. No views in here, so it can be tested.
public struct PanelState: Equatable, Sendable {
    public struct AgentRow: Equatable, Identifiable, Sendable {
        public var id: String
        public var title: String
        public var detail: String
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
    public var timerText: String?
    public var chip: Chip?
    public var agents: [AgentRow] = []
    public var lidCovered = false
    public var keepDisplayOn = false
    public var ready = false

    public init() {}

    public init(failure: String, detail: String, step: Step? = nil) {
        title = failure
        self.detail = detail
        self.step = step
        look = .warning
    }

    public static var notSetUp: PanelState {
        PanelState(failure: tr("Not set up yet"), detail: tr("Choose your agents to get started"), step: .setUp)
    }

    var warning: Bool { look == .warning }
    var awake: Bool { look == .awake }

    public init(
        _ report: Report, now: Date = Date(), calendar: Calendar = .current, iconText: Preferences.IconText = .timer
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
            return
        }
        let working = report.working
        agents = Self.rows(working)
        step = nothingSetUp ? .setUp : broken.isEmpty ? nil : .review

        var end = ""
        var left = ""
        if let timer = report.timer {
            left = Self.countdown(timer.endsAt - Int(now.timeIntervalSince1970))
            end = Self.clock(Date(timeIntervalSince1970: TimeInterval(timer.endsAt)), calendar)
            timerText = tr("%@ left. Press again to stop.", left)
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

    /// Several sessions of one agent in one project are one row: they would all have the same name.
    static func rows(_ working: [Report.Agent]) -> [AgentRow] {
        var order: [String] = []
        var groups: [String: [Report.Agent]] = [:]
        for agent in working {
            let key = "\(agent.agent)/\(agent.folder)"
            if groups[key] == nil { order.append(key) }
            groups[key, default: []].append(agent)
        }
        return order.map { key in
            let group = groups[key]!, first = group[0]
            let doing = group.count == 1 ? Self.doing(first) : tr("%ld sessions", group.count)
            return AgentRow(
                id: key,
                title: first.folder.isEmpty ? first.title : first.folder,
                detail: first.folder.isEmpty ? doing : tr("%@, %@", first.title, doing))
        }
    }

    private static func doing(_ agent: Report.Agent) -> String {
        if agent.backgroundTasks > 0 {
            return agent.backgroundTasks == 1 ? tr("1 background task") : tr("%ld background tasks", agent.backgroundTasks)
        }
        return agent.idleSeconds < 60 ? tr("active now") : tr("active %ld min ago", agent.idleSeconds / 60)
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
