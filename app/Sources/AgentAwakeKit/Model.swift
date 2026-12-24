import AppKit
import Combine
import Foundation
import ServiceManagement

@MainActor
public final class Model: ObservableObject {
    public enum Page: String, CaseIterable, Sendable { case overview, agents, awake, alerts, updates, advanced }
    public enum ShortcutUse: UInt32, Sendable { case panel = 1, timer = 2 }

    @Published public private(set) var state = PanelState()
    @Published public private(set) var report: Report?
    @Published public private(set) var history = History()
    @Published public private(set) var toolIsOutdated = false
    @Published public private(set) var busyAgents: Set<String> = []
    @Published public private(set) var panelOpen = false
    @Published public private(set) var automations: [String] = []
    @Published public private(set) var checkingForUpdate = false
    @Published private var updateAnswer: Updates.Answer?
    @Published public var page = Page.overview
    @Published public private(set) var opensAtLogin = false
    @Published public var choosingTime = false
    @Published public var chosenTime = Date()

    public let preferences: Preferences
    public let language: Language
    public let appVersion: String
    private let tool: Tool?
    public var openSetup: () -> Void = {}
    public var openPanel: () -> Void = {}
    public var openSettings: () -> Void = {}
    public var closePanel: () -> Void = {}
    private let shortcuts = Shortcuts()
    private var subscriptions: Set<AnyCancellable> = []
    private var answered: Report?  // what the tool said last; `report` is that with the pending changes on top
    private var pending: [Change] = []
    private var changes = 0
    @Published public private(set) var askingForPassword = false
    var explain: (String, String) -> Void = { Model.alert($0, $1) }
    private var lastReport: Report?  // the one before, to notice what changed
    private var ticker: Foundation.Timer?
    private var leases: DispatchSourceFileSystemObject?
    private var refreshing = false
    private var refreshAgain = false
    private var failed = false
    private var noticed = PanelState.Noticed()
    private var finished = Finished()
    private var away = Away()
    private var quiet = Quiet()
    private var waiting = Waiting()
    private var leftWith: Surroundings.Moment?
    private var holding: NSObjectProtocol?
    private lazy var connection = Connection()
    private var lid: LidWatch?
    private var settingsOpen = false
    private var lastRefresh: ContinuousClock.Instant?  // not Date: the wall clock can be set back
    private var lastCommand: Task<Void, Never>?

    /// A click shows at once and stays, until a report that was asked for after its command has ended takes over.
    /// Any earlier one may still tell the old state, and the switch would jump back and forth.
    private struct Change {
        let id: Int
        let agent: String?
        let apply: (inout Report) -> Void
        var ended = false
    }

    /// Shows a fixed state; for drawing the panel and the settings to files.
    public init(
        fixed state: PanelState, choosingTime: Date? = nil, report: Report? = nil, history: History = History(),
        preferences: Preferences, language: Language, appVersion: String = "0.1.0"
    ) {
        tool = nil
        self.language = language
        self.preferences = preferences
        self.appVersion = appVersion
        self.state = state
        self.report = report
        self.history = history
        self.choosingTime = choosingTime != nil
        chosenTime = choosingTime ?? Date()
    }

    public init(tool: Tool, preferences: Preferences, language: Language) {
        self.tool = tool
        self.language = language
        self.preferences = preferences
        appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
        opensAtLogin = SMAppService.mainApp.status == .enabled
        preferences.$iconText.dropFirst().receive(on: RunLoop.main).sink { [weak self] _ in self?.showReport() }
            .store(in: &subscriptions)
        // The views watch the model; what they show from the preferences has to reach them through it.
        preferences.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &subscriptions)
        language.$choice.dropFirst().receive(on: RunLoop.main).sink { [weak self] _ in
            self?.objectWillChange.send()
            self?.showReport()
            self?.refresh()  // also when the state is a failure, which is worded there
        }
        .store(in: &subscriptions)
        refresh()
        lid = LidWatch { [weak self] sleeps in self?.lidClosed(sleeps: sleeps) }
        let ticker = Foundation.Timer(timeInterval: 5, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
        ticker.tolerance = 1
        RunLoop.main.add(ticker, forMode: .common)
        self.ticker = ticker
    }

