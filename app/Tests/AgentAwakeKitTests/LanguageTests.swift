import Foundation
import Testing

@testable import AgentAwakeKit

private let app = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
private let languages = app.appendingPathComponent("Languages")

/// Every text the app passes to `tr`, and the steps that come from the command line tool.
private func textsOfTheApp() throws -> Set<String> {
    func found(_ pattern: String, in file: URL) throws -> [String] {
        let source = try String(contentsOf: file, encoding: .utf8)
        let matches = try NSRegularExpression(pattern: pattern).matches(in: source, range: NSRange(source.startIndex..., in: source))
        return matches.map {
            String(source[Range($0.range(at: 1), in: source)!])
                .replacingOccurrences(of: "\\n", with: "\n").replacingOccurrences(of: "\\\"", with: "\"")
        }
    }
    let folder = app.appendingPathComponent("Sources/AgentAwakeKit")
    let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
    let shown = try files.flatMap { try found(#"\btr\(\s*"((?:[^"\\]|\\.)*)""#, in: $0) }
    let tool = app.deletingLastPathComponent().appendingPathComponent("agent_awake/agents.py")
    return Set(shown + (try found(#"\bstep="((?:[^"\\]|\\.)*)""#, in: tool)))
}

/// The values a text takes, in the order they are passed: `%2$@ %1$ld` takes the same ones as `%ld %@`.
private func values(_ text: String) throws -> [String] {
    let text = text.replacingOccurrences(of: "%%", with: "")
    let matches = try NSRegularExpression(pattern: #"%(?:(\d+)\$)?(@|ld)"#).matches(in: text, range: NSRange(text.startIndex..., in: text))
    let found = matches.enumerated().map { index, match in
        let place = Range(match.range(at: 1), in: text).flatMap { Int(text[$0]) } ?? index + 1
        return (place, String(text[Range(match.range(at: 2), in: text)!]))
    }
    #expect(found.map(\.0).sorted() == Array(1...(max(found.count, 1))).prefix(found.count).map { $0 }, "\(text)")
    return found.sorted { $0.0 < $1.0 }.map(\.1)
}

@Test @MainActor func everyLanguageIsComplete() throws {
    let texts = try textsOfTheApp()
    #expect(texts.count > 200)
    let codes = Language(texts: Texts(), folder: languages, domain: nil).codes.filter { $0 != "en" }
    #expect(codes.contains("zh-Hans"))
    for code in codes {
        let table = Language.read(languages, code)
        #expect(texts.subtracting(table.keys).sorted() == [], "missing in \(code)")
        #expect(Set(table.keys).subtracting(texts).sorted() == [], "no longer used, but in \(code)")
        for (text, translation) in table {
            #expect(try values(text) == values(translation), "\(code): \(translation)")
            #expect(!translation.isEmpty)
        }
    }
}

@Test @MainActor func theLanguageFollowsTheMacUntilOneIsChosen() throws {
    let name = "agent-awake-tests-\(UUID().uuidString)"
    let store = try #require(UserDefaults(suiteName: name))
    defer { store.removePersistentDomain(forName: name) }
    let texts = Texts()
    func language(_ mac: [String]) -> Language {
        Language(texts: texts, folder: languages, store: store, domain: name, ofTheMac: { mac })
    }
    for (mac, current) in [
        (["zh-Hans-CN", "en-CN"], "zh-Hans"), (["en-CN", "zh-Hans-CN"], "en"), (["fr-FR"], "en"), (["fr-FR", "zh-Hans-FR"], "zh-Hans"), ([], "en"),
    ] {
        #expect(language(mac).choice == nil && language(mac).current == current, "\(mac)")
    }
    let first = language(["en-CN"])
    #expect(texts.translate("Quit") == "Quit")
    first.choose("zh-Hans")
    let chinese = Language.read(languages, "zh-Hans")
    #expect(texts.translate("Quit") == chinese["Quit"] && chinese["Quit"] != "Quit")
    // The Chinese text names the agent first, so its values change places.
    #expect(texts.translate("%ld sessions of %@ are working", [3, "Codex"]).hasPrefix("Codex"))
    #expect(texts.translate("%ld sessions of %@ are working", [3, "Codex"]).contains(" 3 "))
    #expect(texts.translate("Not a text of the app") == "Not a text of the app")
    #expect(language(["en-CN"]).choice == "zh-Hans")  // kept
    store.set(["en-GB"], forKey: "AppleLanguages")  // the way System Settings writes it
    #expect(language(["zh-Hans-CN"]).choice == "en")
    first.choose(nil)
    #expect(texts.translate("Quit") == "Quit" && language(["zh-Hans-CN"]).choice == nil)
}

@Test @MainActor func languagesAreNamedInThemselves() {
    #expect(Language.name("en") == "English" && Language.name("zh-Hans") == "\u{7B80}\u{4F53}\u{4E2D}\u{6587}" && Language.name("fr") == "Français")
}
