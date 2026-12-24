import AppKit
import SwiftUI

/// The settings: pages on the left, one of them on the right.
public struct SettingsView: View {
    @ObservedObject var model: Model
    @Environment(\.colorScheme) private var scheme
    private let showsOthers = State(initialValue: false)
    private let choosingTime = State(initialValue: false)
    private let recording = State<Model.ShortcutUse?>(initialValue: nil)
    private let copied = State<String?>(initialValue: nil)
    private let now: Date?
    private let calendar: Calendar

    /// `now` and `calendar` are for drawing the window to a file.
    public init(model: Model, now: Date? = nil, calendar: Calendar = .current) {
        self.model = model
        self.now = now
        self.calendar = calendar
    }

    private var palette: Palette { Palette(scheme) }
    private var settings: Report.Settings { model.report?.settings ?? Report.Settings() }
    private var state: SettingsState {
        model.report.map { SettingsState($0, model.history, now: now ?? Date(), calendar: calendar) } ?? SettingsState()
    }

    public var body: some View {
        let state = state
        HStack(spacing: 0) {
            sidebar(state)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    switch model.page {
                    case .overview: overview(state)
                    case .agents: agents(state)
                    case .awake: awake(state)
                    case .alerts: alerts
                    case .updates: updates
                    case .advanced: advanced
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .padding(EdgeInsets(top: 24, leading: 26, bottom: 28, trailing: 26))
            }
            .id(model.page)  // every page starts at its top
        }
        .font(.system(size: 13))
        .frame(width: SettingsWindow.size.width, height: SettingsWindow.size.height)
        .background(palette.window)
    }

    // -- the pages on the left

    private func sidebar(_ state: SettingsState) -> some View {
        VStack(spacing: 1) {
            page(.overview, tr("Overview"))
            page(.agents, tr("Agents"), badge: state.problems)
            page(.awake, tr("Staying Awake"))
            page(.alerts, tr("Menu Bar and Alerts"))
            page(.updates, tr("Updates"), badge: model.newerVersion != nil || model.toolIsOutdated ? 1 : 0)
            page(.advanced, tr("Advanced"))
            Spacer()
            language
        }
        .padding(EdgeInsets(top: 46, leading: 10, bottom: 12, trailing: 10))
        .frame(width: 200)
        .background(palette.side)
        .overlay(alignment: .trailing) { palette.line.frame(width: 1) }
    }

    /// In sight on every page: whoever ends up in a language they cannot read finds the globe.
    private var language: some View {
        HStack(spacing: 8) {
            Globe().stroke(style: StrokeStyle(lineWidth: 1.2, lineCap: .round)).frame(width: 16, height: 16)
                .foregroundColor(palette.muted).accessibilityHidden(true)
            Choice(
                title: tr("Language"), value: model.language.choice,
                options: [(nil, tr("Same as the Mac"))] + model.language.codes.map { ($0, Language.name($0)) },
                set: model.language.choose, width: 127)
        }
        .padding(.leading, 9)
    }

