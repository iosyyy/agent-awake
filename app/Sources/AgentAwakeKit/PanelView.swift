import AppKit
import SwiftUI

public struct PanelView: View {
    @ObservedObject var model: Model
    @Environment(\.colorScheme) private var scheme
    private static let visibleAgents = 6
    private static let line: CGFloat = 18.2  // height of one line of text

    public init(model: Model) { self.model = model }

    private var palette: Palette { Palette(scheme) }
    private var state: PanelState { model.state }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let version = model.newerVersion { newVersion(version) }
            header.padding(.bottom, 14)
            if let step = state.step, state.enabled {
                Button(step.title) { model.take(step) }.buttonStyle(FillButton(.main, wide: true)).padding(.bottom, 14)
            }
            if state.enabled {
                heading(tr("Stay awake for"))
                chips
                if model.choosingTime {
                    TimePicker(model: model) { model.startUntilChosenTime() }.padding(.top, 8)
                }
                if let text = state.timerText { note(text).padding(.top, 8) }
                heading(tr("Working agents")).padding(.top, 14)
                agents
            } else {
                note(tr("Your Mac sleeps as usual until you turn this on again."))
            }
            heading(tr("Options")).padding(.top, 14)
            options
            footer
        }
        .font(.system(size: 13))
        .padding(.horizontal, 14)
        .padding(.top, 14)
        .frame(width: 320)
        .fixedSize(horizontal: false, vertical: true)
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(nsImage: Icon.image(state.look, size: 26)).renderingMode(.template)
            VStack(alignment: .leading, spacing: 0) {
                Text(state.title)
                    .font(.system(size: 15, weight: .semibold))
                    .frame(height: 21)
                    .foregroundColor(state.warning ? palette.warning : .primary)
                Text(state.detail)
                    .font(.system(size: 12))
                    .foregroundColor(palette.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(minHeight: Self.line)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            Switch("Agent Awake", state.enabled) { model.setEnabled($0) }.disabled(!state.ready)
        }
    }

    private func newVersion(_ version: String) -> some View {
        HStack(spacing: 8) {
            Text(tr("Version %@ is available", version))
            Spacer()
            Button(tr("Show")) { model.show(.updates) }.buttonStyle(LinkButton())
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(palette.accentFill)
        .padding(.horizontal, -14)
        .padding(.top, -14)
        .padding(.bottom, 12)
    }

    private func note(_ text: String) -> some View {
        Text(text).foregroundColor(palette.muted).fixedSize(horizontal: false, vertical: true)
    }

    private func heading(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .foregroundColor(palette.muted)
            .frame(height: 15.4)
            .padding(.bottom, 6)
            .accessibilityAddTraits(.isHeader)
    }

    private var chips: some View {
        HStack(spacing: 6) {
            ForEach(PanelState.Chip.allCases, id: \.self) { chip in
                Button(chip.title) { model.press(chip) }
                    .buttonStyle(ChipStyle(selected: state.chip == chip, palette: palette))
                    .accessibilityAddTraits(state.chip == chip ? .isSelected : [])
            }
        }
        .disabled(!state.ready)
    }

    @ViewBuilder private var agents: some View {
        if state.agents.isEmpty {
            Text(tr("None. This list fills by itself.")).foregroundColor(palette.muted).frame(height: Self.line)
        } else if state.agents.count > Self.visibleAgents {
            ScrollView { agentRows }.frame(height: CGFloat(Self.visibleAgents) * (2 * Self.line + 10) + 20)
        } else {
            agentRows
        }
    }

    private var agentRows: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(state.agents) { agent in
                HStack(spacing: 8) {
                    Circle().fill(palette.dot).frame(width: 7, height: 7)
                    VStack(alignment: .leading, spacing: 0) {
                        Text(agent.title).lineLimit(1).truncationMode(.tail).frame(height: Self.line)
                        Text(agent.detail).lineLimit(1).foregroundColor(palette.muted).frame(height: Self.line)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.vertical, 5)
                .help(agent.title)
                .accessibilityElement(children: .combine)
            }
        }
    }

    @ViewBuilder private var options: some View {
        option(tr("Keep awake with lid closed"), state.lidCovered) { model.setClosedLid($0) }
            .disabled(!state.ready)
            .help(tr("Only while an agent works or a timer runs"))
        option(tr("Keep display on"), state.keepDisplayOn) { model.setKeepDisplayOn($0) }
            .disabled(!state.ready)
    }

    private func option(_ title: String, _ isOn: Bool, _ set: @escaping (Bool) -> Void) -> some View {
        HStack {
            Text(title).accessibilityHidden(true)
            Spacer()
            Switch(title, isOn, set)
        }
        .frame(height: 30)
    }

    private var footer: some View {
        VStack(spacing: 0) {
            Rectangle().fill(palette.line).frame(height: 1).padding(.horizontal, -14)
            HStack(spacing: 4) {
                Button { model.show(.overview) } label: {
                    HStack(spacing: 7) {
                        Gear()
                        Text(tr("Settings…"))
                        Text("⌘,").foregroundColor(palette.faint).accessibilityHidden(true)
                    }
                }
                .keyboardShortcut(",")
                Spacer()
                Button(tr("Quit")) { model.quit() }
            }
            .buttonStyle(FooterButton())
            .padding(.horizontal, -6)
            .padding(.vertical, 6)
        }
        .padding(.top, 12)
    }
}

private struct FooterButton: ButtonStyle {
    @Environment(\.colorScheme) private var scheme
    private let hovering = State(initialValue: false)

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .padding(.horizontal, 8)
            .frame(height: 30)
            .background(RoundedRectangle(cornerRadius: 7).fill(hovering.wrappedValue ? Palette(scheme).fill : .clear))
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.7 : 1)
            .onHover { hovering.wrappedValue = $0 }
    }
}

private struct Gear: View {
    var body: some View {
        ZStack {
            Circle().inset(by: 2).stroke(style: StrokeStyle(lineWidth: 2.4, dash: [2.36, 2.352]))
            Circle().inset(by: 4.3).stroke(lineWidth: 2.6)
        }
        .frame(width: 16, height: 16)
    }
}

/// The panel's own background, corners and border: its window has none.
public struct PanelBackground: ViewModifier {
    public init() {}

    struct Fill: View {
        @Environment(\.colorScheme) private var scheme
        var body: some View { Palette(scheme).window }
    }

    @Environment(\.colorScheme) private var scheme

    public func body(content: Content) -> some View {
        let dark = scheme == .dark
        let shape = RoundedRectangle(cornerRadius: 14, style: .continuous)
        content
            .background(Fill())
            .clipShape(shape)
            .overlay(shape.strokeBorder((dark ? Color.white : .black).opacity(dark ? 0.2 : 0.18), lineWidth: 0.5))
    }
}

private struct ChipStyle: ButtonStyle {
    let selected: Bool
    let palette: Palette
    private let hovering = State(initialValue: false)

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .frame(maxWidth: .infinity)
            .frame(height: 30)
            .foregroundColor(selected ? .white : .primary)
            .background(
                RoundedRectangle(cornerRadius: 7)
                    .fill(selected ? palette.accent : hovering.wrappedValue ? palette.line : palette.fill))
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.7 : 1)
            .onHover { hovering.wrappedValue = $0 }
    }
}
