import AppKit
import Combine
import SwiftUI

/// Holds the settings window: the pages on the left go up to its top edge, as in the design.
@MainActor
public final class SettingsWindow: NSObject, NSWindowDelegate {
    private let model: Model
    private var window: NSWindow?
    static let size = NSSize(width: 780, height: 600)

    private var subscription: AnyCancellable?

    public init(model: Model) {
        self.model = model
        super.init()
        subscription = model.language.$choice.dropFirst().receive(on: RunLoop.main).sink { [weak self] _ in
            self?.window?.title = tr("Agent Awake Settings")
        }
    }

    public func open() {
        if window == nil {
            let window = NSWindow(
                contentRect: NSRect(origin: .zero, size: Self.size),
                styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView], backing: .buffered, defer: true)
            let host = WholeWindow(rootView: AnyView(SettingsView(model: model)))
            host.sizingOptions = []
            window.contentView = host
            window.setContentSize(Self.size)
            window.title = tr("Agent Awake Settings")
            window.titleVisibility = .hidden
            window.titlebarAppearsTransparent = true
            window.standardWindowButton(.zoomButton)?.isHidden = true
            window.isReleasedWhenClosed = false
            window.delegate = self
            window.center()
            self.window = window
        }
        model.settingsOpened(true)
        NSApp.activate(ignoringOtherApps: true)
        window?.deminiaturize(nil)
        window?.makeKeyAndOrderFront(nil)
        // No focus ring until Tab is pressed.
        DispatchQueue.main.async { [weak self] in self?.window?.makeFirstResponder(nil) }
    }

    public func windowWillClose(_ notification: Notification) {
        model.settingsOpened(false)
        window = nil
    }
}
