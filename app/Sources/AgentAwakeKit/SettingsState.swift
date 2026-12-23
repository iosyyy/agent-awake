import Foundation

/// Everything the settings window shows apart from the switches themselves. No views in here, so it can be tested.
public struct SettingsState: Equatable {
    public struct AgentCard: Equatable, Identifiable {
        public enum Help: Equatable {
            case replaceOlder, openCodex, copy(command: String), showFile(path: String)
        }

        public var id: String
        public var title: String
        public var monogram: String
        public var status: String
        public var today: String
        public var live: Bool
        public var bad: Bool
        public var on: Bool
        public var help: Help?
    }

    public struct Lane: Equatable, Identifiable {
        public struct Bar: Equatable {
            public var from: Double  // 0 is midnight, 1 the next one
            public var to: Double
        }

        public var id: String
        public var title: String
        public var bars: [Bar]
        public var total: String
        public var color: Int
    }

    public struct Outcome: Equatable {
        public var what: String
        public var result: String
        public var awake: Bool
        public var lidShut: Bool
    }

    public var agents: [AgentCard] = []
    public var others: [String] = []
    public var problems = 0
    public var lanes: [Lane] = []
    public var today = ""
    public var week = ""
    public var sleeps = 0
    public var lastSleep = ""
    public var outcomes: [Outcome] = []
    public var nothingSetUp = false
    public var connected = false  // at least one agent reports

    public init() {}

    public init(_ report: Report, _ history: History, now: Date = Date(), calendar: Calendar = .current) {
        let day = calendar.startOfDay(for: now)
        let tomorrow = calendar.date(byAdding: .day, value: 1, to: day) ?? day.addingTimeInterval(86400)
        let todays = history.spans.compactMap { Self.cut($0, day, tomorrow) }

        let known = report.agents.filter { $0.found || $0.installed || $0.needsAttention }
        others = report.agents.filter { agent in !known.contains { $0.id == agent.id } }.map(\.title)
        agents = known.map { agent in
            Self.card(
                agent, report.working.filter { $0.agent == agent.id }, history.spans,
                Self.total(todays.filter { $0.agent == agent.id }), now)
        }
        let bad = known.filter(\.needsAttention).count
        nothingSetUp = bad == 0 && !report.agents.contains(where: \.installed)
        connected = report.agents.contains { $0.installed && !$0.needsAttention }
        problems = nothingSetUp ? 1 : bad

        var order: [String] = []
        for span in todays where !order.contains(span.agent) { order.append(span.agent) }
        order = report.agents.map(\.id).filter(order.contains) + order.filter { $0 == "timer" }
        let length = tomorrow.timeIntervalSince(day)
        lanes = order.enumerated().map { index, id in
            let spans = todays.filter { $0.agent == id }
            return Lane(
                id: id, title: spans[0].title,
                bars: spans.map {
                    let from = Double($0.start) - day.timeIntervalSince1970
                    return Lane.Bar(from: from / length, to: (Double($0.end) - day.timeIntervalSince1970) / length)
                }, total: Self.time(Self.total(spans)), color: id == "timer" ? 2 : index % 2)
        }
        today = lanes.isEmpty ? "" : Self.time(Self.total(todays)) + " in all"

        let monday = calendar.dateInterval(of: .weekOfYear, for: now)?.start ?? day
        let weeks = Self.total(history.spans.compactMap { Self.cut($0, monday, tomorrow) })
        week = weeks == 0 ? "" : Self.time(weeks)
        let slept = history.sleeps.filter { Double($0.end) > monday.timeIntervalSince1970 }
        sleeps = slept.count
        if let last = slept.last {
            let start = Date(timeIntervalSince1970: TimeInterval(last.start))
            let name = Self.weekdays[calendar.component(.weekday, from: start) - 1]
            lastSleep =
                "\(name) \(PanelState.clock(start, calendar)), for \(PanelState.length(last.end - last.start))"
                + Self.reason(last.cause)
        }
        outcomes = Self.outcomes(report)
    }

