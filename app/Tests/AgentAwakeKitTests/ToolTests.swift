import Foundation
import Testing

@testable import AgentAwakeKit

/// A stand-in for the installed command line tool.
private func tool(_ script: String) throws -> Tool {
    let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let tool = Tool(environment: ["AGENT_AWAKE_HOME": home.path])
    try FileManager.default.createDirectory(
        at: tool.program.deletingLastPathComponent(), withIntermediateDirectories: true)
    try "#!/bin/sh\n\(script)\n".write(to: tool.program, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool.program.path)
    return tool
}

@Test func argumentsAndOutput() throws {
    let data = try tool(#"echo "$1-$2""#).run(["timer", "4h"])
    #expect(String(decoding: data, as: UTF8.self) == "timer-4h\n")
}

@Test func aFailureCarriesTheMessage() throws {
    let tool = try tool("echo 'agent-awake: busy' >&2; exit 1")
    #expect { try tool.run(["timer", "4h"]) } throws: { ($0 as? Tool.Failure)?.message == "agent-awake: busy" }
}

@Test func aHangingToolIsStopped() throws {
    let tool = try tool("exec sleep 30")
    let began = Date()
    #expect(throws: Tool.Failure.self) { try tool.run([], timeout: 0.5) }
    #expect(Date().timeIntervalSince(began) < 10)
}

@Test func aToolThatIgnoresTheSignalIsStoppedToo() throws {
    let tool = try tool("trap '' TERM; while :; do sleep 0.2; done")
    let began = Date()
    #expect(throws: Tool.Failure.self) { try tool.run([], timeout: 0.5) }
    #expect(Date().timeIntervalSince(began) < 10)
}

@Test func aChildThatKeepsTheOutputOpenDoesNotBlock() throws {
    let began = Date()
    let data = try tool("sleep 20 & echo done").run([])
    #expect(String(decoding: data, as: UTF8.self) == "done\n")
    #expect(Date().timeIntervalSince(began) < 10)
}

@Test func muchOutputOnBothSides() throws {
    let script = "head -c 300000 /dev/zero | tr '\\0' x >&2; head -c 300000 /dev/zero | tr '\\0' y"
    #expect(try tool(script).run([]).count == 300_000)
}

@Test func anotherVersionIsRecognised() throws {
    let tool = try tool(#"echo '{"version":"0.0.1"}'"#)
    #expect(throws: Tool.OtherVersion.self) { try tool.report() }
}

@Test func notInstalled() {
    #expect(!Tool(environment: ["AGENT_AWAKE_HOME": "/nonexistent"]).installed)
}

@MainActor @Test func theLastClickCounts() async throws {
    // The first command is slow, so a second one that did not wait for it would finish first.
    let tool = try tool(
        """
        [ "$1" = timer ] || exit 1
        [ "$2" = 4h ] && sleep 0.5
        echo "$2" >> "$(dirname "$0")/order"
        """)
    let model = Model(tool: tool, preferences: try scratchPreferences(), language: Language(texts: Texts(), domain: nil))
    model.press(.fourHours)
    model.press(.halfHour)
    model.stopTimer()
    let order = tool.program.deletingLastPathComponent().appendingPathComponent("order")
    for _ in 0..<100 {
        try await Task.sleep(for: .milliseconds(100))
        if let text = try? String(contentsOf: order, encoding: .utf8), text.contains("off") { break }
    }
    #expect(try String(contentsOf: order, encoding: .utf8) == "4h\n30m\noff\n")
}

@MainActor private func scratchPreferences() throws -> Preferences {
    Preferences(try #require(UserDefaults(suiteName: "agent-awake-tests-\(UUID().uuidString)")))
}

@MainActor @Test func settingsReachTheTool() async throws {
    let tool = try tool(
        """
        [ "$1" = config ] || exit 1
        echo "$2 $3" >> "$(dirname "$0")/order"
        """)
    let model = Model(tool: tool, preferences: try scratchPreferences(), language: Language(texts: Texts(), domain: nil))
    model.setEnabled(false)
    model.setKeepDisplayOn(true)
    model.setClosedLid(false)
    model.setWaitMinutes(15)
    model.setLowBattery(30)
    model.setOnlyWhileCharging(true)
    let order = tool.program.deletingLastPathComponent().appendingPathComponent("order")
    for _ in 0..<100 {
        try await Task.sleep(for: .milliseconds(100))
        if let text = try? String(contentsOf: order, encoding: .utf8), text.contains("only_while_charging") { break }
    }
    #expect(
        try String(contentsOf: order, encoding: .utf8) == """
            enabled false
            keep_display_on true
            closed_lid false
            wait_minutes 15
            low_battery_percent 30
            only_while_charging true

            """)
}
