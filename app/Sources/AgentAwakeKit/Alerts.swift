import Foundation
import UserNotifications

/// What is worth telling, worked out from two reports in a row.
public enum News: Equatable {
    case done(sleeps: Bool)
    case letSleep(because: String)
    case silent(agent: String)

    public static func between(_ old: Report, _ new: Report) -> [News] {
        var news: [News] = []
        if new.settings.enabled, !old.working.isEmpty, new.working.isEmpty {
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
        let content = UNMutableNotificationContent()
        (content.title, content.body) = news.text
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }
}
