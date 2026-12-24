import Foundation

// Small judgements about what goes on over time. Each is fed every few seconds and has no clock and no views
// of its own, so it can be tested.

/// Sessions that ended a short while ago. They stay in the list so that the user sees what is done.
struct Finished {
    static let shown: TimeInterval = 600
    private(set) var list: [(agent: Report.Agent, at: Date)] = []

    /// The tool drops a session after an hour without a sign of life. That one is not done: it hangs, or it
    /// waits for an answer.
    static func wasGivenUp(_ agent: Report.Agent) -> Bool { agent.idleSeconds > 3500 }

    var agents: [Report.Agent] { list.map(\.agent) }

    mutating func update(_ old: [Report.Agent], _ new: [Report.Agent], now: Date) {
        let working = Set(new.map(\.name))
        for agent in old where !working.contains(agent.name) && !Self.wasGivenUp(agent) && !list.contains(where: { $0.agent.name == agent.name }) {
            list.append((agent, now))
        }
        list.removeAll { working.contains($0.agent.name) }
    }

    /// Nothing disappears while nobody is there to see it.
    mutating func expire(now: Date, away: Bool) {
        if !away { list.removeAll { now.timeIntervalSince($0.at) > Self.shown } }
    }

    mutating func userIsBack(now: Date) { for place in list.indices { list[place].at = now } }

    func since(_ start: Date) -> Int { list.filter { $0.at >= start }.count }
}

/// Notices that the user comes back after a while, from the time since the last key press or mouse move.
struct Away {
    static let long: TimeInterval = 600
    static let recent: TimeInterval = 30
    private(set) var lastSeen: Date?

    func isAway(now: Date) -> Bool { lastSeen.map { now.timeIntervalSince($0) >= Self.long } ?? false }

    /// Returns when the user left, at the moment they are back. An older input is never taken for a new one:
    /// macOS does not count the time asleep, so after a sleep it would seem to have moved.
    mutating func update(idle: TimeInterval, now: Date) -> Date? {
        guard idle < Self.recent else { return nil }
        let input = now.addingTimeInterval(-idle), before = lastSeen
        lastSeen = input
        guard let before, input.timeIntervalSince(before) >= Self.long else { return nil }
        return before
    }
}

/// What happened while the user was away.
public struct Summary: Equatable, Sendable {
    public var away: Int
    public var done: Int
    public var working: Int
    public var slept: Int
    public var battery: Int?  // percent used; nil on power

    public init(away: Int, done: Int, working: Int, slept: Int, battery: Int?) {
        (self.away, self.done, self.working, self.slept, self.battery) = (away, done, working, slept, battery)
    }

    var title: String { tr("You were away for %@", PanelState.length(away)) }

    var counts: String {
        if done == 0 { return tr("%ld still working.", working) }
        return working == 0 ? tr("%ld done.", done) : tr("%ld done, %ld still working.", done, working)
    }

    var mac: String {
        let sleep = slept < 60 ? tr("Your Mac did not sleep") : tr("Your Mac slept for %@", PanelState.length(slept))
        guard let battery, battery > 0 else { return sleep }
        return tr("%@ and used %ld%% of the battery", sleep, battery)
    }
}

/// Tells once when the last agent has been done for a while.
struct Quiet {
    static let long: TimeInterval = 120
    private var worked = false
    private var last: Date?
    private(set) var since: Date?

    mutating func update(working: Bool, now: Date) -> Bool {
        // The Mac slept: the moment has passed, and it may just have been opened by the user.
        if let last, since != nil, abs(now.timeIntervalSince(last)) > 60 { forget() }
        last = now
        if working { (worked, since) = (true, nil) }
        guard worked, !working else { return false }
        since = since ?? now
        guard now.timeIntervalSince(since!) >= Self.long else { return false }
        (worked, since) = (false, nil)
        return true
    }

    mutating func forget() { (worked, since) = (false, nil) }
}

/// Several agents that begin to wait at about the same time are one piece of news, and one that the user
/// answers at once is none.
struct Waiting {
    static let pause: TimeInterval = 5
    private var told: Set<String> = []
    private var since: Date?

    mutating func update(_ waiting: [Report.Agent], now: Date) -> [Report.Agent]? {
        let names = Set(waiting.map(\.name))
        told.formIntersection(names)
        guard !names.subtracting(told).isEmpty else {
            since = nil
            return nil
        }
        since = since ?? now
        guard now.timeIntervalSince(since!) >= Self.pause else { return nil }
        (told, since) = (names, nil)
        return waiting
    }
}

/// Which services have not answered for a minute. One failed try is normal: Wi-Fi changes, a proxy reloads.
struct Failing {
    static let long: TimeInterval = 60
    private var since: [String: Date] = [:]

    mutating func note(_ agent: String, answered: Bool, now: Date) {
        since[agent] = answered ? nil : since[agent] ?? now
    }

    /// Forgets the agents that no longer work.
    mutating func keep(_ agents: Set<String>) { since = since.filter { agents.contains($0.key) } }
    mutating func forget() { since = [:] }

    func isFailing(_ agent: String) -> Bool { since[agent] != nil }
    func offline(now: Date) -> Set<String> { Set(since.filter { now.timeIntervalSince($0.value) >= Self.long }.keys) }
}
