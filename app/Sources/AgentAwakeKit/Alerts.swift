import Foundation
import UserNotifications

/// What is worth telling, worked out from two reports in a row.
public enum News: Equatable {
    case done(sleeps: Bool)
    case letSleep(because: String)
    case silent(agent: String)
    // These come from watching over time; `between` cannot tell them.
    case waiting([Report.Agent])
    case offline(agent: String)
    case back(Summary)

    public static func between(_ old: Report, _ new: Report) -> [News] {
        var news: [News] = []
        if new.settings.enabled, !old.working.isEmpty, new.working.isEmpty,
            !old.working.contains(where: Finished.wasGivenUp)
        {
            news.append(.done(sleeps: new.timer == nil && new.waitRemaining == nil))
        }
        if new.heldBack != old.heldBack, ["battery", "heat"].contains(new.heldBack), !new.working.isEmpty {
            news.append(.letSleep(because: new.heldBack))
        }
        for agent in new.agents {
            guard let before = old.agents.first(where: { $0.id == agent.id }), before.installed else { continue }
            if !agent.installed || (agent.waiting && !before.waiting) { news.append(.silent(agent: agent.title)) }
        }
        return news
    }

    var text: (title: String, body: String) {
        switch self {
        case .done(let sleeps):
            return (tr("All agents are done"), sleeps ? tr("Your Mac may sleep again.") : tr("Your Mac stays awake a while longer."))
        case .letSleep("battery"): return (tr("The battery is low"), tr("Your Mac may sleep, although an agent is still working."))
        case .letSleep: return (tr("Your Mac is too hot"), tr("It may sleep, although an agent is still working."))
        case .waiting(let agents) where agents.count == 1:
            let agent = agents[0]
            return (
                tr("%@ is waiting for you", agent.folder.isEmpty ? agent.title : agent.folder),
                agent.waiting == "answer"
                    ? tr("%@ asked you something.", agent.title) : tr("%@ goes on once you approve.", agent.title))
        case .waiting(let agents):
            return (tr("%ld agents are waiting for you", agents.count), tr("Open the panel to see which ones."))
        case .offline(let agent):
            return (tr("%@ has no connection", agent), tr("Its service does not answer. Check the network or the proxy."))
        case .back(let summary): return (summary.title, tr("%@ %@.", summary.counts, summary.mac))
        case .silent(let agent): return (tr("%@ stopped reporting", agent), tr("Open Settings, then Agents, to see why."))
        }
    }
}

@MainActor
enum Alerts {
    /// macOS asks the user the first time. False when notifications are not allowed.
    static func ask() async -> Bool {
        (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) ?? false
    }

    static func tell(_ news: News) {
        // A newer one of the same kind takes the place of the last.
        let name: String
        switch news {
        case .waiting: name = "waiting"
        case .offline: name = "offline"
        default: name = UUID().uuidString
        }
        let content = UNMutableNotificationContent()
        (content.title, content.body) = news.text
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: name, content: content, trigger: nil))
    }
}