    private func page(_ page: Model.Page, _ title: String, badge: Int = 0) -> some View {
        let current = model.page == page
        return Button { model.page = page } label: {
            HStack(spacing: 9) {
                PageIcon(page: page).stroke(style: StrokeStyle(lineWidth: 1.4, lineCap: .round, lineJoin: .round))
                    .frame(width: 16, height: 16)
                Text(title).lineLimit(1)
                Spacer(minLength: 0)
                if badge > 0 {
                    Text("\(badge)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(scheme == .dark ? Color(hex: 0x221500) : .white)
                        .frame(minWidth: 17, minHeight: 17)
                        .background(Capsule().fill(palette.warning))
                        .accessibilityLabel(tr("%ld need attention", badge))
                }
            }
        }
        .buttonStyle(PageButton(current: current))
        .accessibilityAddTraits(current ? .isSelected : [])
    }

    // -- Overview

    @ViewBuilder private func overview(_ state: SettingsState) -> some View {
        hero
        day(state)
        if !state.week.isEmpty {
            box {
                row(tr("This week")) { Text(state.week) }
                row(tr("Slept while an agent worked"), state.lastSleep, first: false) {
                    Text(state.sleeps == 0 ? tr("Never") : state.sleeps == 1 ? tr("1 time") : tr("%ld times", state.sleeps))
                }
            }
            .padding(.top, 12)
        }
        if state.connected {
            section(tr("With your settings"))
            outcomes(state)
        }
    }

    private var hero: some View {
        HStack(spacing: 22) {
            Image(nsImage: Icon.tile(model.state.look, size: 84)).shadow(color: .black.opacity(0.25), radius: 1.5, y: 1)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(model.state.title)
                        .font(.system(size: 22, weight: .bold))
                        .foregroundColor(model.state.warning ? palette.warning : .primary)
                    Text(model.state.detail).font(.system(size: 14)).foregroundColor(palette.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                if model.state.enabled {
                    heroActions.padding(.top, 12)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Switch("Agent Awake", model.state.enabled) { model.setEnabled($0) }.disabled(!model.state.ready)
        }
        .padding(.bottom, 18)
    }

    @ViewBuilder private var heroActions: some View {
        if let step = model.state.step {
            Button(step == .review ? tr("Review Agents") : step.title) { model.take(step) }.buttonStyle(FillButton(.main))
        } else {
            HStack(spacing: 6) {
                Text(tr("Stay awake for")).font(.system(size: 12)).foregroundColor(palette.muted).fixedSize()
                    .padding(.trailing, 2)
                ForEach(PanelState.Chip.allCases, id: \.self) { chip in
                    let selected = model.state.chip == chip
                    Button(chip.title) {
                        if chip == .until && !selected {
                            model.suggestTime()
                            choosingTime.wrappedValue = true
                        } else {
                            model.press(chip)
                        }
                    }
                    .buttonStyle(FillButton(selected ? .main : .plain))
                    .accessibilityAddTraits(selected ? .isSelected : [])
                    .popover(isPresented: chip == .until ? choosingTime.projectedValue : .constant(false)) {
                        TimePicker(model: model) {
                            choosingTime.wrappedValue = false
                            model.startUntilChosenTime()
                        }
                        .font(.system(size: 13)).frame(width: 210).padding(14)
                    }
                }
            }
            .disabled(!model.state.ready)
        }
    }

    private func day(_ state: SettingsState) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(tr("What kept your Mac awake today")).fontWeight(.bold)
                Spacer()
                Text(state.today).font(.system(size: 12)).foregroundColor(palette.muted)
            }
            .padding(.bottom, 10)
            if state.lanes.isEmpty {
                small(tr("Nothing yet. The day fills in as your agents work.")).padding(EdgeInsets(top: 4, leading: 0, bottom: 8, trailing: 0))
            } else {
                ForEach(state.lanes) { lane in
                    laneRow(Text(lane.title), Text(lane.total).foregroundColor(palette.muted)) {
                        GeometryReader { space in
                            ZStack(alignment: .leading) {
                                RoundedRectangle(cornerRadius: 5).fill(palette.fill)
                                ForEach(Array(lane.bars.enumerated()), id: \.offset) { _, bar in
                                    RoundedRectangle(cornerRadius: 5).fill(palette.lanes[lane.color])
                                        .frame(width: max(3, (bar.to - bar.from) * space.size.width))
                                        .offset(x: bar.from * space.size.width)
                                }
                            }
                            .clipShape(RoundedRectangle(cornerRadius: 5))
                        }
                        .frame(height: 14)
                    }
                    .frame(height: 27)
                    .accessibilityElement(children: .combine)
                }
                laneRow(Text(""), Text("")) {
                    HStack(spacing: 0) {
                        ForEach(0..<5) { index in
                            Text("\(index * 6):00")
                            if index < 4 { Spacer(minLength: 0) }
                        }
                    }
                }
                .font(.system(size: 11)).foregroundColor(palette.faint).padding(.top, 3).accessibilityHidden(true)
            }
        }
        .padding(EdgeInsets(top: 13, leading: 14, bottom: 10, trailing: 14))
        .modifier(Card())
    }

    private func laneRow(_ left: Text, _ right: Text, @ViewBuilder _ middle: () -> some View) -> some View {
        HStack(spacing: 10) {
            left.lineLimit(1).truncationMode(.tail).frame(width: 88, alignment: .leading)
            middle()
            right.monospacedDigit().lineLimit(1).fixedSize().frame(width: 76, alignment: .trailing)
        }
    }

