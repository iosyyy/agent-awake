import Foundation

/// What `agent-awake status --json` prints. The command line tool decides; the app only shows.
public struct Report: Decodable, Equatable, Sendable {
    public struct Agent: Decodable, Equatable, Sendable {
        public var name: String
        public var agent: String
        public var title: String
        public var folder: String
        public var idleSeconds: Int
        public var live: Bool
        public var backgroundTasks: Int
        public var turnEnded = false
        public var pid: Int?
        public var workingSeconds = 0
        public var waiting = ""  // "approval" or "answer" while it waits for the user
        public var waitingSeconds = 0
        public var doing = ""  // the kind of work, such as "command"; empty when not known
    }

    /// One agent the tool knows, for the setup window and the settings.
    public struct Setup: Decodable, Equatable, Sendable {
        public var id: String
        public var title: String
        public var found: Bool
        public var installed: Bool
        public var otherCopy: Bool
        public var waiting: Bool
        public var unreadable: Bool
        public var file: String
        public var step: String
        public var stepCommand: String

        /// There is something only the user can put right.
        public var needsAttention: Bool { otherCopy || (installed && waiting) || (unreadable && found) }
    }

    public struct Timer: Decodable, Equatable, Sendable {
        public var length: Int
        public var endsAt: Int
    }

    public struct Settings: Decodable, Equatable, Sendable {
        public var enabled = true
        public var keepDisplayOn = false
        public var closedLid = false
        public var waitMinutes = 0
        public var lowBatteryPercent = 10
        public var onlyWhileCharging = false
    }

    public var version: String
    public var problem: String?
    public var sessionRemaining: Int?
    public var closedLidProblem: String
    /// "yes", "no" or "broken": did an administrator allow the lid guard? Nil with an older tool.
    public var lidGuard: String?
    public var settings: Settings
    public var waitRemaining: Int?
    public var heldBack: String
    public var batteryPercent: Int?
    public var timer: Timer?
    public var leases: [Agent]
    public var installed: [String: Bool]
    public var agents: [Setup]

    public var working: [Agent] { leases.filter(\.live) }

    public static func decode(_ data: Data) throws -> Report { try decoder.decode(Report.self, from: data) }

    fileprivate static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }
}

/// What `agent-awake history --json` prints: the last days, in seconds since 1970.
public struct History: Decodable, Equatable, Sendable {
    public struct Span: Decodable, Equatable, Sendable {
        public var agent: String
        public var title: String
        public var start: Int
        public var end: Int
        public var goingOn: Bool
    }

    public struct Sleep: Decodable, Equatable, Sendable {
        public var start: Int
        public var end: Int
        public var cause: String
    }

    public var spans: [Span] = []
    public var sleeps: [Sleep] = []

    public init() {}

    public static func decode(_ data: Data) throws -> History { try Report.decoder.decode(History.self, from: data) }
}
