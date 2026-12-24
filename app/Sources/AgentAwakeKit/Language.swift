import Combine
import Foundation

/// `text` in the language of the app. The English text is the key, so what has no translation stays English.
public func tr(_ text: String, _ values: CVarArg...) -> String { Texts.shown.translate(text, values) }

/// One set of translations. Reports are read on other threads, hence the lock.
public final class Texts: @unchecked Sendable {
    /// What `tr` uses. It is empty, and so English, until a `Language` fills it.
    public static let shown = Texts()

    private let lock = NSLock()
    private var table: [String: String] = [:]

    public init() {}

    func use(_ table: [String: String]) { lock.withLock { self.table = table } }

    func translate(_ text: String, _ values: [CVarArg] = []) -> String {
        let text = lock.withLock { table[text] } ?? text
        return values.isEmpty ? text : String(format: text, arguments: values)
    }
}

/// Which language the app speaks. The choice is macOS's own one for each app, the same as in System Settings
/// under Language & Region, so the two always agree. Every folder in app/Languages is one more language.
@MainActor
public final class Language: ObservableObject {
    /// nil is the language of the Mac.
    @Published public private(set) var choice: String?
    public let codes: [String]

    private static let key = "AppleLanguages"
    private let texts: Texts
    private let folder: URL?
    private let store: UserDefaults
    private let ofTheMac: () -> [String]

    /// `domain` is the name `store` keeps its values under: only the app's own choice counts as one.
    public init(
        texts: Texts = .shown, folder: URL? = Bundle.main.resourceURL, store: UserDefaults = .standard,
        domain: String? = Bundle.main.bundleIdentifier, ofTheMac: @escaping () -> [String] = Language.ofTheMac
    ) {
        (self.texts, self.folder, self.store, self.ofTheMac) = (texts, folder, store, ofTheMac)
        let files = folder.flatMap { try? FileManager.default.contentsOfDirectory(atPath: $0.path) } ?? []
        let found = files.filter { $0.hasSuffix(".lproj") }.map { String($0.dropLast(6)) }
        codes = ["en"] + found.filter { $0 != "en" }.sorted()
        let chosen = domain.flatMap { store.persistentDomain(forName: $0)?[Self.key] as? [String] } ?? []
        choice = chosen.isEmpty ? nil : best(chosen)
        load()
    }

    public nonisolated static func ofTheMac() -> [String] {
        UserDefaults.standard.persistentDomain(forName: UserDefaults.globalDomain)?["AppleLanguages"] as? [String] ?? []
    }

    /// The language's name in itself, so that it can be found whatever the app speaks right now.
    static func name(_ code: String) -> String {
        let locale = Locale(identifier: code)
        let name = locale.localizedString(forIdentifier: code) ?? code
        return name.prefix(1).uppercased(with: locale) + name.dropFirst()
    }

    public func choose(_ code: String?) {
        if let code { store.set([code], forKey: Self.key) } else { store.removeObject(forKey: Self.key) }
        choice = code
        load()
    }

    var current: String { choice ?? best(ofTheMac()) }

    private func best(_ wanted: [String]) -> String {
        Bundle.preferredLocalizations(from: codes, forPreferences: wanted).first ?? "en"
    }

    private func load() { texts.use(folder.map { Self.read($0, current) } ?? [:]) }

    static func read(_ folder: URL, _ code: String) -> [String: String] {
        let file = folder.appendingPathComponent("\(code).lproj/Localizable.strings")
        return NSDictionary(contentsOf: file) as? [String: String] ?? [:]
    }
}