    private func outcomes(_ state: SettingsState) -> some View {
        HStack(alignment: .top, spacing: 10) {
            ForEach(Array(state.outcomes.enumerated()), id: \.offset) { _, outcome in
                VStack(spacing: 0) {
                    MiniLaptop(awake: outcome.awake, shut: outcome.lidShut).padding(.bottom, 9)
                    small(outcome.what).multilineTextAlignment(.center).frame(minHeight: 34, alignment: .top)
                    HStack(spacing: 5) {
                        Circle().fill(outcome.awake ? palette.green : palette.faint).frame(width: 7, height: 7)
                        Text(outcome.result).fontWeight(.semibold).lineLimit(1).fixedSize()
                    }
                }
                .padding(EdgeInsets(top: 14, leading: 10, bottom: 12, trailing: 10))
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                .modifier(Card())
                .accessibilityElement(children: .combine)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    // -- Agents

    @ViewBuilder private func agents(_ state: SettingsState) -> some View {
        title(tr("Agents"), tr("Each one tells Agent Awake when it starts and stops working."))
        if state.nothingSetUp {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(tr("No agent is set up")).fontWeight(.bold)
                    Text(tr("Agent Awake cannot tell when they work."))
                }
                Spacer()
                Button(tr("Set Up Agents…")) { model.take(.setUp) }.buttonStyle(FillButton(.main))
            }
            .padding(EdgeInsets(top: 12, leading: 14, bottom: 12, trailing: 14))
            .background(RoundedRectangle(cornerRadius: 10).fill(palette.warningFill))
            .padding(.bottom, 12)
        }
        if !state.agents.isEmpty {
            box { ForEach(state.agents) { agentRow($0, first: $0.id == state.agents.first?.id) } }
        }
        if !state.others.isEmpty {
            Button(
                showsOthers.wrappedValue ? tr("Hide the others") : state.others.count == 1
                        ? tr("Show 1 more that is not on this Mac")
                        : tr("Show %ld more that are not on this Mac", state.others.count)
            ) { showsOthers.wrappedValue.toggle() }
                .buttonStyle(LinkButton()).font(.system(size: 12))
                .padding(EdgeInsets(top: 7, leading: 2, bottom: 0, trailing: 2))
            if showsOthers.wrappedValue {
                box {
                    ForEach(state.others, id: \.self) { name in
                        line(first: name == state.others.first) {
                            Monogram(text: SettingsState.monogram(name), live: false)
                            Text(name)
                            Spacer()
                            small(tr("Not on this Mac"))
                        }
                        .opacity(0.5)
                    }
                }
                .padding(.top, 7)
            }
        }
        section(tr("Or without this window"))
        box {
            row(tr("Let an agent do it"), tr("Copies a prompt. Your agent shows what would change, then installs.")) {
                Button(copied.wrappedValue == "prompt" ? tr("Copied") : tr("Copy Prompt")) {
                    Model.copy(SetupState.prompt)
                    copied.wrappedValue = "prompt"
                }
                .buttonStyle(FillButton())
            }
        }
    }

    private func agentRow(_ agent: SettingsState.AgentCard, first: Bool) -> some View {
        let busy = model.busyAgents.contains(agent.id)
        return line(first: first) {
            Monogram(text: agent.monogram, live: agent.live)
            VStack(alignment: .leading, spacing: 0) {
                Text(agent.title).frame(minHeight: 18)
                if busy {
                    small(agent.on ? tr("Setting up…") : tr("Removing…"))
                } else {
                    small(agent.status, agent.bad ? palette.warning : palette.muted)
                }
            }
            Spacer(minLength: 0)
            if !agent.today.isEmpty && agent.help == nil { small(tr("%@\ntoday", agent.today)).multilineTextAlignment(.trailing) }
            if let help = agent.help {
                Button(copied.wrappedValue == agent.id ? tr("Copied") : name(help)) {
                    model.help(help, agent.id)
                    if case .copy = help { copied.wrappedValue = agent.id }
                }
                .buttonStyle(FillButton(help == .openCodex ? .main : .plain))
                .disabled(busy)
            }
            Switch(agent.title, agent.on) { model.setAgent(agent.id, $0) }.disabled(busy)
        }
    }

    private func lidGuard(_ permission: String) -> some View {
        let takeBack = permission == "yes" || (permission != "no" && !settings.closedLid)
        let detail: String
        switch permission {
        case "no": detail = tr("macOS sends a closed Mac to sleep at that moment. An administrator has to allow this once.")
        case "yes" where settings.closedLid:
            detail = tr("An administrator allowed it. While an agent works or a timer runs, and a display is connected or the lid is closed, choosing Sleep does nothing.")
        case "yes": detail = tr("Allowed, but it does nothing while the setting above is off.")
        default: detail = tr("It does not run, or is from another version. Allow it again.")
        }
        return row(tr("Also when a display is plugged in or out"), detail, first: false) {
            Button(takeBack ? tr("Remove…") : permission == "no" ? tr("Allow…") : tr("Allow Again…")) {
                model.setLidGuard(!takeBack)
            }
            .buttonStyle(FillButton())
            .disabled(model.askingForPassword)
        }
        .disabled(!settings.closedLid && permission == "no")
    }

    private func name(_ help: SettingsState.AgentCard.Help) -> String {
        switch help {
        case .replaceOlder: return tr("Replace…")
        case .openCodex: return tr("Open Codex")
        case .copy: return tr("Copy")
        case .showFile: return tr("Show File")
        }
    }

    // -- Staying Awake

    @ViewBuilder private func awake(_ state: SettingsState) -> some View {
        title(tr("Staying Awake"), tr("What happens while an agent works or a timer runs."))
        outcomes(state)
        section(tr("While an agent works"))
        box {
            row(tr("Keep the display on"), tr("Otherwise it turns off as usual while the Mac stays awake.")) {
                Switch(tr("Keep the display on"), settings.keepDisplayOn) { model.setKeepDisplayOn($0) }
            }
            row(
                tr("Keep awake with the lid closed"), tr("Experimental. Give a closed Mac air: it gets warm."), first: false
            ) {
                Switch(tr("Keep awake with the lid closed"), settings.closedLid) { model.setClosedLid($0) }
            }
            if let permission = model.report?.lidGuard { lidGuard(permission) }
            row(
                tr("When the last agent is done, let the Mac sleep"),
                tr("Leave a gap if you often send the next task right after."), first: false
            ) {
                Choice(
                    title: tr("Sleep delay"), value: settings.waitMinutes,
                    options: [(0, tr("Right away")), (5, tr("After 5 min")), (15, tr("After 15 min")), (30, tr("After 30 min"))],
                    set: model.setWaitMinutes)
            }
        }
        .disabled(!canChange)
        box {
            row(
                tr("Play a sound when the lid closes"),
                model.preferences.lidSound.isEmpty
                    ? tr("So that you hear whether the Mac stays awake.")
                    : tr("It tells you that the Mac stays awake. No sound: it goes to sleep.")
            ) {
                Choice(
                    title: tr("Play a sound when the lid closes"), value: model.preferences.lidSound,
                    options: [("", tr("No sound"))] + Preferences.lidSounds.map { ($0, $0) }, set: model.setLidSound)
            }
            .disabled(!settings.closedLid)
            row(
                tr("When every agent is done, run a shortcut"), tr("One of your own from the Shortcuts app, two minutes later."),
                first: false
            ) {
                Choice(
                    title: tr("When every agent is done, run a shortcut"), value: model.preferences.afterwards,
                    options: automations) { model.preferences.afterwards = $0 }
            }
        }
        .padding(.top, 10)
        section(tr("Battery and heat"))
        box {
            row(tr("Let the Mac sleep when the battery is at"), tr("It goes on when you connect the charger.")) {
                Choice(
                    title: tr("Battery limit"), value: settings.lowBatteryPercent,
                    options: [5, 10, 20, 30, 50].map { ($0, "\($0)%") }, set: model.setLowBattery)
            }
            row(tr("Only stay awake while charging"), tr("On battery, your Mac sleeps as if no agent worked."), first: false) {
                Switch(tr("Only stay awake while charging"), settings.onlyWhileCharging) { model.setOnlyWhileCharging($0) }
            }
        }
        .disabled(!canChange)
        foot(tr("When macOS reports critical heat, the Mac may always sleep. This cannot be turned off."))
    }

    private var automations: [(String, String)] {
        let chosen = model.preferences.afterwards
        let names = model.automations + (chosen.isEmpty || model.automations.contains(chosen) ? [] : [chosen])
        return [("", tr("None"))] + names.map { ($0, $0.count > 28 ? $0.prefix(27) + "…" : $0) }
    }

    /// The tool is there and understands this app.
    private var canChange: Bool { model.state.ready || !model.state.enabled }

    // -- Menu Bar and Alerts

    @ViewBuilder private var alerts: some View {
        let preferences = model.preferences
        title(tr("Menu Bar and Alerts"), tr("What you see of Agent Awake, and when it speaks up."))
        section(tr("Menu bar"), first: true)
        box {
            row(tr("Next to the icon")) {
                Choice(
                    title: tr("Next to the icon"), value: preferences.iconText,
                    options: Preferences.IconText.allCases.map { ($0, $0.title) }) { preferences.iconText = $0 }
            }
            row(tr("Panel colours"), first: false) {
                Choice(
                    title: tr("Panel colours"), value: preferences.look,
                    options: Preferences.Look.allCases.map { ($0, $0.title) }) { preferences.look = $0 }
            }
            row(tr("Open at login"), first: false) {
                Switch(tr("Open at login"), model.opensAtLogin) { model.setOpensAtLogin($0) }
            }
        }
        section(tr("Notifications"))
        box {
            news(tr("An agent is waiting for you"), tr("It needs an approval or an answer. Claude Code only, so far."), \.tellWaiting, first: true)
            news(tr("All agents are done"), tr("So you can come back or close the lid."), \.tellWhenDone)
            news(tr("An agent has no connection"), tr("Asks its service once a minute while it works, without your account."), \.tellOffline)
            news(tr("What happened while you were away"), tr("When you come back after 10 minutes or more."), \.tellSummary)
            news(tr("Battery or heat let the Mac sleep"), tr("An agent was still working."), \.tellPower)
            news(tr("An agent stopped reporting"), tr("Its hooks were removed, or it waits for your OK."), \.tellSilent)
        }
        foot(tr("macOS asks for permission the first time you turn one on."))
        section(tr("Keyboard shortcuts"))
        box {
            row(tr("Show the panel")) { shortcut(tr("Show the panel"), .panel, preferences.panelShortcut) }
            row(tr("Start or stop a one hour timer"), first: false) {
                shortcut(tr("Start or stop a one hour timer"), .timer, preferences.timerShortcut)
            }
        }
        foot(tr("Press ⌫ while recording to remove a shortcut."))
    }

    private func news(
        _ title: String, _ detail: String, _ which: ReferenceWritableKeyPath<Preferences, Bool>, first: Bool = false
    ) -> some View {
        row(title, detail, first: first) {
            Switch(title, model.preferences[keyPath: which]) { model.setNews(which, $0) }
        }
    }

    private func shortcut(_ title: String, _ use: Model.ShortcutUse, _ value: Shortcut?) -> some View {
        let active = recording.wrappedValue == use
        return Button(active ? tr("Press keys…") : value?.title ?? tr("Record")) { recording.wrappedValue = active ? nil : use }
            .buttonStyle(KeyButton(active: active))
            .accessibilityLabel(title)
            .accessibilityValue(value?.title ?? tr("None"))
            .background { if active { KeyReader { heard($0, for: use) } } }
    }

    private func heard(_ event: NSEvent, for use: Model.ShortcutUse) {
        let plain = event.modifierFlags.isDisjoint(with: [.command, .option, .control])
        if plain && event.keyCode == 53 {  // Esc
            recording.wrappedValue = nil
        } else if plain && event.keyCode == 51 {  // ⌫
            recording.wrappedValue = nil
            model.setShortcut(use, nil)
        } else if let shortcut = Shortcut(
            keyCode: event.keyCode, flags: event.modifierFlags, characters: event.charactersIgnoringModifiers)
        {
            recording.wrappedValue = nil
            model.setShortcut(use, shortcut)
        }
    }

    // -- Updates

    @ViewBuilder private var updates: some View {
        let newer = model.newerVersion
        title(tr("Updates"))
        HStack(spacing: 22) {
            Image(nsImage: Icon.tile(.awake, size: 64)).shadow(color: .black.opacity(0.25), radius: 1.5, y: 1)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(newer.map { tr("Version %@ is available", $0) } ?? "Agent Awake \(model.appVersion)")
                    .font(.system(size: 18, weight: .bold))
                Text(newer != nil ? tr("You have %@", model.appVersion) : versionNote)
                    .font(.system(size: 14)).foregroundColor(palette.muted)
            }
            Spacer(minLength: 0)
            if newer != nil {
                Button(tr("Open Download Page")) { model.openDownloadPage() }.buttonStyle(FillButton(.main))
            } else {
                Button(tr("Check Now")) { model.checkForUpdate() }.buttonStyle(FillButton()).disabled(model.checkingForUpdate)
            }
        }
        .padding(EdgeInsets(top: 14, leading: 0, bottom: 18, trailing: 0))
        box {
            row(tr("Look for new versions once a day"), tr("Asks GitHub for the newest version number. Sends nothing about you.")) {
                Switch(tr("Look for new versions once a day"), model.preferences.checksDaily) {
                    model.preferences.checksDaily = $0
                    if $0 { model.checkForUpdate() }
                }
            }
        }
        foot(tr("This build has no Apple signature, so it cannot replace itself. You download the new one."))
        if model.toolIsOutdated {
            section(tr("Installed tool"))
            box {
                row(tr("The tool is older than the app"), tr("Your agents still use the older one.")) {
                    Button(tr("Update the Tool")) { model.updateTool() }.buttonStyle(FillButton(.main))
                }
            }
        }
    }