    private static func card(
        _ agent: Report.Setup, _ working: [Report.Agent], _ spans: [History.Span], _ seconds: Int, _ now: Date
    ) -> AgentCard {
        var card = AgentCard(
            id: agent.id, title: agent.title, monogram: monogram(agent.title), status: "Ready",
            today: seconds == 0 ? "" : time(seconds), live: !working.isEmpty, bad: agent.needsAttention,
            on: agent.installed)
        if agent.otherCopy {
            (card.status, card.help) = ("An older setup is in the way", .replaceOlder)
        } else if agent.unreadable {
            (card.status, card.help) = ("Its settings file cannot be read", .showFile(path: agent.file))
        } else if !agent.installed {
            card.status = "Not set up"
        } else if agent.waiting {
            if agent.stepCommand.isEmpty {
                (card.status, card.help) = ("Skips the hooks until you trust them", .openCodex)
            } else {
                (card.status, card.help) = ("Run \(agent.stepCommand)", .copy(command: agent.stepCommand))
            }
        } else if working.count > 1 {
            card.status = "\(working.count) sessions working"
        } else if working.count == 1 {
            let since = spans.last { $0.agent == agent.id && $0.goingOn }?.start
            let minutes = since.map { (Int(now.timeIntervalSince1970) - $0) / 60 } ?? 0
            card.status = minutes < 1 ? "1 session working" : "Working for \(time(minutes * 60))"
        }
        return card
    }

    static func monogram(_ title: String) -> String {
        let special = ["Codex": "Cx", "OpenCode": "Oc"]
        return special[title] ?? String(title.prefix(2))
    }

    /// Not the calendar's own names: those follow the language of the Mac, and the rest of the window is English.
    private static let weekdays = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

    private static func reason(_ cause: String) -> String {
        switch cause {
        case "lid": return ": the lid was closed"
        case "chosen": return ": you chose Sleep"
        case "idle": return ": nothing kept it awake"
        case "battery": return ": the battery was almost empty"
        default: return ""
        }
    }

    private static func outcomes(_ report: Report) -> [Outcome] {
        let settings = report.settings, on = settings.enabled
        let wait = on ? settings.waitMinutes : 0
        let lid = on && settings.closedLid
        return [
            Outcome(what: "You walk away", result: on ? "Stays awake" : "Sleeps", awake: on, lidShut: false),
            Outcome(
                what: "Lid closed, no display attached", result: lid ? "Stays awake" : "Sleeps", awake: lid,
                lidShut: true),
            Outcome(
                what: on && settings.onlyWhileCharging
                    ? "You unplug the charger" : "Battery falls to \(settings.lowBatteryPercent)%",
                result: "Sleeps", awake: false, lidShut: false),
            Outcome(
                what: "The last agent is done", result: wait > 0 ? "Sleeps in \(wait) min" : "Sleeps",
                awake: wait > 0, lidShut: false),
        ]
    }

    private static func cut(_ span: History.Span, _ from: Date, _ to: Date) -> History.Span? {
        var span = span
        span.start = max(span.start, Int(from.timeIntervalSince1970))
        span.end = min(span.end, Int(to.timeIntervalSince1970))
        return span.end > span.start ? span : nil
    }

    /// Seconds covered by at least one of the spans.
    static func total(_ spans: [History.Span]) -> Int {
        var sum = 0
        var covered = Int.min
        for span in spans.sorted(by: { $0.start < $1.start }) where span.end > covered {
            sum += span.end - max(span.start, covered)
            covered = span.end
        }
        return sum
    }

    static func time(_ seconds: Int) -> String {
        let minutes = seconds / 60
        if minutes < 1 { return "under 1 min" }
        if minutes < 60 { return "\(minutes) min" }
        return minutes % 60 == 0 ? "\(minutes / 60) h" : "\(minutes / 60) h \(minutes % 60) min"
    }
}
