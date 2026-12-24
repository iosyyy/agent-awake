import SwiftUI

struct Palette {
    let accent, fill, line, warning, muted, faint, window, side, card, accentFill, warningFill: Color
    let lid, screen, screenOn, green: Color
    let lanes: [Color]
    let dot = Color(hex: 0x30A14E)

    init(_ scheme: ColorScheme) {
        let dark = scheme == .dark
        let ink = dark ? Color.white : Color.black
        accent = Color(hex: dark ? 0x0A84FF : 0x0071E3)
        fill = ink.opacity(dark ? 0.1 : 0.06)
        line = ink.opacity(dark ? 0.13 : 0.1)
        muted = ink.opacity(dark ? 0.6 : 0.56)
        faint = ink.opacity(dark ? 0.36 : 0.34)
        warning = Color(hex: dark ? 0xFFB340 : 0xB25000)
        window = Color(hex: dark ? 0x28282A : 0xF6F6F8)
        side = Color(hex: dark ? 0x202124 : 0xE9EBEF)
        card = Color(hex: dark ? 0x343437 : 0xFFFFFF)
        accentFill = Color(hex: dark ? 0x0A84FF : 0x0071E3).opacity(dark ? 0.2 : 0.12)
        warningFill = dark ? Color(hex: 0xFFB340).opacity(0.13) : Color(hex: 0xFF9500).opacity(0.13)
        lid = Color(hex: dark ? 0x8D95A5 : 0x3A4150)
        screen = Color(hex: dark ? 0x3B3F48 : 0xC9D0DA)
        screenOn = Color(hex: dark ? 0x16395C : 0xDFF0FF)
        green = Color(hex: dark ? 0x3FBF62 : 0x30A14E)
        lanes = [accent, green, Color(hex: dark ? 0xA78BFA : 0x8A6FD1)]
    }
}

extension Color {
    init(hex: UInt32) { self.init(nsColor: NSColor(hex: hex)) }
}

/// The small grey buttons, the blue ones and those with a warning.
struct FillButton: ButtonStyle {
    enum Kind { case plain, main, risky }

    var kind = Kind.plain
    var wide = false
    @Environment(\.colorScheme) private var scheme
    @Environment(\.isEnabled) private var enabled
    // Not written as @State: in the macOS 27 SDK that is a macro whose plugin only comes with Xcode,
    // and this app also builds with the Command Line Tools alone.
    private let hovering = State(initialValue: false)

    init(_ kind: Kind = .plain, wide: Bool = false) {
        self.kind = kind
        self.wide = wide
    }

    func makeBody(configuration: Configuration) -> some View {
        let palette = Palette(scheme)
        configuration.label
            .lineLimit(1)
            .fixedSize()
            .padding(.horizontal, 12)
            .frame(maxWidth: wide ? .infinity : nil)
            .frame(height: wide ? 30 : 26)
            .foregroundColor(kind == .main ? .white : kind == .risky ? palette.warning : .primary)
            .background(
                RoundedRectangle(cornerRadius: 6)
                    .fill(kind == .main ? palette.accent : hovering.wrappedValue ? palette.line : palette.fill))
            .contentShape(Rectangle())
            .opacity(!enabled ? 0.5 : configuration.isPressed ? 0.7 : 1)
            .onHover { hovering.wrappedValue = $0 }
    }
}

struct LinkButton: ButtonStyle {
    @Environment(\.colorScheme) private var scheme

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.foregroundColor(Palette(scheme).accent).contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

struct Switch: View {
    let title: String
    let isOn: Bool
    let set: (Bool) -> Void

    init(_ title: String, _ isOn: Bool, _ set: @escaping (Bool) -> Void) {
        self.title = title
        self.isOn = isOn
        self.set = set
    }

    private var binding: Binding<Bool> { Binding(get: { isOn }, set: { set($0) }) }

    var body: some View {
        Toggle(title, isOn: binding).toggleStyle(Style())
            .accessibilityRepresentation { Toggle(title, isOn: binding).toggleStyle(.switch) }
    }