    private var versionNote: String {
        if model.checkingForUpdate { return tr("Asking GitHub…") }
        if !model.updateNote.isEmpty { return model.updateNote }
        return model.preferences.newestVersion == nil ? tr("Not checked yet") : tr("This is the newest version")
    }

    // -- Advanced

    @ViewBuilder private var advanced: some View {
        title(tr("Advanced"))
        box {
            row(tr("Log"), tr("What happened and when. No prompts, no commands.")) {
                Button(tr("Show")) { model.showLog() }.buttonStyle(FillButton())
            }
        }
        .padding(.top, 12)
        section(tr("Start over"))
        box {
            row(tr("Reset all settings"), tr("Your agents stay set up.")) {
                Button(tr("Reset…")) { model.resetSettings() }.buttonStyle(FillButton())
            }
            row(
                tr("Remove Agent Awake from this Mac"), tr("Takes out every hook and the watchdog. Your own hooks stay."),
                first: false
            ) {
                Button(tr("Remove…")) { model.removeEverything() }.buttonStyle(FillButton(.risky))
            }
        }
        .disabled(!canChange)
    }

    // -- pieces

    private func title(_ text: String, _ detail: String = "") -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(text).font(.system(size: 20, weight: .bold)).frame(height: 24).accessibilityAddTraits(.isHeader)
            if !detail.isEmpty { Text(detail).foregroundColor(palette.muted).padding(.bottom, 18) }
        }
    }

    private func section(_ text: String, first: Bool = false) -> some View {
        Text(text).fontWeight(.semibold).accessibilityAddTraits(.isHeader)
            .padding(EdgeInsets(top: first ? 0 : 20, leading: 0, bottom: 7, trailing: 0))
    }

    private func small(_ text: String, _ color: Color? = nil) -> some View {
        Text(text).font(.system(size: 12)).lineSpacing(2).padding(.vertical, 1)
            .foregroundColor(color ?? palette.muted)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func foot(_ text: String) -> some View {
        small(text).padding(EdgeInsets(top: 7, leading: 2, bottom: 0, trailing: 2))
    }

    private func box(@ViewBuilder _ content: () -> some View) -> some View {
        VStack(spacing: 0, content: content).padding(.horizontal, 14).modifier(Card())
    }

    private func row(
        _ title: String, _ detail: String = "", first: Bool = true, @ViewBuilder _ control: () -> some View
    ) -> some View {
        line(first: first) {
            VStack(alignment: .leading, spacing: 0) {
                Text(title).frame(minHeight: 18)
                if !detail.isEmpty { small(detail) }
            }
            .layoutPriority(1)
            Spacer(minLength: 0)
            control()
        }
    }

    private func line(first: Bool, @ViewBuilder _ content: () -> some View) -> some View {
        HStack(spacing: 12, content: content)
            .padding(.vertical, 9)
            .frame(minHeight: 47)
            .fixedSize(horizontal: false, vertical: true)
            .overlay(alignment: .top) { if !first { palette.line.frame(height: 1) } }
    }
}

