import AgentAwakeKit
import AppKit

@MainActor
final class Delegate: NSObject, NSApplicationDelegate {
    private var statusItem: StatusItem?
    private var setup: SetupWindow?
    private var settings: SettingsWindow?
    private var model: Model?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let tool = Tool()
        let language = Language()  // first of all: every text goes through it
        let model = Model(tool: tool, preferences: Preferences(), language: language)
        let setup = SetupWindow(tool: tool, language: language) { model.refresh() }
        let settings = SettingsWindow(model: model)
        let statusItem = StatusItem(model: model)
        model.openSetup = {
            statusItem.close()
            setup.open()
        }
        model.openSettings = {
            statusItem.close()
            settings.open()
        }
        model.openPanel = { statusItem.toggle() }
        model.closePanel = { statusItem.close() }
        model.registerShortcuts()
        (self.model, self.setup, self.settings, self.statusItem) = (model, setup, settings, statusItem)
        NSApp.mainMenu = menu()
        if !tool.installed { setup.open() }
    }

    /// Opening the app again shows the settings, also when the menu bar has no room for the icon.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if setup?.isOpen == true { setup?.open() } else { model?.show(model?.page ?? .overview) }
        return false
    }

    /// Never shown, as the app has no place in the Dock, but it is what makes ⌘W, ⌘C and the like work.
    private func menu() -> NSMenu {
        func submenu(_ title: String, _ items: [(String, Selector, String)]) -> NSMenuItem {
            let entry = NSMenuItem()
            entry.submenu = NSMenu(title: title)
            for (title, action, key) in items { entry.submenu?.addItem(withTitle: title, action: action, keyEquivalent: key) }
            return entry
        }
        let menu = NSMenu()
        let app = submenu("Agent Awake", [])
        for (title, action, key) in [("Settings…", #selector(showSettings), ","), ("Quit", #selector(quit), "q")] {
            app.submenu?.addItem(withTitle: title, action: action, keyEquivalent: key).target = self
        }
        menu.addItem(app)
        menu.addItem(
            submenu("Edit", [
                ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
                ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a"),
            ]))
        menu.addItem(
            submenu("Window", [
                ("Close", #selector(NSWindow.performClose(_:)), "w"),
                ("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            ]))
        return menu
    }

    @objc private func showSettings() { model?.show(.overview) }
    @objc private func quit() { model?.quit() }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = Delegate()
    app.delegate = delegate
    app.setActivationPolicy(.accessory)
    withExtendedLifetime(delegate) { app.run() }
}
