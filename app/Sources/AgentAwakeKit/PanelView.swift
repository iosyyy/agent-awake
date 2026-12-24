import SwiftUI

public struct PanelView: View {
    @ObservedObject var model: Model
    @Environment(\.colorScheme) private var scheme
    private let filter: State<PanelState.Mood?>

    /// Up to here every session is a large card; more are one line each.
    static let mostCards = 4
    /// Up to here every session is a line; more are put together by project.
    static let mostLines = 12

    public init(model: Model, filter: PanelState.Mood? = nil) {
        self.model = model
        self.filter = State(initialValue: filter)
    }

    private var tone: Tone { Tone(dark: scheme == .dark) }
    private var state: PanelState { model.state }

    public var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let version = model.newerVersion { newVersion(version) }
            header
            if let step = state.step, state.enabled {
                Button(step.title) { model.take(step) }.buttonStyle(Pill(tone.blue, .white, wide: true))
            }
            if let summary = state.summary { back(summary) }
            if state.enabled {
                sessions
                if let timer = state.timer { running(timer) } else { chips }
            }
            HStack(spacing: 8) {
                tile("laptopcomputer", tr("Lid may close"), state.lidCovered) { model.setClosedLid($0) }
                    .help(tr("Only while an agent works or a timer runs"))
                tile("sun.max", tr("Display stays on"), state.keepDisplayOn) { model.setKeepDisplayOn($0) }
            }
            .disabled(!state.ready)
        }
        .font(.system(size: 13))
        .foregroundColor(tone.ink)
        .padding(16)
        .frame(width: 372)
        .fixedSize(horizontal: false, vertical: true)
        .background {
            ZStack {
                tone.base
                RadialGradient(
                    colors: [tone.fill(state.mood).opacity(tone.dark ? 0.34 : 0.3), .clear],
                    center: UnitPoint(x: 0.18, y: -0.02), startRadius: 0, endRadius: 210)
            }
        }
    }

    // -- the head

    private var header: some View {
        HStack(spacing: 12) {
            Face(mood: state.mood, color: tone.fill(state.mood), size: 50, moving: model.panelOpen)
            VStack(alignment: .leading, spacing: 1) {
                Text(state.headline).font(.system(size: 17, weight: .bold))
                if !state.note.isEmpty { Text(state.note).foregroundColor(tone.quiet) }
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            Button { model.show(.overview) } label: { Image(systemName: "slider.horizontal.3") }
                .buttonStyle(Round(fill: tone.soft, ink: tone.ink))
                .keyboardShortcut(",")
                .help(tr("Settings…"))
                .accessibilityLabel(tr("Settings…"))
            Button { model.setEnabled(!state.enabled) } label: { Image(systemName: "power") }
                .buttonStyle(Round(fill: state.enabled ? tone.green : tone.soft, ink: state.enabled ? .white : tone.ink))
                .disabled(!state.ready)
                .help(state.enabled ? tr("Turn Off") : tr("Turn On"))
                .accessibilityLabel(state.enabled ? tr("Turn Off") : tr("Turn On"))
        }
    }

    private func newVersion(_ version: String) -> some View {
        PanelCard(tone: tone, tint: tone.blue) {
            HStack(spacing: 8) {
                Text(tr("Version %@ is available", version)).lineLimit(1)
                Spacer(minLength: 0)
                Button(tr("Show")) { model.show(.updates) }.buttonStyle(Pill(tone.soft, tone.ink, height: 28))
            }
            .padding(.leading, 14).padding(.trailing, 8).padding(.vertical, 7)
        }
    }

    private func back(_ summary: Summary) -> some View {
        PanelCard(tone: tone, tint: tone.fill(.done)) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(summary.title).fontWeight(.semibold)
                    Text(summary.mac).foregroundColor(tone.quiet)
                }
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                Button(tr("Got it")) { model.dismissSummary() }.buttonStyle(Pill(tone.soft, tone.ink, height: 30))
            }
            .padding(.horizontal, 14).padding(.vertical, 12)
        }
    }

    // -- the sessions

    @ViewBuilder private var sessions: some View {
        let all = state.sessions
        if all.isEmpty {
            if state.timer == nil && state.step == nil {
                Text(tr("Agents show up here while they work"))
                    .foregroundColor(tone.quiet).frame(maxWidth: .infinity).padding(.vertical, 14)
            }
        } else if all.count <= Self.mostCards {
            VStack(spacing: 8) {
                ForEach(all) { SessionCard(session: $0, tone: tone, moving: model.panelOpen, go: model.goTo) }
            }
        } else {
            let grouped = all.count > Self.mostLines
            // A mood can be gone while its button is still the chosen one.
            let chosen = grouped ? filter.wrappedValue.flatMap { mood in all.contains { $0.mood == mood } ? mood : nil } : nil
            if grouped { filters(all, chosen) }
            let waiting = all.filter { $0.mood == .wait }, others = all.filter { $0.mood != .wait }
            if chosen == nil && !waiting.isEmpty { WaitingList(sessions: waiting, tone: tone, go: model.goTo) }
            if let chosen {
                SessionList(sessions: all.filter { $0.mood == chosen }, tone: tone, go: model.goTo)
            } else if !others.isEmpty {
                if grouped { ProjectList(sessions: others, tone: tone) } else {
                    SessionList(sessions: others, tone: tone, go: model.goTo)
                }
            }
        }
    }

    private func filters(_ all: [PanelState.Session], _ chosen: PanelState.Mood?) -> some View {
        let moods: [PanelState.Mood] = [.wait, .offline, .work, .background, .done, .rest].filter { mood in
            all.contains { $0.mood == mood }
        }
        return HStack(spacing: 4) {
            FilterChip(name: tr("All"), count: all.count, color: nil, on: chosen == nil, tone: tone) { filter.wrappedValue = nil }
            ForEach(moods, id: \.self) { mood in
                FilterChip(
                    name: mood.short, count: all.filter { $0.mood == mood }.count, color: tone.fill(mood), on: chosen == mood,
                    tone: tone
                ) { filter.wrappedValue = mood }
            }
            Spacer(minLength: 0)
        }
    }

    // -- the timer

    private func running(_ timer: PanelState.TimerCard) -> some View {
        PanelCard(tone: tone) {
            HStack(spacing: 14) {
                ZStack {
                    Circle().stroke(tone.soft, lineWidth: 5)
                    Circle().trim(from: 0, to: timer.share)
                        .stroke(tone.fill(.timer), style: StrokeStyle(lineWidth: 5, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                }
                .frame(width: 40, height: 40)
                .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 0) {
                    Text(timer.left).font(.system(size: 22, weight: .bold)).monospacedDigit()
                    Text(tr("left of %@", timer.length)).foregroundColor(tone.quiet)
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 0)
                Button(tr("Stop")) { model.stopTimer() }.buttonStyle(Pill(tone.soft, tone.ink, height: 30))
            }
            .padding(12)
        }
    }

    private var chips: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(tr("Stay awake for")).font(.system(size: 12)).foregroundColor(tone.quiet)
                .accessibilityAddTraits(.isHeader)
            HStack(spacing: 6) {
                ForEach(PanelState.Chip.allCases, id: \.self) { chip in
                    Button(chip.title) { model.press(chip) }.buttonStyle(Pill(tone.soft, tone.ink, wide: true, light: true))
                }
            }
            if model.choosingTime {
                TimePicker(model: model) { model.startUntilChosenTime() }.padding(.top, 3)
            }
        }
        .disabled(!state.ready)
    }

    // -- the two switches

    private func tile(_ icon: String, _ name: String, _ on: Bool, _ set: @escaping (Bool) -> Void) -> some View {
        Button { set(!on) } label: {
            PanelCard(tone: tone) {
                HStack(spacing: 10) {
                    Image(systemName: icon).font(.system(size: 14, weight: .semibold))
                        .foregroundColor(on ? .white : tone.ink)
                        .frame(width: 32, height: 32)
                        .background(Circle().fill(on ? tone.blue : tone.soft))
                    VStack(alignment: .leading, spacing: 0) {
                        Text(name).lineLimit(1).minimumScaleFactor(0.8)
                        Text(on ? tr("On") : tr("Off")).font(.system(size: 12)).foregroundColor(tone.quiet)
                    }
                    Spacer(minLength: 0)
                }
                .padding(9)
            }
        }
        .buttonStyle(Quiet())
        .accessibilityRepresentation { Toggle(name, isOn: Binding(get: { on }, set: set)) }
    }

    private struct Quiet: ButtonStyle {
        @Environment(\.isEnabled) private var enabled
        func makeBody(configuration: Configuration) -> some View {
            configuration.label.contentShape(Rectangle()).opacity(!enabled ? 0.5 : configuration.isPressed ? 0.75 : 1)
        }
    }

    private struct Round: ButtonStyle {
        let fill, ink: Color
        @Environment(\.isEnabled) private var enabled
        func makeBody(configuration: Configuration) -> some View {
            configuration.label.font(.system(size: 14, weight: .semibold)).foregroundColor(ink)
                .frame(width: 34, height: 34).background(Circle().fill(fill)).contentShape(Circle())
                .opacity(!enabled ? 0.5 : configuration.isPressed ? 0.7 : 1)
        }
    }
}