private struct Card: ViewModifier {
    @Environment(\.colorScheme) private var scheme

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: 10)
        content.background(shape.fill(Palette(scheme).card)).overlay(shape.strokeBorder(Palette(scheme).line, lineWidth: 0.5))
    }
}

private struct Monogram: View {
    let text: String
    let live: Bool
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = Palette(scheme)
        Text(text).font(.system(size: 12, weight: .semibold))
            .frame(width: 28, height: 28)
            .background(RoundedRectangle(cornerRadius: 7).fill(palette.fill))
            .overlay(alignment: .bottomTrailing) {
                if live {
                    Circle().fill(palette.green).frame(width: 5, height: 5)
                        .padding(2).background(Circle().fill(palette.card)).offset(x: 1.5, y: 1.5)
                }
            }
            .accessibilityHidden(true)
    }
}

private struct PageButton: ButtonStyle {
    let current: Bool
    @Environment(\.colorScheme) private var scheme
    private let hovering = State(initialValue: false)

    func makeBody(configuration: Configuration) -> some View {
        let palette = Palette(scheme)
        configuration.label
            .padding(.horizontal, 9)
            .frame(maxWidth: .infinity, alignment: .leading)
            .frame(height: 31)
            .foregroundColor(current ? .white : .primary)
            .background(
                RoundedRectangle(cornerRadius: 7)
                    .fill(current ? palette.accent : hovering.wrappedValue ? palette.fill : .clear))
            .contentShape(Rectangle())
            .onHover { hovering.wrappedValue = $0 }
    }
}

