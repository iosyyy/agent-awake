import Combine
import Foundation
import Testing

@testable import AgentAwakeKit

/// Plays both the installed tool and the one in the app. As the real one it takes a while, and the new state can
/// already be read before the command has ended.
@MainActor private struct Slow {
    let model: Model
    let home: URL
    private let watch = Watch()

    private final class Watch {
        var seen: [Bool] = []
        var subscription: AnyCancellable?
    }

    init(on: Bool, fails: Bool = false) async throws {
        home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let tool = Tool(
            environment: ["AGENT_AWAKE_HOME": home.path], bundled: home.appendingPathComponent("bin/agent-awake"))
        try FileManager.default.createDirectory(
            at: tool.program.deletingLastPathComponent(), withIntermediateDirectories: true)
        try """
            #!/bin/sh
            cd "$(dirname "$0")"
            case "$1" in
            status)
                agent=$(cat agent) lid=$(cat lid)
                sleep 0.2
                echo '{"version":"0.1.0","settings":{"keep_display_on":'$lid',"closed_lid":false,"enabled":true,"wait_minutes":0,"low_battery_percent":10,"only_while_charging":false},"problem":null,"session_remaining":null,"closed_lid_problem":"","held_back":"","battery_percent":null,"timer":null,"leases":[],"installed":{"watchdog":true},"agents":[{"id":"gemini","title":"Gemini CLI","found":true,"installed":'$agent',"other_copy":false,"waiting":false,"unreadable":false,"file":"","step":"","step_command":""}]}' ;;
            install|uninstall)
                echo "$1" >> calls
                sleep 0.3
                \(fails ? "echo no room on the disk >&2; exit 1" : "")
                [ "$1" = install ] && echo true > agent || echo false > agent
                sleep 0.5 ;;
            lid-guard)
                echo "$2 $3" >> calls
                echo "agent-awake: cancelled; nothing was changed" >&2; exit 1 ;;
            config)
                sleep 0.3
                echo "$3" > lid
                sleep 0.3 ;;
            esac
            """.write(to: tool.program, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool.program.path)
        for name in ["agent", "lid"] {
            try "\(on)\n".write(to: home.appendingPathComponent("bin/\(name)"), atomically: true, encoding: .utf8)
        }
        let defaults = try #require(UserDefaults(suiteName: "agent-awake-tests-\(UUID().uuidString)"))
        model = Model(tool: tool, preferences: Preferences(defaults), language: Language(texts: Texts(), domain: nil))
        for _ in 0..<100 where model.report == nil { try await Task.sleep(for: .milliseconds(20)) }
    }

    /// Every position the switch takes from the click on, while the window keeps asking the tool.
    func positions(_ position: @escaping @MainActor (Model) -> Bool, after click: () -> Void) async throws -> [Bool] {
        watch.seen = [position(model)]
        watch.subscription = model.objectWillChange.receive(on: RunLoop.main).sink { [watch, model] _ in
            MainActor.assumeIsolated {
                let now = position(model)
                if now != watch.seen.last { watch.seen.append(now) }
            }
        }
        model.refresh()  // one that knows only the old state is on its way when the user clicks
        click()
        for _ in 0..<25 {
            try await Task.sleep(for: .milliseconds(80))
            model.refresh()
        }
        return watch.seen
    }
}

@MainActor private func agentSwitch(_ model: Model) -> Bool { model.report?.agents.first?.installed ?? false }

@MainActor @Test(arguments: [true, false]) func anAgentsSwitchMovesOnce(to on: Bool) async throws {
    let slow = try await Slow(on: !on)
    let seen = try await slow.positions(agentSwitch) { slow.model.setAgent("gemini", on) }
    #expect(seen == [!on, on])
    #expect(slow.model.busyAgents.isEmpty)
}

@MainActor @Test(arguments: [true, false]) func aSettingsSwitchMovesOnce(to on: Bool) async throws {
    let slow = try await Slow(on: !on)
    let seen = try await slow.positions({ $0.report?.settings.keepDisplayOn ?? false }) { slow.model.setKeepDisplayOn(on) }
    #expect(seen == [!on, on])
}

@MainActor @Test func itStaysLockedWhileItWorks() async throws {
    let slow = try await Slow(on: false)
    slow.model.setAgent("gemini", true)
    #expect(slow.model.busyAgents == ["gemini"] && agentSwitch(slow.model))
    slow.model.setAgent("gemini", false)  // a second click changes nothing
    _ = try await slow.positions(agentSwitch) {}
    #expect(agentSwitch(slow.model) && slow.model.busyAgents.isEmpty)
    let calls = try String(contentsOf: slow.home.appendingPathComponent("bin/calls"), encoding: .utf8)
    #expect(calls == "install\n")
}

@MainActor @Test func aFailureGoesBackOnceAndSaysWhy() async throws {
    let slow = try await Slow(on: false, fails: true)
    var reasons: [String] = []
    slow.model.explain = { reasons.append("\($0): \($1)") }
    let seen = try await slow.positions(agentSwitch) { slow.model.setAgent("gemini", true) }
    #expect(seen == [false, true, false])
    #expect(reasons == ["agent-awake could not do that: no room on the disk"])
}

@MainActor @Test func closingThePasswordWindowIsNoFailure() async throws {
    let slow = try await Slow(on: false)
    var reasons: [String] = []
    slow.model.explain = { reasons.append("\($0): \($1)") }
    slow.model.setLidGuard(true)
    _ = try await slow.positions(agentSwitch) {}
    let calls = try String(contentsOf: slow.home.appendingPathComponent("bin/calls"), encoding: .utf8)
    #expect(calls == "allow --prompt\n")
    #expect(reasons.isEmpty)
}