    /// Drawn here: the system's own switch has another size in every version of macOS and turns grey
    /// in a window that is not in front, where it can no longer be told apart from one that is off.
    private struct Style: ToggleStyle {
        @Environment(\.colorScheme) private var scheme
        @Environment(\.isEnabled) private var enabled

        func makeBody(configuration: Configuration) -> some View {
            let palette = Palette(scheme)
            Button { configuration.isOn.toggle() } label: {
                Capsule().fill(configuration.isOn ? palette.accent : palette.fill)
                    .overlay(Capsule().strokeBorder(configuration.isOn ? .clear : palette.line, lineWidth: 0.5))
                    .overlay(alignment: configuration.isOn ? .trailing : .leading) {
                        Circle().fill(.white).shadow(color: .black.opacity(0.3), radius: 1, y: 1).padding(2)
                    }
                    .frame(width: 36, height: 21)
                    .contentShape(Capsule())
                    .animation(.easeOut(duration: 0.16), value: configuration.isOn)
            }
            .buttonStyle(.plain)
            .opacity(enabled ? 1 : 0.5)
        }
    }
}

/// A pop-up menu with one value chosen.
struct Choice<Value: Hashable>: View {
    let title: String
    let value: Value
    let options: [(Value, String)]
    let set: (Value) -> Void
    var width: CGFloat?  // nil: as wide as the chosen name
    @Environment(\.colorScheme) private var scheme
    private let anchor = State(initialValue: MenuAnchor())

    private var current: Int? { options.firstIndex { $0.0 == value } }
    private var name: String { current.map { options[$0].1 } ?? "\(value)" }

    var body: some View {
        Button {
            anchor.wrappedValue.choose(options.map(\.1), current) { set(options[$0].0) }
        } label: {
            HStack(spacing: width == nil ? 14 : 4) {
                Text(name)
                if width != nil { Spacer(minLength: 0) }
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
                    .foregroundColor(Palette(scheme).muted)
            }
            .frame(width: width)
            .padding(.horizontal, -2)
        }
        .buttonStyle(FillButton())
        .background(MenuAnchor.Place(anchor: anchor.wrappedValue))
        .accessibilityRepresentation {
            Picker(title, selection: Binding(get: { value }, set: { set($0) })) {
                ForEach(options, id: \.0) { Text($0.1).tag($0.0) }
            }
            .pickerStyle(.menu)
        }
    }
}

/// Opens an AppKit menu over a button. SwiftUI's own Menu ignores the look given to its button.
@MainActor
private final class MenuAnchor: NSObject {
    private let view = NSView()
    private var chosen: (Int) -> Void = { _ in }

    struct Place: NSViewRepresentable {
        let anchor: MenuAnchor
        func makeNSView(context: Context) -> NSView { anchor.view }
        func updateNSView(_ view: NSView, context: Context) {}
    }

    func choose(_ titles: [String], _ current: Int?, _ chosen: @escaping (Int) -> Void) {
        self.chosen = chosen
        let menu = NSMenu()
        for (index, title) in titles.enumerated() {
            let entry = NSMenuItem(title: title, action: #selector(pick(_:)), keyEquivalent: "")
            (entry.target, entry.tag, entry.state) = (self, index, index == current ? .on : .off)
            menu.addItem(entry)
        }
        // The chosen entry lies over the button, as in every pop-up menu.
        menu.popUp(positioning: current.flatMap(menu.item(at:)), at: NSPoint(x: -14, y: 2), in: view)
    }

    @objc private func pick(_ entry: NSMenuItem) { chosen(entry.tag) }
}

/// 30 min, 1 h, 4 h, Until…
struct TimePicker: View {
    @ObservedObject var model: Model
    let start: () -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        HStack(spacing: 8) {
            Text(tr("Until")).foregroundColor(Palette(scheme).muted)
            DatePicker(tr("Until"), selection: $model.chosenTime, displayedComponents: .hourAndMinute)
                .labelsHidden()
                .datePickerStyle(.stepperField)
                .fixedSize()
            Spacer()
            Button(tr("Start"), action: start).buttonStyle(LinkButton())
        }
    }
}