private struct KeyButton: ButtonStyle {
    let active: Bool
    @Environment(\.colorScheme) private var scheme

    func makeBody(configuration: Configuration) -> some View {
        let palette = Palette(scheme)
        configuration.label
            .foregroundColor(active ? .primary : palette.muted)
            .padding(.horizontal, 10)
            .frame(minWidth: 104)
            .frame(height: 28)
            .overlay(
                RoundedRectangle(cornerRadius: 6).strokeBorder(
                    active ? palette.accent : palette.faint, style: StrokeStyle(lineWidth: 1, dash: active ? [] : [3, 2])))
            .contentShape(Rectangle())
    }
}

/// Hears the next keys of this window while a shortcut is recorded.
private struct KeyReader: NSViewRepresentable {
    let heard: (NSEvent) -> Void

    final class Reader: NSView {
        var heard: (NSEvent) -> Void = { _ in }
        private var monitor: Any?

        override func viewDidMoveToWindow() {
            if let monitor { NSEvent.removeMonitor(monitor) }
            monitor = nil
            guard window != nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
                guard let self, event.window === self.window else { return event }
                self.heard(event)
                return nil
            }
        }
    }

    func makeNSView(context: Context) -> Reader { Reader() }
    func updateNSView(_ view: Reader, context: Context) { view.heard = heard }
    static func dismantleNSView(_ view: Reader, coordinator: ()) { view.removeFromSuperview() }
}

