import Foundation
import Testing

@testable import AgentAwakeKit

private func at(_ seconds: TimeInterval) -> Date { now.addingTimeInterval(seconds) }

@Test func finishedSessionsStayForTenMinutes() {
    var finished = Finished()
    finished.update([agent("a", worked: 60), agent("b")], [agent("b")], now: at(0))
    #expect(finished.agents.map(\.name) == ["a"] && finished.agents[0].workingSeconds == 60)
    finished.expire(now: at(500), away: false)
    #expect(finished.agents.count == 1)
    finished.expire(now: at(5000), away: true)  // nobody has seen it yet
    #expect(finished.agents.count == 1 && finished.since(at(-1)) == 1 && finished.since(at(1)) == 0)
    finished.userIsBack(now: at(5000))
    finished.expire(now: at(5500), away: false)
    #expect(finished.agents.count == 1)
    finished.expire(now: at(5700), away: false)
    #expect(finished.agents.isEmpty)
}

@Test func aSessionThatWorksAgainIsNotFinished() {
    var finished = Finished()
    finished.update([agent("a")], [], now: at(0))
    finished.update([], [agent("a")], now: at(5))
    #expect(finished.agents.isEmpty)
}

@Test func comingBack() {
    var away = Away()
    #expect(away.update(idle: 0, now: at(0)) == nil)
    #expect(away.update(idle: 300, now: at(300)) == nil)
    #expect(!away.isAway(now: at(300)))
    #expect(away.update(idle: 700, now: at(700)) == nil)
    #expect(away.isAway(now: at(700)))
    #expect(away.update(idle: 2, now: at(4002)) == at(0))
    #expect(away.update(idle: 0, now: at(4010)) == nil)
    #expect(!away.isAway(now: at(4010)))
}

@Test func aShortBreakIsNoAbsence() {
    var away = Away()
    _ = away.update(idle: 0, now: at(0))
    #expect(away.update(idle: 0, now: at(599)) == nil)
}

@Test func wakingUpIsNotComingBack() {
    var away = Away()
    _ = away.update(idle: 0, now: at(0))
    // It slept from 300 to 9000, and macOS counts only the time awake.
    #expect(away.update(idle: 301, now: at(9001)) == nil)
    #expect(away.isAway(now: at(9001)))
    #expect(away.update(idle: 1, now: at(9100)) == at(0))
}

@Test func theShortcutRunsOnceAndOnlyAfterWork() {
    var quiet = Quiet()
    #expect(quiet.update(working: false, now: at(0)) == false)
    #expect(quiet.update(working: false, now: at(500)) == false)
    #expect(quiet.update(working: true, now: at(600)) == false)
    #expect(quiet.update(working: false, now: at(610)) == false)
    #expect(quiet.update(working: true, now: at(700)) == false)  // the next task came in time
    #expect(quiet.update(working: false, now: at(710)) == false)
    #expect(quiet.update(working: false, now: at(770)) == false)
    #expect(quiet.update(working: false, now: at(829)) == false)
    #expect(quiet.update(working: false, now: at(830)) == true)
    #expect(quiet.update(working: false, now: at(2000)) == false)
}

@Test func theShortcutDoesNotRunAfterASleep() {
    var quiet = Quiet()
    _ = quiet.update(working: true, now: at(0))
    _ = quiet.update(working: false, now: at(5))
    #expect(quiet.update(working: false, now: at(9000)) == false)
    #expect(quiet.since == nil)
    #expect(quiet.update(working: false, now: at(9200)) == false)
}

@Test func aSessionThatWasGivenUpIsNotDone() {
    let hangs = agent("a", idle: 3590, waiting: "approval", asked: 3590)
    var finished = Finished()
    finished.update([hangs], [], now: at(0))
    #expect(finished.agents.isEmpty)
    #expect(News.between(report(agents: [hangs]), report()) == [])
    #expect(News.between(report(agents: [agent()]), report()) == [.done(sleeps: true)])
}

@Test func waitingIsToldOnce() {
    var waiting = Waiting()
    let a = agent("a", waiting: "approval"), b = agent("b", waiting: "answer")
    #expect(waiting.update([a], now: at(0)) == nil)
    #expect(waiting.update([], now: at(3)) == nil)  // answered at once
    #expect(waiting.update([a], now: at(10)) == nil)
    #expect(waiting.update([a, b], now: at(15)) == [a, b])  // together
    #expect(waiting.update([a, b], now: at(60)) == nil)
    #expect(waiting.update([b], now: at(70)) == nil)
    #expect(waiting.update([a, b], now: at(80)) == nil)
    #expect(waiting.update([a, b], now: at(85)) == [a, b])  // it asks again
}

@Test func oneFailedTryIsNotOffline() {
    var failing = Failing()
    failing.note("claude", answered: false, now: at(0))
    failing.note("codex", answered: false, now: at(0))
    #expect(failing.offline(now: at(59)).isEmpty && failing.isFailing("claude"))
    failing.note("claude", answered: false, now: at(40))
    failing.note("codex", answered: true, now: at(40))
    #expect(failing.offline(now: at(60)) == ["claude"])
    failing.keep([])
    #expect(failing.offline(now: at(600)).isEmpty)
}

@Test func whatTheNotificationsSay() {
    func text(_ news: News) -> [String] { [news.text.title, news.text.body] }
    let a = agent("a", waiting: "approval"), b = agent("b", folder: "docs", waiting: "answer")
    #expect(text(.waiting([a])) == ["web-shop is waiting for you", "Claude Code goes on once you approve."])
    #expect(text(.waiting([b])) == ["docs is waiting for you", "Claude Code asked you something."])
    #expect(text(.waiting([a, b]))[0] == "2 agents are waiting for you")
    let summary = Summary(away: 4320, done: 2, working: 1, slept: 0, battery: 14)
    #expect(
        text(.back(summary)) == [
            "You were away for 1 h 12 min", "2 done, 1 still working. Your Mac did not sleep and used 14% of the battery.",
        ])
    #expect(Summary(away: 900, done: 0, working: 3, slept: 300, battery: nil).mac == "Your Mac slept for 5 min")
}

@Test @MainActor func theAppOfAProcessIsFound() {
    #expect(Surroundings.app(of: 1) == nil && Surroundings.app(of: 999_999) == nil)
}
