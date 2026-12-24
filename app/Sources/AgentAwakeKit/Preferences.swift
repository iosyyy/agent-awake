import AppKit

/// The settings of the app itself. Everything that decides about sleep belongs to the command line tool.
@MainActor
public final class Preferences: ObservableObject {
    public enum IconText: String, CaseIterable, Sendable {
        case nothing, timer, agents

        var title: String {
            switch self {
            case .nothing: return tr("Only the icon")
            case .timer: return tr("Time left on a timer")
            case .agents: return tr("Number of working agents")
            }
        }
    }

    /// The panel's colours; everything else follows the Mac.
    public enum Look: String, CaseIterable, Sendable {
        case system, light, dark

        var title: String {
            switch self {
            case .system: return tr("Same as the Mac")
            case .light: return tr("Light")
            case .dark: return tr("Dark")
            }
        }

        var appearance: NSAppearance? {
            switch self {
            case .system: return nil
            case .light: return NSAppearance(named: .aqua)
            case .dark: return NSAppearance(named: .darkAqua)
            }
        }
    }

    public static let lidSounds = ["Glass", "Purr", "Submarine"]  // of macOS itself

    @Published public var look: Look { didSet { store.set(look.rawValue, forKey: "look") } }
    @Published public var tellWaiting: Bool { didSet { store.set(tellWaiting, forKey: "tellWaiting") } }
    @Published public var tellOffline: Bool { didSet { store.set(tellOffline, forKey: "tellOffline") } }
    @Published public var tellSummary: Bool { didSet { store.set(tellSummary, forKey: "tellSummary") } }
    /// Played when the lid closes and the Mac stays awake; empty for none.
    @Published public var lidSound: String { didSet { store.set(lidSound, forKey: "lidSound") } }
    /// The macOS shortcut to run once every agent is done; empty for none.
    @Published public var afterwards: String { didSet { store.set(afterwards, forKey: "afterwards") } }
    @Published public var iconText: IconText { didSet { store.set(iconText.rawValue, forKey: "iconText") } }
    @Published public var tellWhenDone: Bool { didSet { store.set(tellWhenDone, forKey: "tellWhenDone") } }
    @Published public var tellPower: Bool { didSet { store.set(tellPower, forKey: "tellPower") } }
    @Published public var tellSilent: Bool { didSet { store.set(tellSilent, forKey: "tellSilent") } }
    @Published public var panelShortcut: Shortcut? { didSet { save(panelShortcut, "panelShortcut") } }
    @Published public var timerShortcut: Shortcut? { didSet { save(timerShortcut, "timerShortcut") } }
    @Published public var checksDaily: Bool { didSet { store.set(checksDaily, forKey: "checksDaily") } }
    /// The newest version GitHub named, and when it was asked.
    @Published public var newestVersion: String? { didSet { store.set(newestVersion, forKey: "newestVersion") } }
    public var checkedAt: Date? { didSet { store.set(checkedAt, forKey: "checkedAt") } }

    private let store: UserDefaults

    public init(_ store: UserDefaults = .standard) {
        self.store = store
        look = store.string(forKey: "look").flatMap(Look.init) ?? .system
        tellWaiting = store.bool(forKey: "tellWaiting")
        tellOffline = store.bool(forKey: "tellOffline")
        tellSummary = store.bool(forKey: "tellSummary")
        lidSound = store.string(forKey: "lidSound") ?? Self.lidSounds[0]
        afterwards = store.string(forKey: "afterwards") ?? ""
        iconText = store.string(forKey: "iconText").flatMap(IconText.init) ?? .timer
        tellWhenDone = store.bool(forKey: "tellWhenDone")
        tellPower = store.bool(forKey: "tellPower")
        tellSilent = store.bool(forKey: "tellSilent")
        panelShortcut = Self.shortcut(store, "panelShortcut")
        timerShortcut = Self.shortcut(store, "timerShortcut")
        checksDaily = store.bool(forKey: "checksDaily")
        newestVersion = store.string(forKey: "newestVersion")
        checkedAt = store.object(forKey: "checkedAt") as? Date
    }

    public func reset() {
        iconText = .timer
        (tellWhenDone, tellPower, tellSilent, checksDaily) = (false, false, false, false)
        (tellWaiting, tellOffline, tellSummary) = (false, false, false)
        (look, lidSound, afterwards) = (.system, Self.lidSounds[0], "")
        (panelShortcut, timerShortcut) = (nil, nil)
    }

    private static func shortcut(_ store: UserDefaults, _ key: String) -> Shortcut? {
        store.data(forKey: key).flatMap { try? JSONDecoder().decode(Shortcut.self, from: $0) }
    }

    private func save(_ shortcut: Shortcut?, _ key: String) {
        store.set(shortcut.flatMap { try? JSONEncoder().encode($0) }, forKey: key)
    }
}