/// The small Mac in tr("With your settings").
private struct MiniLaptop: View {
    let awake: Bool
    let shut: Bool
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = Palette(scheme)
        Canvas { context, _ in
            func fill(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat, _ radius: CGFloat, _ color: Color) {
                context.fill(Path(roundedRect: CGRect(x: x, y: y, width: width, height: height), cornerRadius: radius), with: .color(color))
            }
            if shut {
                fill(5, 25, 48, 4, 2, palette.lid)
            } else {
                fill(10, 3, 38, 27, 4, palette.lid)
                fill(12.5, 5.5, 33, 22, 2, awake ? palette.screenOn : palette.screen)
                if awake {
                    fill(23, 12.5, 3.6, 7.5, 1.8, palette.green)
                    fill(31.4, 12.5, 3.6, 7.5, 1.8, palette.green)
                }
            }
            var base = Path()
            base.move(to: CGPoint(x: 3, y: 31))
            base.addLine(to: CGPoint(x: 55, y: 31))
            base.addLine(to: CGPoint(x: 53, y: 35))
            base.addQuadCurve(to: CGPoint(x: 50.5, y: 36.5), control: CGPoint(x: 52.2, y: 36.5))
            base.addLine(to: CGPoint(x: 7.5, y: 36.5))
            base.addQuadCurve(to: CGPoint(x: 5, y: 35), control: CGPoint(x: 5.8, y: 36.5))
            base.closeSubpath()
            context.fill(base, with: .color(palette.lid))
            if shut && awake { fill(27.4, 31.9, 3.2, 3.2, 1.6, palette.green) }
        }
        .frame(width: 58, height: 40)
        .accessibilityHidden(true)
    }
}

