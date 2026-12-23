import AppKit
import Combine
import SwiftUI

/// The icon in the menu bar and the panel under it.
///
/// SwiftUI's MenuBarExtra would be shorter, but its panel does not open for an accessibility press.
@MainActor
public final class StatusItem: NSObject, NSWindowDelegate {
    private let model: Model
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let panel = Panel()
    private var subscription: AnyCancellable?
    private var lookSubscription: AnyCancellable?
    private var outsideClicks: Any?
    private var closedAt: ContinuousClock.Instant?

    public init(model: Model) {
        self.model = model
        super.init()

        let view = NSHostingView(
            rootView: PanelView(model: model).modifier(PanelGlass()).padding(PanelGlass.margins).background(
                GeometryReader { proxy in
                    Color.clear
                        .onAppear { self.resize(proxy.size) }
                        .onChange(of: proxy.size) { size in self.resize(size) }
                }))
        view.sizingOptions = []
        panel.contentView = view
        panel.pressedBeside = { [weak self] in self?.close() }
        panel.delegate = self

        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseDown, .rightMouseDown])
        item.button?.imagePosition = .imageLeading
        item.button?.font = .monospacedDigitSystemFont(ofSize: 0, weight: .regular)
        subscription = model.$state.sink { [weak self] state in self?.show(state) }
        lookSubscription = model.preferences.$look.sink { [weak self] look in self?.panel.appearance = look.appearance }
    }

    private func show(_ state: PanelState) {
        guard let button = item.button else { return }
        button.image = Icon.image(state.icon)
        button.title = state.menuBarText.isEmpty ? "" : " " + state.menuBarText
        button.setAccessibilityLabel("agent-awake: \(state.title)")
        button.toolTip = [state.title, state.detail].filter { !$0.isEmpty }.joined(separator: "\n")
    }

    @objc private func clicked() {
        let event = NSApp.currentEvent
        if event?.type == .rightMouseDown || event?.modifierFlags.contains(.control) == true {
            close()
            showMenu()
        } else {
            toggle()
        }
    }

    private func showMenu() {
        let menu = NSMenu()
        menu.autoenablesItems = false
        func add(_ title: String, _ key: String = "", enabled: Bool = true, _ action: @escaping () -> Void) {
            let entry = NSMenuItem(title: title, action: #selector(chosen(_:)), keyEquivalent: key)
            (entry.target, entry.representedObject, entry.isEnabled) = (self, action, enabled)
            menu.addItem(entry)
        }
        let (model, state) = (model, model.state)
        add(tr("Settings…"), ",") { model.show(.overview) }
        add(tr("Agents…")) { model.show(.agents) }
        menu.addItem(.separator())
        add(state.enabled ? tr("Turn Off") : tr("Turn On"), enabled: state.ready) { model.setEnabled(!state.enabled) }
        add(state.chip == .hour ? tr("Stop the Timer") : tr("Stay Awake for 1 Hour"), enabled: state.ready) {
            model.press(.hour)
        }
        menu.addItem(.separator())
        add(tr("Quit")) { model.quit() }
        // With a menu of its own the icon would open it on every click, so it has one only for this moment.
        item.menu = menu
        item.button?.performClick(nil)
        item.menu = nil
    }

    @objc private func chosen(_ entry: NSMenuItem) { (entry.representedObject as? () -> Void)?() }

    public func toggle() {
        // A click on the icon first takes the focus from the open panel, which closes it.
        if panel.isVisible {
            close()
        } else if closedAt.map({ $0.duration(to: .now) > .milliseconds(200) }) ?? true {
            open()
        }
    }

    public func open() {
        guard !panel.isVisible else { return }
        model.panelOpened(true)
        place()
        item.button?.highlight(true)
        panel.makeKeyAndOrderFront(nil)
        // No focus ring until Tab is pressed.
        DispatchQueue.main.async { [panel] in panel.makeFirstResponder(nil) }
        outsideClicks = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) {
            [weak self] _ in MainActor.assumeIsolated { self?.close() }
        }
    }

    public func close() {
        guard panel.isVisible else { return }
        closedAt = .now
        panel.orderOut(nil)
        item.button?.highlight(false)
        if let outsideClicks { NSEvent.removeMonitor(outsideClicks) }
        outsideClicks = nil
        model.panelOpened(false)
    }

    public func windowDidResignKey(_ notification: Notification) { close() }

    private func resize(_ size: CGSize) {
        guard size.height > 0, size != panel.frame.size else { return }
        var frame = panel.frame
        frame.origin.y += frame.height - size.height  // the top edge stays under the menu bar
        frame.size = size
        panel.setFrame(frame, display: true)
    }

    /// Under the icon, inside the screen the icon is on. A crowded menu bar has no room for every icon;
    /// for one that is not shown, the panel goes to the top right corner instead.
    private func place() {
        // The window is larger than the panel one sees: it has room for the shadow.
        let size = panel.frame.size, side = PanelGlass.margins.leading, above = PanelGlass.margins.top
        let width = size.width - 2 * side
        if let icon = visibleIcon, let screen = NSScreen.screens.first(where: { $0.frame.intersects(icon) }) {
            let x = min(max(icon.minX, screen.frame.minX + 8), screen.frame.maxX - width - 8)
            panel.setFrameOrigin(NSPoint(x: x - side, y: icon.minY - 5 - size.height + above))
        } else if let screen = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: screen.maxX - width - 8 - side, y: screen.maxY - 5 - size.height + above))
        }
    }

    private var visibleIcon: NSRect? {
        guard let button = item.button, let window = button.window, window.occlusionState.contains(.visible) else {
            return nil
        }
        let icon = window.convertToScreen(button.convert(button.bounds, to: nil))
        return icon.height > 1 ? icon : nil
    }
}

private final class Panel: NSPanel {
    init() {
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: 428, height: 500), styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered, defer: true)
        level = .popUpMenu
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false  // the panel draws its own, or it would be cut off square under the glass
        isReleasedWhenClosed = false
        animationBehavior = .utilityWindow
        collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        title = "agent-awake"
    }

    var pressedBeside: () -> Void = {}

    /// A click on the shadow is a click outside.
    override func sendEvent(_ event: NSEvent) {
        let edge = PanelGlass.margins
        if event.type == .leftMouseDown || event.type == .rightMouseDown {
            let seen = NSRect(
                x: edge.leading, y: edge.bottom, width: frame.width - edge.leading - edge.trailing,
                height: frame.height - edge.top - edge.bottom)
            if !seen.contains(event.locationInWindow) { return pressedBeside() }
        }
        super.sendEvent(event)
    }

    override var canBecomeKey: Bool { true }  // for typing a time, and for Esc
    override func cancelOperation(_ sender: Any?) { delegate?.windowDidResignKey?(Notification(name: NSWindow.didResignKeyNotification)) }
}
