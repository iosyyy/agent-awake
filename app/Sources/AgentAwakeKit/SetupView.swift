import AppKit
import Combine
import SwiftUI

/// The window of the first start: choose the agents, do what only you can do, done.
public struct SetupView: View {
    @ObservedObject var model: SetupModel
    @Environment(\.colorScheme) private var scheme
    private let close: () -> Void
    private static let row: CGFloat = 48
    private static let visibleRows = 6

    public init(model: SetupModel, close: @escaping () -> Void = {}) {
        self.model = model
        self.close = close
    }

    private var palette: Palette { Palette(scheme) }
    private var state: SetupState { model.state }

    public var body: some View {
        VStack(spacing: 0) {
            Image(nsImage: Icon.image(state.step == .done ? .awake : .sleep, size: 40)).renderingMode(.template)
            switch state.step {
            case .choose:
                words(tr("Which agents do you use?"), tr("Agent Awake adds a hook to each, so it knows when they work."))
                agents
                button(state.working ? tr("Installing…") : tr("Install")) { model.install() }.disabled(!state.canInstall)
                link(model.copied ? tr("Copied. Paste it into your agent") : tr("Copy a prompt for my agent instead")) {
                    model.copyPrompt()
                }
            case .olderSetup:
                words(
                    tr("An older setup is in the way"),
                    tr("Two copies would work against each other. The older hooks are backed up first."))
                button(state.working ? tr("Installing…") : tr("Replace the Older Setup…")) { model.replaceOlderSetup() }
                    .disabled(state.working)
            case .oneStep(_, let title, let text, let command):
                words(tr("One step in %@", title), tr(text))
                if !command.isEmpty { box { commandText(command) } }
                button(command.isEmpty ? tr("Open %@", title) : model.copied ? tr("Copied") : tr("Copy the Command")) {
                    model.helpWithTheStep()
                }
                if state.moreSteps { link(tr("Do this later")) { model.doTheStepLater() } }
            case .done:
                words(tr("You are all set"), tr("Your Mac stays awake while an agent works."))
                button(tr("Done"), action: close)
            }
            dots
        }
        .font(.system(size: 13))
        .padding(.top, 26)
        .padding(.horizontal, 24)
        .padding(.bottom, 20)
        .frame(width: 400)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func words(_ title: String, _ text: String) -> some View {
        VStack(spacing: 4) {
            Text(title).font(.system(size: 17, weight: .bold)).frame(height: 24).accessibilityAddTraits(.isHeader)
            Text(text)
                .foregroundColor(palette.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.top, 12)
        .padding(.bottom, 16)
    }

    private func box(@ViewBuilder _ content: () -> some View) -> some View {
        content()
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(palette.fill)
            .clipShape(RoundedRectangle(cornerRadius: 9))
    }

    private func commandText(_ command: String) -> some View {
        Text(command)
            .font(.system(size: 11, design: .monospaced))
            .foregroundColor(palette.muted)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 9)
            .padding(.horizontal, 12)
    }

    @ViewBuilder private var agents: some View {
        if state.rows.count > Self.visibleRows {
            // Half a row more, so that one can see there is something to scroll to.
            box { ScrollView { rows }.scrollIndicators(.never).frame(height: (CGFloat(Self.visibleRows) + 0.5) * Self.row) }
        } else {
            box { rows }
        }
    }

    private var rows: some View {
        VStack(spacing: 0) {
            ForEach(state.rows) { row in
                Toggle(isOn: Binding(get: { row.chosen }, set: { model.choose(row.id, $0) })) {
                    HStack {
                        Text(row.title).lineLimit(1)
                        Spacer(minLength: 8)
                        if !row.found { Text(tr("Not on this Mac")).foregroundColor(palette.muted) }
                    }
                    .frame(maxWidth: .infinity)
                }
                .toggleStyle(.switch)
                .controlSize(.small)
                .tint(palette.accent)
                .disabled(!row.found || state.working)
                .accessibilityLabel(row.title)
                .frame(height: Self.row)
                .overlay(alignment: .top) {
                    if row.id != state.rows.first?.id { Rectangle().fill(palette.line).frame(height: 1) }
                }
            }
        }
        .padding(.horizontal, 12)
    }

    private func button(_ title: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            .buttonStyle(BigButton(accent: palette.accent))
            .keyboardShortcut(.defaultAction)
            .padding(.top, 16)
    }

    private func link(_ title: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action).buttonStyle(.plain).foregroundColor(palette.accent).padding(.top, 12)
    }