private struct Globe: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.addEllipse(in: CGRect(x: 1.8, y: 1.8, width: 12.4, height: 12.4))
        path.addEllipse(in: CGRect(x: 5.2, y: 1.8, width: 5.6, height: 12.4))
        path.addLines([CGPoint(x: 1.8, y: 8), CGPoint(x: 14.2, y: 8)])
        return path
    }
}

/// The line drawings of the pages, on a grid of 16 points.
private struct PageIcon: Shape {
    let page: Model.Page

    func path(in rect: CGRect) -> Path {
        var path = Path()
        func line(_ points: (CGFloat, CGFloat)...) { path.addLines(points.map { CGPoint(x: $0.0, y: $0.1) }) }
        func circle(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat) {
            path.addEllipse(in: CGRect(x: x - radius, y: y - radius, width: 2 * radius, height: 2 * radius))
        }
        func curve(_ to: (CGFloat, CGFloat), _ a: (CGFloat, CGFloat), _ b: (CGFloat, CGFloat)) {
            path.addCurve(
                to: CGPoint(x: to.0, y: to.1), control1: CGPoint(x: a.0, y: a.1), control2: CGPoint(x: b.0, y: b.1))
        }
        func window() {
            path.addRoundedRect(in: CGRect(x: 1.8, y: 2.8, width: 12.4, height: 10.4), cornerSize: CGSize(width: 2, height: 2))
        }
        switch page {
        case .overview: line((1.5, 8), (4, 8), (5.5, 3.5), (8.5, 12.5), (10.5, 8), (14.5, 8))
        case .agents:
            window()
            line((4.5, 6), (6.5, 8), (4.5, 10))
            line((8.5, 10), (11.5, 10))
        case .awake:
            path.move(to: CGPoint(x: 1.3, y: 8))
            curve((8, 3.8), (1.3, 8), (3.8, 3.8))
            curve((14.7, 8), (12.2, 3.8), (14.7, 8))
            curve((8, 12.2), (14.7, 8), (12.2, 12.2))
            curve((1.3, 8), (3.8, 12.2), (1.3, 8))
            path.closeSubpath()
            circle(8, 8, 1.9)
        case .alerts:
            window()
            line((1.8, 5.8), (14.2, 5.8))
            line((10.5, 4.3), (12, 4.3))
        case .updates:
            path.move(to: CGPoint(x: 13.5, y: 8))
            path.addArc(
                center: CGPoint(x: 8, y: 8), radius: 5.5, startAngle: .zero, endAngle: .degrees(313.5), clockwise: false)
            line((13.7, 1.8), (13.7, 4.5), (11, 4.5))
        case .advanced:
            line((2, 4.8), (7, 4.8))
            line((11, 4.8), (14, 4.8))
            line((2, 11.2), (5, 11.2))
            line((9, 11.2), (14, 11.2))
            circle(9, 4.8, 1.8)
            circle(7, 11.2, 1.8)
        }
        return path
    }
}
