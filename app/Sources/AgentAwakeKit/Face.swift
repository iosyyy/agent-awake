import SwiftUI

/// The colours of the panel. They are fixed values: glass shifts the system's own colours by what lies behind it.
struct Tone {
    let dark: Bool

    func fill(_ mood: PanelState.Mood) -> Color {
        switch mood {
        case .work: return Color(hex: dark ? 0x3DDC84 : 0x22B366)
        case .wait, .low: return Color(hex: dark ? 0xFFAB40 : 0xFF9500)
        case .offline: return Color(hex: dark ? 0xFF6B62 : 0xF0483E)
        case .done: return Color(hex: dark ? 0x6DB3FF : 0x2F86EA)
        case .background, .timer: return Color(hex: dark ? 0xA58BFF : 0x7C5FE0)
        case .rest, .off: return Color(hex: dark ? 0x9A9DA8 : 0x8A8E99)
        }
    }

    func text(_ mood: PanelState.Mood) -> Color {
        if dark { return fill(mood) }
        switch mood {
        case .work: return Color(hex: 0x08693A)
        case .wait, .low: return Color(hex: 0x8A4700)
        case .offline: return Color(hex: 0xB3261E)
        case .done: return Color(hex: 0x0A56AD)
        case .background, .timer: return Color(hex: 0x5237B0)
        case .rest, .off: return quiet
        }
    }

    var ink: Color { dark ? .white : Color(hex: 0x17181C) }
    var quiet: Color { dark ? .white.opacity(0.74) : Color(hex: 0x4A4D57) }
    var base: Color { dark ? Color(hex: 0x15161C).opacity(0.62) : .white.opacity(0.56) }
    var card: Color { dark ? .white.opacity(0.09) : .white.opacity(0.62) }
    var line: Color { dark ? .white.opacity(0.10) : .black.opacity(0.07) }
    var soft: Color { dark ? .white.opacity(0.12) : .black.opacity(0.06) }
    let blue = Color(hex: 0x0A7AFF)
    let green = Color(hex: 0x22B366)
    let amber = Color(hex: 0xFFAB40)
    let onAmber = Color(hex: 0x2A1700)

    static func agent(_ id: String) -> Color {
        let known: [String: UInt32] = ["claude": 0xD9774F, "codex": 0x2FA98F, "gemini": 0x5B84F0]
        let others: [UInt32] = [0x9A6BD9, 0xC2588C, 0x3F95B5, 0x94812F, 0x5F9444]
        // Not hashValue: that differs from one start of the app to the next.
        return Color(hex: known[id] ?? others[id.utf8.reduce(0) { $0 + Int($1) } % others.count])
    }
}

/// The laptop from the menu bar, with a face for every mood.
struct Face: View {
    let mood: PanelState.Mood
    let color: Color
    var size: CGFloat = 44
    var moving = false
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        let moves = moving && !still && [.work, .wait, .timer, .background].contains(mood)
        TimelineView(.animation(minimumInterval: 1 / 20, paused: !moves)) { time in
            Canvas { context, box in
                draw(&context, box.width / 42, moves ? time.date.timeIntervalSinceReferenceDate : nil)
            }
        }
        .frame(width: size * 1.05, height: size * 0.82)
        .accessibilityHidden(true)
    }

    /// Drawn on a grid 42 wide; `unit` is one step of it. `time` is nil for a face that does not move.
    private func draw(_ context: inout GraphicsContext, _ unit: CGFloat, _ time: TimeInterval?) {
        func box(_ x: Double, _ y: Double, _ width: Double, _ height: Double, _ corner: Double) -> Path {
            Path(
                roundedRect: CGRect(x: x * unit, y: y * unit, width: width * unit, height: height * unit),
                cornerRadius: corner * unit, style: .continuous)
        }
        func point(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: x * unit, y: y * unit) }
        func stroke(_ width: Double = 2.3, _ make: (inout Path) -> Void) {
            var path = Path()
            make(&path)
            context.stroke(
                path, with: .color(.white), style: StrokeStyle(lineWidth: width * unit, lineCap: .round, lineJoin: .round))
        }
        func dot(_ x: Double, _ y: Double, _ width: Double, _ color: Color) {
            context.fill(
                Path(ellipseIn: CGRect(x: x * unit, y: y * unit, width: width * unit, height: width * unit)), with: .color(color))
        }
        let seconds = time ?? 1  // 1: a moment with open eyes
        let bob = time != nil && mood == .work ? sin(seconds * 5.5) * 0.5 : 0
        context.fill(box(6, 5 + bob, 28, 20, 6.5), with: .color(color))
        context.fill(box(1.5, 27, 37, 5.5, 2.75), with: .color(color))
        switch mood {
        case .work, .timer:
            let blinks = time != nil && seconds.truncatingRemainder(dividingBy: 4.2) < 0.13
            for x in [13, 23.4] {
                context.fill(blinks ? box(x, 15, 3.6, 1.4, 0.7) : box(x, 12 + bob, 3.6, 7, 1.8), with: .color(.white))
            }
        case .wait:
            let look = time == nil ? 0 : [0, -2.6, 0, 2.6][Int(seconds / 0.8) % 4]
            for x in [12.3, 22.7] { dot(x + look, 13, 5, .white) }
        case .background:
            let on = time == nil ? -1 : Int(seconds / 0.4) % 4
            for (index, x) in [11.0, 18, 25].enumerated() { dot(x, (index == on ? 12.2 : 13.2), 4, .white) }
        case .offline:
            for x in [12.5, 23.5] {
                stroke {
                    $0.move(to: point(x, 13))
                    $0.addLine(to: point(x + 4, 17))
                    $0.move(to: point(x + 4, 13))
                    $0.addLine(to: point(x, 17))
                }
            }
        case .done, .rest:
            let (edge, middle) = mood == .done ? (16.5, 12.0) : (15, 18.5)
            for x in [12.0, 23] {
                stroke {
                    $0.move(to: point(x, edge))
                    $0.addQuadCurve(to: point(x + 5, edge), control: point(x + 2.5, middle))
                }
            }
        case .off:
            for x in [12.5, 23] {
                stroke {
                    $0.move(to: point(x, 15.5))
                    $0.addLine(to: point(x + 4.5, 15.5))
                }
            }
        case .low:
            context.fill(box(18.7, 9.5, 2.6, 7.5, 1.3), with: .color(.white))
            dot(18.5, 18.6, 3, .white)
        }
        badge(&context, unit, box)
    }

    private func badge(
        _ context: inout GraphicsContext, _ unit: CGFloat, _ box: (Double, Double, Double, Double, Double) -> Path
    ) {
        guard mood == .wait || mood == .done else { return }
        let color = Color(hex: mood == .wait ? 0xFF9500 : 0x2F86EA)
        context.fill(Path(ellipseIn: CGRect(x: 28.5 * unit, y: 0, width: 13 * unit, height: 13 * unit)), with: .color(color))
        if mood == .wait {
            context.fill(box(34.1, 2.8, 1.9, 4.6, 0.9), with: .color(.white))
            context.fill(box(34.1, 8.5, 1.9, 1.9, 0.95), with: .color(.white))
        } else {
            var tick = Path()
            tick.move(to: CGPoint(x: 32.3 * unit, y: 6.6 * unit))
            tick.addLine(to: CGPoint(x: 34.2 * unit, y: 8.6 * unit))
            tick.addLine(to: CGPoint(x: 37.8 * unit, y: 4.6 * unit))
            context.stroke(
                tick, with: .color(.white), style: StrokeStyle(lineWidth: 1.8 * unit, lineCap: .round, lineJoin: .round))
        }
    }
}
