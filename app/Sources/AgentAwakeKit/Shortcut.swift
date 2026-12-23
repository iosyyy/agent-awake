import AppKit
import Carbon.HIToolbox

/// A key with ⌘, ⌥ or ⌃ that works in every app.
public struct Shortcut: Codable, Equatable, Sendable {
    public var keyCode: UInt32
    public var modifiers: UInt32  // Carbon's
    public var title: String

    /// nil for a key alone: that would take the key away from every other app.
    public init?(keyCode: UInt16, flags: NSEvent.ModifierFlags, characters: String?) {
        guard !flags.isDisjoint(with: [.command, .option, .control]) else { return nil }
        let names: [(NSEvent.ModifierFlags, Int, String)] = [
            (.control, controlKey, "⌃"), (.option, optionKey, "⌥"), (.shift, shiftKey, "⇧"), (.command, cmdKey, "⌘"),
        ]
        let held = names.filter { flags.contains($0.0) }
        self.keyCode = UInt32(keyCode)
        modifiers = UInt32(held.reduce(0) { $0 | $1.1 })
        title = held.map(\.2).joined() + Self.name(Int(keyCode), characters)
    }

    private static func name(_ keyCode: Int, _ characters: String?) -> String {
        let named = [
            kVK_Space: "Space", kVK_Return: "↩", kVK_Tab: "⇥", kVK_LeftArrow: "←", kVK_RightArrow: "→",
            kVK_UpArrow: "↑", kVK_DownArrow: "↓", kVK_F1: "F1", kVK_F2: "F2", kVK_F3: "F3", kVK_F4: "F4",
            kVK_F5: "F5", kVK_F6: "F6", kVK_F7: "F7", kVK_F8: "F8", kVK_F9: "F9", kVK_F10: "F10", kVK_F11: "F11",
            kVK_F12: "F12",
        ]
        return named[keyCode] ?? characters?.uppercased() ?? "Key \(keyCode)"
    }
}

/// Registers the shortcuts with macOS. Needs no permission: it only hears its own keys.
@MainActor
public final class Shortcuts {
    private var registered: [UInt32: (key: EventHotKeyRef, action: () -> Void)] = [:]
    private var handler: EventHandlerRef?

    public init() {}

    /// False when another app already has these keys.
    @discardableResult
    public func set(_ id: UInt32, _ shortcut: Shortcut?, _ action: @escaping () -> Void) -> Bool {
        if let old = registered.removeValue(forKey: id) { UnregisterEventHotKey(old.key) }
        guard let shortcut else { return true }
        listen()
        var key: EventHotKeyRef?
        let name = EventHotKeyID(signature: 0x4157_4B45, id: id)  // "AWKE"
        let result = RegisterEventHotKey(
            shortcut.keyCode, shortcut.modifiers, name, GetApplicationEventTarget(), 0, &key)
        guard result == noErr, let key else { return false }
        registered[id] = (key, action)
        return true
    }

    private func listen() {
        guard handler == nil else { return }
        var pressed = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(
            GetApplicationEventTarget(),
            { _, event, owner in
                var id = EventHotKeyID()
                GetEventParameter(
                    event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                    MemoryLayout<EventHotKeyID>.size, nil, &id)
                let number = id.id
                let shortcuts = Unmanaged<Shortcuts>.fromOpaque(owner!).takeUnretainedValue()
                MainActor.assumeIsolated { shortcuts.registered[number]?.action() }
                return noErr
            }, 1, &pressed, Unmanaged.passUnretained(self).toOpaque(), &handler)
    }
}