    /// Every 5 seconds: count down locally, and ask the tool again now and then (often while the panel is open).
    private func tick() {
        notice()
        showReport()
        if leases == nil { watchLeases() }
        let due: Duration = .seconds(panelOpen || settingsOpen || someoneWaits ? 4 : 30)
        if lastRefresh.map({ $0.duration(to: .now) >= due }) ?? true { refresh() }
        let day: TimeInterval = 24 * 3600
        if preferences.checksDaily, preferences.checkedAt.map({ abs($0.timeIntervalSinceNow) >= day }) ?? true {
            checkForUpdate()
        }
    }

    /// An answer shows in the report before any file changes, so look often enough to notice.
    private var someoneWaits: Bool { lastReport?.working.contains { !$0.waiting.isEmpty } ?? false }

    /// `state` can also say that the tool did not answer; that is not to be painted over.
    private func showReport() {
        guard let report, !failed else { return }
        show(PanelState(report, noticed, iconText: preferences.iconText))
    }

    /// Agents that start or stop change this folder, so the icon follows at once.
    private func watchLeases() {
        guard let tool else { return }
        let descriptor = open(tool.home.appendingPathComponent("leases").path, O_EVTONLY)
        guard descriptor >= 0 else { return }
        let source = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: descriptor, eventMask: [.write, .delete, .rename], queue: .main)
        source.setEventHandler { [weak self, weak source] in
            let gone = source.map { !$0.data.isDisjoint(with: [.delete, .rename]) } ?? true
            MainActor.assumeIsolated {
                if gone {
                    self?.leases?.cancel()  // uninstalled or replaced: look for the folder again
                    self?.leases = nil
                }
                self?.refresh()
            }
        }
        source.setCancelHandler { close(descriptor) }
        source.resume()
        leases = source
    }

    public func panelOpened(_ open: Bool) {
        panelOpen = open
        if open {
            if tool != nil { opensAtLogin = SMAppService.mainApp.status == .enabled }
            refresh()
        } else {
            choosingTime = false
        }
    }

    public func refresh() {
        guard let tool else { return }
        if refreshing {
            refreshAgain = true
            return
        }
        refreshing = true
        lastRefresh = .now
        let withHistory = settingsOpen
        let settled = Set(pending.filter(\.ended).map(\.id))
        Task.detached(priority: .utility) {
            var answer = Answer()
            if !tool.installed {
                answer.failure = .notSetUp
                answer.report = try? tool.setUpReport()  // which agents there are to choose from
            } else {
                do {
                    answer.report = try tool.report()
                    if withHistory { answer.history = try? tool.history() }
                } catch is Tool.OtherVersion {
                    answer.outdated = true
                    answer.failure = PanelState(
                        failure: tr("Update needed"), detail: tr("The tool is older than the app"), step: .updateTool)
                    answer.report = try? tool.setUpReport()
                } catch {
                    answer.failure = PanelState(failure: tr("No answer from agent-awake"), detail: tr("Trying again"))
                }
            }
            await self.finish(answer, settled)
        }
    }

    private struct Answer: Sendable {
        var report: Report?
        var history: History?
        var failure: PanelState?
        var outdated = false
    }

    private func finish(_ answer: Answer, _ settled: Set<Int>) {
        defer {
            refreshing = false
            if refreshAgain {
                refreshAgain = false
                refresh()
            }
        }
        if answer.report == nil && pending.contains(where: { !$0.ended }) { return }  // it is being changed right now
        if let new = answer.report, answer.failure == nil {
            if let lastReport, busyAgents.isEmpty { tell(News.between(lastReport, new)) }
            if new.settings.enabled {
                let before = lastReport?.working ?? []
                finished.update(before, new.working, now: Date())
                if new.working.isEmpty, before.contains(where: Finished.wasGivenUp) { quiet.forget() }
            } else {
                finished = Finished()
            }
            noticed.finished = finished.agents
            lastReport = new
        }
        answered = answer.report
        pending.removeAll { settled.contains($0.id) }
        showChanges()
        if let history = answer.history, history != self.history { self.history = history }
        failed = answer.failure != nil
        toolIsOutdated = answer.outdated || (!failed && answer.report.map { $0.version != appVersion } ?? false)
        if let failure = answer.failure { show(failure) } else { showReport() }
    }

    private func showChanges() {
        var new = answered
        if new != nil { for change in pending { change.apply(&new!) } }
        if new != report { report = new }
        let busy = Set(pending.compactMap(\.agent))
        if busy != busyAgents { busyAgents = busy }
        showReport()
    }

    private func tell(_ news: [News]) {
        for item in news {
            let wanted: Bool
            switch item {
            case .done: wanted = preferences.tellWhenDone
            case .letSleep: wanted = preferences.tellPower
            case .silent: wanted = preferences.tellSilent
            case .waiting: wanted = preferences.tellWaiting
            case .offline: wanted = preferences.tellOffline
            case .back: wanted = preferences.tellSummary
            }
            if wanted { Alerts.tell(item) }
        }
    }

    private func show(_ new: PanelState) {
        if new != state { state = new }
    }

    /// One command after the other, so that the last click is the one that counts.
    /// `apply` is what the command will have changed once it is done.
    private func perform(
        _ work: @escaping @Sendable (Tool) throws -> Void, agent: String? = nil, apply: ((inout Report) -> Void)? = nil,
        then: @escaping @MainActor (Bool) -> Void = { _ in }
    ) {
        guard let tool else { return }
        changes += 1
        let id = changes
        if let apply {
            pending.append(Change(id: id, agent: agent, apply: apply))
            showChanges()
        }
        let previous = lastCommand
        lastCommand = Task.detached(priority: .userInitiated) {
            await previous?.value
            var problem: String?
            do {
                try work(tool)
            } catch {
                problem = (error as? Tool.Failure)?.message ?? error.localizedDescription
            }
            await self.ended(id, problem)
            await then(problem == nil)
            await self.refresh()
        }
    }

    /// After a failure the switch goes back at once, and the reason follows.
    private func ended(_ id: Int, _ problem: String?) {
        if let place = pending.firstIndex(where: { $0.id == id }) { pending[place].ended = true }
        guard let problem else { return }
        pending.removeAll { $0.id == id }
        showChanges()
        Task { explain(tr("agent-awake could not do that"), problem) }
    }

    private func perform(_ arguments: [String]) { perform({ try $0.run(arguments) }) }

    // -- timer

    public func press(_ chip: PanelState.Chip) {
        if state.chip == chip {
            stopTimer()
        } else if let length = chip.length {
            choosingTime = false
            perform(["timer", length])
        } else {
            choosingTime.toggle()
            suggestTime()
        }
    }

    /// The next full hour that is at least an hour away.
    public func suggestTime() {
        let later = Date().addingTimeInterval(3600)
        chosenTime = Calendar.current.nextDate(
            after: later, matching: DateComponents(minute: 0), matchingPolicy: .nextTime) ?? later
    }

    public func startUntilChosenTime() {
        choosingTime = false
        perform(["timer", PanelState.clock(chosenTime)])
    }

    public func stopTimer() {
        choosingTime = false
        perform(["timer", "off"])
    }

    public func startOrStopOneHour() {
        if report?.timer != nil { stopTimer() } else { perform(["timer", "1h"]) }
    }

    // -- settings of the tool

    private func set(_ key: String, _ value: String, _ apply: @escaping (inout Report) -> Void) {
        perform({ try $0.run(["config", key, value]) }, apply: apply)
    }

    public func setEnabled(_ on: Bool) {
        choosingTime = false
        set("enabled", "\(on)") {
            $0.settings.enabled = on
            if !on { $0.timer = nil }
        }
    }

    public func setKeepDisplayOn(_ on: Bool) { set("keep_display_on", "\(on)") { $0.settings.keepDisplayOn = on } }

    public func setClosedLid(_ on: Bool) {
        set("closed_lid", "\(on)") { $0.settings.closedLid = on }
    }

    /// macOS asks for an administrator's password in its own window. Closing that is not a failure.
    /// Not in line with the other commands: they need not wait until somebody has typed it.
    public func setLidGuard(_ on: Bool) {
        guard let tool, !askingForPassword else { return }
        askingForPassword = true
        let why =
            on
            ? tr("Agent Awake wants to keep your closed Mac awake when a display is plugged in or out.")
            : tr("Agent Awake wants to take back this permission.")
        Task.detached(priority: .userInitiated) {
            var problem: String?
            do {
                try tool.run(["lid-guard", on ? "allow" : "remove", "--prompt", why], timeout: 180)
            } catch {
                problem = (error as? Tool.Failure)?.message ?? error.localizedDescription
            }
            await self.passwordAsked(problem)
        }
    }

    private func passwordAsked(_ problem: String?) {
        askingForPassword = false
        refresh()
        guard let problem, !problem.contains("cancelled") else { return }
        Task { explain(tr("agent-awake could not do that"), problem) }
    }

    public func setWaitMinutes(_ minutes: Int) {
        set("wait_minutes", "\(minutes)") { $0.settings.waitMinutes = minutes }
    }

    public func setLowBattery(_ percent: Int) {
        set("low_battery_percent", "\(percent)") { $0.settings.lowBatteryPercent = percent }
    }

    public func setOnlyWhileCharging(_ on: Bool) {
        set("only_while_charging", "\(on)") { $0.settings.onlyWhileCharging = on }
    }

    // -- agents

    public func setAgent(_ id: String, _ on: Bool) { change(id, on ? ["install", "--agent", id] : ["uninstall", "--agent", id]) }

    public func replaceOlderSetup(_ id: String) {
        let sure = Self.ask(
            tr("Replace the older setup?"), tr("Two copies would work against each other. The older hooks are backed up first."),
            [tr("Replace"), tr("Cancel")])
        if sure == 0 { change(id, ["install", "--agent", id, "--replace-other-copy"]) }
    }

    private func change(_ id: String, _ arguments: [String]) {
        guard !busyAgents.contains(id) else { return }
        let on = arguments[0] == "install"
        perform({ try $0.setUp(arguments) }, agent: id, apply: { report in
            guard let place = report.agents.firstIndex(where: { $0.id == id }) else { return }
            report.agents[place].installed = on
            if on { report.agents[place].otherCopy = false }
        })
    }

    public func help(_ help: SettingsState.AgentCard.Help, _ id: String) {
        switch help {
        case .replaceOlder: replaceOlderSetup(id)
        case .openCodex: Self.openCodex()
        case .copy(let command): Self.copy(command)
        case .showFile(let path): NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
        }
    }

    static func openCodex() {
        if let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.openai.codex") {
            NSWorkspace.shared.openApplication(at: app, configuration: NSWorkspace.OpenConfiguration())
        } else {
            alert(tr("The Codex app is not on this Mac"), tr("In Terminal, run codex, type /hooks and trust the hooks."))
        }
    }

    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    /// The blue button of the panel.
    public func take(_ step: PanelState.Step) {
        switch step {
        case .setUp: openSetup()
        case .review: show(.agents)
        case .updateTool: updateTool()
        }
    }

    // -- what goes on over time

    private func notice() {
        let now = Date(), idle = Surroundings.idleTime
        let left = away.update(idle: idle, now: now)
        if let left {
            userIsBack(left, now)
            finished.userIsBack(now: now)
        }
        if away.lastSeen.map({ now.timeIntervalSince($0) < Away.recent }) ?? false { leftWith = Surroundings.Moment() }
        finished.expire(now: now, away: away.isAway(now: now))
        guard let lastReport, !failed, lastReport.settings.enabled else {
            quiet.forget()
            holdForAutomation()
            noticed.offline = []
            return
        }
        let working = lastReport.working
        if let waiting = waiting.update(working.filter { !$0.waiting.isEmpty }, now: now) { tell([.waiting(waiting)]) }
        if quiet.update(working: !working.isEmpty, now: now) { runAutomation() }
        holdForAutomation()

        let before = noticed.offline
        noticed.offline = connection.offline(Set(working.map(\.agent)), asking: preferences.tellOffline, now: now)
        if before.isEmpty, let agent = working.first(where: { noticed.offline.contains($0.agent) }) {
            tell([.offline(agent: agent.title)])
        }
        noticed.finished = finished.agents
    }

    private func userIsBack(_ left: Date, _ now: Date) {
        guard preferences.tellSummary, let leftWith else { return }
        let done = finished.since(left), working = lastReport?.working.count ?? 0
        guard done + working > 0 else { return }
        let summary = Summary(
            away: Int(now.timeIntervalSince(left)), done: done, working: working, slept: leftWith.sleptSince,
            battery: leftWith.batteryUsed)
        noticed.summary = summary
        tell([.back(summary)])
    }

    public func dismissSummary() {
        noticed.summary = nil
        showReport()
    }

    private func lidClosed(sleeps: Bool) {
        guard !sleeps, state.awake, state.lidCovered else { return }
        playLidSound()
    }

    private var sound: NSSound?  // it stops when nobody holds it
    private func playLidSound() {
        guard !preferences.lidSound.isEmpty else { return }
        sound = NSSound(named: preferences.lidSound)
        sound?.play()
    }

    public func setLidSound(_ name: String) {
        preferences.lidSound = name
        playLidSound()
    }

    /// Without this the Mac could fall asleep in the two minutes between the last agent and the shortcut.
    private func holdForAutomation() {
        let needed = quiet.since != nil && !preferences.afterwards.isEmpty
        if needed, holding == nil {
            holding = ProcessInfo.processInfo.beginActivity(
                options: .idleSystemSleepDisabled, reason: "agent-awake: about to run a shortcut")
        } else if !needed, let holding {
            ProcessInfo.processInfo.endActivity(holding)
            self.holding = nil
        }
    }

    private func runAutomation() {
        let name = preferences.afterwards
        guard !name.isEmpty else { return }
        Task.detached { Automations.run(name) }
    }

    /// To the app in which the session runs.
    public func goTo(_ session: PanelState.Session) {
        closePanel()
        guard let app = session.pid.flatMap(Surroundings.app(of:)), let place = app.bundleURL else {
            return Self.alert(
                tr("Cannot tell where %@ runs", session.title), tr("Look for “%@” in your terminals and editors.", session.name))
        }
        NSWorkspace.shared.openApplication(at: place, configuration: NSWorkspace.OpenConfiguration())
    }

    // -- the window and the app itself

    public func show(_ page: Page) {
        self.page = page
        openSettings()
    }

    public func settingsOpened(_ open: Bool) {
        settingsOpen = open
        if open {
            if tool != nil { Task { automations = await Task.detached { Automations.names() }.value } }
            if tool != nil { opensAtLogin = SMAppService.mainApp.status == .enabled }
            refresh()
        }
    }

    /// The installed tool from the one inside this app; the hooks stay where they are.
    public func updateTool() {
        let agents = (report?.agents ?? []).filter(\.installed).flatMap { ["--agent", $0.id] }
        guard !agents.isEmpty else { return openSetup() }
        perform({ try $0.setUp(["install"] + agents) }, then: { _ in self.lastReport = nil })
    }

    public var newerVersion: String? {
        Updates.isNewer(preferences.newestVersion, than: appVersion) ? preferences.newestVersion : nil
    }

    public func checkForUpdate() {
        guard tool != nil, !checkingForUpdate else { return }
        checkingForUpdate = true
        preferences.checkedAt = Date()
        Task {
            let answer = await Updates.ask()
            checkingForUpdate = false
            updateAnswer = answer
            if case .newest(let version) = answer { preferences.newestVersion = version }
        }
    }

    public var updateNote: String {
        switch updateAnswer {
        case .nonePublished: return tr("No version has been published yet")
        case .noAnswer: return tr("GitHub did not answer. Try again later.")
        case .newest, nil: return ""
        }
    }

    public func openDownloadPage() { NSWorkspace.shared.open(Updates.page) }

    public func setNews(_ which: ReferenceWritableKeyPath<Preferences, Bool>, _ on: Bool) {
        preferences[keyPath: which] = on
        guard on, tool != nil else { return }
        Task {
            guard await !Alerts.ask() else { return }
            preferences[keyPath: which] = false
            Self.alert(
                tr("Notifications are not allowed"),
                tr("Open System Settings, then Notifications, and allow them for Agent Awake."))
        }
    }

    public func setShortcut(_ use: ShortcutUse, _ shortcut: Shortcut?) {
        let place: ReferenceWritableKeyPath<Preferences, Shortcut?> = use == .panel ? \.panelShortcut : \.timerShortcut
        let other = use == .panel ? preferences.timerShortcut : preferences.panelShortcut
        let free = shortcut == nil || shortcut != other
        let accepted = free && register(use, shortcut)
        preferences[keyPath: place] = accepted ? shortcut : nil
        if !accepted {
            register(use, nil)
            Self.alert(tr("These keys are taken"), tr("Another shortcut already uses %@. Choose others.", shortcut?.title ?? ""))
        }
    }

    public func registerShortcuts() {
        register(.panel, preferences.panelShortcut)
        register(.timer, preferences.timerShortcut)
    }

    @discardableResult
    private func register(_ use: ShortcutUse, _ shortcut: Shortcut?) -> Bool {
        guard tool != nil else { return true }
        return shortcuts.set(use.rawValue, shortcut) { [weak self] in
            if use == .panel { self?.openPanel() } else { self?.startOrStopOneHour() }
        }
    }

    public func resetSettings() {
        let sure = Self.ask(
            tr("Reset all settings?"), tr("Every setting goes back to what it was at first. Your agents stay set up."),
            [tr("Reset"), tr("Cancel")])
        guard sure == 0 else { return }
        preferences.reset()
        language.choose(nil)
        registerShortcuts()
        perform(["config", "reset"])
    }

    public func removeEverything() {
        let sure = Self.ask(
            tr("Remove Agent Awake from this Mac?"),
            tr("This takes out every hook, the watchdog and the settings. Your own hooks stay. Agents will no longer keep your Mac awake."),
            [tr("Remove"), tr("Cancel")])
        guard sure == 0 else { return }
        perform({ try $0.setUp(["uninstall"]) }, then: { done in
            guard done else { return }
            self.lastReport = nil
            if self.opensAtLogin { self.setOpensAtLogin(false) }
            Self.alert(tr("Agent Awake is removed"), tr("Quit it and move the app to the Trash to finish."))
        })
    }

    /// Quitting takes away the icon only, and that is easy to get wrong.
    public func quit() {
        if state.ready && state.enabled {
            switch Self.ask(
                tr("Agents will still keep your Mac awake"), tr("Quitting only removes the icon from the menu bar."),
                [tr("Quit"), tr("Turn Off and Quit"), tr("Cancel")])
            {
            case 0: break
            case 1:
                perform({ try $0.run(["config", "enabled", "false"]) }, then: { done in if done { NSApp.terminate(nil) } })
                return
            default: return
            }
        }
        NSApp.terminate(nil)
    }

    public func setOpensAtLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            Self.alert(tr("macOS did not change the login item"), error.localizedDescription)
        }
        opensAtLogin = SMAppService.mainApp.status == .enabled
        if on && SMAppService.mainApp.status == .requiresApproval {
            Self.alert(
                tr("macOS waits for your permission"),
                tr("Open System Settings, then General, then Login Items, and allow Agent Awake."))
        }
    }

    public func showLog() {
        guard let tool else { return }
        NSWorkspace.shared.open(
            [tool.log], withApplicationAt: URL(fileURLWithPath: "/System/Applications/Utilities/Console.app"),
            configuration: NSWorkspace.OpenConfiguration())
    }

    static func alert(_ title: String, _ text: String) { _ = ask(title, text, [tr("OK")]) }

    /// Which button was pressed, counted from 0.
    static func ask(_ title: String, _ text: String, _ buttons: [String]) -> Int {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.icon = Icon.tile(.awake, size: 64)
        for button in buttons { alert.addButton(withTitle: button) }
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
    }
}