    private var dots: some View {
        HStack(spacing: 6) {
            ForEach(0..<3) { Circle().fill($0 == state.dot ? palette.accent : palette.line).frame(width: 6, height: 6) }
        }
        .padding(.top, 16)
        .accessibilityElement()
        .accessibilityLabel(tr("Step %ld of 3", state.dot + 1))
    }
}

private struct BigButton: ButtonStyle {
    let accent: Color
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fontWeight(.medium)
            .foregroundColor(.white)
            .frame(maxWidth: .infinity)
            .frame(height: 34)
            .background(RoundedRectangle(cornerRadius: 8).fill(accent))
            .contentShape(Rectangle())
            .opacity(!enabled ? 0.5 : configuration.isPressed ? 0.7 : 1)
    }
}

/// Holds the setup window. It looks like the design: no title, only the button that closes it.
@MainActor
public final class SetupWindow: NSObject, NSWindowDelegate {
    private let model: SetupModel
    private var window: NSWindow?
    private var subscription: AnyCancellable?

    public init(tool: Tool, language: Language, finished: @escaping () -> Void) {
        model = SetupModel(tool: tool, finished: finished)
        super.init()
        subscription = language.$choice.dropFirst().receive(on: RunLoop.main).sink { [weak self] _ in
            self?.model.objectWillChange.send()
            self?.window?.title = tr("Agent Awake Setup")
        }
    }

    public var isOpen: Bool { window != nil }

    public func open() {
        if window == nil {
            model.begin()
            let window = NSWindow(
                contentRect: .zero, styleMask: [.titled, .closable, .fullSizeContentView], backing: .buffered, defer: true)
            let view = SetupView(model: model) { [weak self] in self?.window?.close() }
            let host = WholeWindow(
                rootView: AnyView(
                    view.background(WindowBackground.Fill()).background(
                        GeometryReader { proxy in
                            Color.clear
                                .onAppear { self.resize(proxy.size) }
                                .onChange(of: proxy.size) { size in self.resize(size) }
                        })))
            host.sizingOptions = []
            window.contentView = host
            window.setContentSize(host.fittingSize)
            window.title = tr("Agent Awake Setup")
            window.titleVisibility = .hidden
            window.titlebarAppearsTransparent = true
            window.standardWindowButton(.miniaturizeButton)?.isHidden = true
            window.standardWindowButton(.zoomButton)?.isHidden = true
            window.isMovableByWindowBackground = true
            window.isReleasedWhenClosed = false
            window.delegate = self
            window.center()
            self.window = window
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
        // No focus ring until Tab is pressed.
        DispatchQueue.main.async { [weak self] in self?.window?.makeFirstResponder(nil) }
    }

    private func resize(_ size: CGSize) {
        guard let window, size.height > 0, size != window.frame.size else { return }
        var frame = window.frame
        frame.origin.y += frame.height - size.height  // the top edge stays where it is
        frame.size = size
        window.setFrame(frame, display: true)
    }

    public func windowWillClose(_ notification: Notification) {
        model.closed()
        window = nil
    }
}

/// The title bar is only a close button on top of the content, so nothing keeps clear of it.
final class WholeWindow: NSHostingView<AnyView> {
    override var safeAreaInsets: NSEdgeInsets { NSEdgeInsets() }
}
