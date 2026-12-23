import Foundation

/// The setup window, worked out from one report. No views in here, so it can be tested.
public struct SetupState: Equatable {
    public struct Row: Equatable, Identifiable {
        public var id: String
        public var title: String
        public var found: Bool
        public var installed: Bool
        public var chosen: Bool
    }

    public enum Step: Equatable {
        case choose
        case olderSetup
        case oneStep(id: String, title: String, text: String, command: String)
        case done
    }

    public static let prompt =
        "Install agent-awake on this Mac: read "
        + "https://raw.githubusercontent.com/iosyyy/agent-awake/main/docs/install-with-an-agent.md and follow it."

    public var step = Step.choose
    public var rows: [Row] = []
    public var working = false
    /// Another agent waits too, so this step can be left for later.
    public private(set) var moreSteps = false
    private var older: Set<String> = []
    private var postponed: Set<String> = []

    public init() {}

    /// The agents on this Mac come first, switched on. On a later visit the switches show what is installed.
    public init(_ report: Report) {
        let again = report.agents.contains(where: \.installed)
        let all = report.agents.map { agent in
            Row(
                id: agent.id, title: agent.title, found: agent.found || agent.installed, installed: agent.installed,
                chosen: again ? agent.installed : agent.found)
        }
        rows = all.filter(\.found) + all.filter { !$0.found }
        older = Set(report.agents.filter(\.otherCopy).map(\.id))
    }

    public var chosen: [String] { rows.filter(\.chosen).map(\.id) }
    public var removed: [String] { rows.filter { $0.installed && !$0.chosen }.map(\.id) }
    public var canInstall: Bool { !working && !(chosen.isEmpty && removed.isEmpty) }
    public var olderIsInTheWay: Bool { !older.isDisjoint(with: chosen) }

    public mutating func choose(_ id: String, _ on: Bool) {
        if let index = rows.firstIndex(where: { $0.id == id }) { rows[index].chosen = on }
    }

    /// After the install: the next agent that waits for the user, or the end.
    public mutating func proceed(_ report: Report) {
        let open = report.agents.filter { chosen.contains($0.id) && $0.waiting && !postponed.contains($0.id) }
        moreSteps = open.count > 1
        guard let next = open.first else {
            step = .done
            return
        }
        step = .oneStep(id: next.id, title: next.title, text: next.step, command: next.stepCommand)
    }

    public mutating func postpone() {
        if case .oneStep(let id, _, _, _) = step { postponed.insert(id) }
    }

    /// Which of the three dots is lit.
    public var dot: Int {
        switch step {
        case .choose, .olderSetup: return 0
        case .oneStep: return 1
        case .done: return 2
        }
    }
}
