import SwiftUI

extension PanelState.Mood {
    /// One or two words for a tag.
    var short: String {
        switch self {
        case .wait: return tr("Waiting")
        case .offline: return tr("Offline")
        case .work: return tr("Working")
        case .background: return tr("Background")
        case .done: return tr("Done")
        case .rest, .timer, .low, .off: return tr("Paused")
        }
    }
}

struct PanelCard<Content: View>: View {
    let tone: Tone
    var tint: Color?
    var outlined = false
    @ViewBuilder let content: Content

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
        content
            .background {
                shape.fill(tone.card)
                if let tint { shape.fill(tint.opacity(tone.dark ? 0.16 : 0.13)) }
            }
            .clipShape(shape)
            .overlay {
                shape.strokeBorder(outlined ? (tint ?? tone.line).opacity(0.55) : tone.line, lineWidth: outlined ? 1 : 0.5)
                    .allowsHitTesting(false)
            }
    }
}

struct Pill: ButtonStyle {
    let fill, ink: Color
    let wide, light: Bool
    let height: CGFloat
    @Environment(\.isEnabled) private var enabled
    private let hovering = State(initialValue: false)

    init(_ fill: Color, _ ink: Color, wide: Bool = false, height: CGFloat = 34, light: Bool = false) {
        (self.fill, self.ink, self.wide, self.height, self.light) = (fill, ink, wide, height, light)
    }

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fontWeight(light ? .regular : .semibold)
            .lineLimit(1)
            .fixedSize(horizontal: !wide, vertical: true)
            .padding(.horizontal, wide ? 4 : 12)
            .frame(maxWidth: wide ? .infinity : nil)
            .frame(height: height)
            .foregroundColor(ink)
            .background(Capsule().fill(fill))
            .contentShape(Capsule())
            .brightness(hovering.wrappedValue && enabled ? -0.04 : 0)
            .opacity(!enabled ? 0.5 : configuration.isPressed ? 0.7 : 1)
            .onHover { hovering.wrappedValue = $0 }
    }
}

private struct MoodTag: View {
    let mood: PanelState.Mood
    let tone: Tone

    var body: some View {
        Text(mood.short).font(.system(size: 11.5, weight: .semibold)).foregroundColor(tone.text(mood))
            .padding(.horizontal, 9).padding(.vertical, 3)
            .background(Capsule().fill(tone.fill(mood).opacity(tone.dark ? 0.18 : 0.16)))
            .fixedSize()
    }
}

struct FilterChip: View {
    let name: String
    let count: Int
    let color: Color?
    let on: Bool
    let tone: Tone
    let choose: () -> Void

    var body: some View {
        Button(action: choose) {
            HStack(spacing: 4) {
                if let color { Circle().fill(color).frame(width: 7, height: 7) }
                Text("\(name) \(count)").font(.system(size: 11.5)).monospacedDigit().lineLimit(1)
                    .minimumScaleFactor(0.75)
            }
            .foregroundColor(on ? (tone.dark ? .black : .white) : tone.ink)
            .padding(.horizontal, 7)
            .frame(height: 24)
            .background(Capsule().fill(on ? tone.ink : tone.soft))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// One session, large.
struct SessionCard: View {
    let session: PanelState.Session
    let tone: Tone
    let moving: Bool
    let go: (PanelState.Session) -> Void

    var body: some View {
        let urgent = session.mood == .wait || session.mood == .offline
        PanelCard(tone: tone, tint: urgent ? tone.fill(session.mood) : nil, outlined: urgent) {
            VStack(spacing: 10) {
                HStack(spacing: 12) {
                    Face(mood: session.mood, color: Tone.agent(session.agent), moving: moving)
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 8) {
                            Text(session.name).font(.system(size: 14.5, weight: .semibold)).lineLimit(1).help(session.name)
                            Spacer(minLength: 0)
                            MoodTag(mood: session.mood, tone: tone)
                        }
                        HStack(spacing: 0) {
                            Text(session.line).lineLimit(1)
                            Spacer(minLength: 6)
                            Text(PanelState.length(session.seconds)).monospacedDigit().fixedSize()
                        }
                        .foregroundColor(tone.quiet)
                    }
                }
                .accessibilityElement(children: .combine)
                if session.mood == .wait {
                    Button(tr("Go to %@", session.title)) { go(session) }
                        .buttonStyle(Pill(tone.amber, tone.onAmber, wide: true))
                }
            }
            .padding(12)
        }
    }
}

extension PanelState.Session {
    var line: String { name == title ? what : tr("%@, %@", title, what) }
}

/// One session in one line.
private struct SessionRow: View {
    static let height: CGFloat = 48
    let session: PanelState.Session
    let tone: Tone
    var go: ((PanelState.Session) -> Void)?

    var body: some View {
        HStack(spacing: 10) {
            HStack(spacing: 10) {
                Face(mood: session.mood, color: Tone.agent(session.agent), size: 28)
                VStack(alignment: .leading, spacing: 1) {
                    Text(session.name).fontWeight(.semibold).lineLimit(1).help(session.name)
                    Text(session.line).font(.system(size: 12)).foregroundColor(tone.quiet).lineLimit(1)
                }
                Spacer(minLength: 0)
                Text(PanelState.length(session.seconds)).font(.system(size: 12)).foregroundColor(tone.quiet).fixedSize()
            }
            .accessibilityElement(children: .combine)
            if session.mood == .wait, let go {
                Button(tr("Go")) { go(session) }.buttonStyle(Pill(tone.amber, tone.onAmber, height: 28))
                    .accessibilityLabel(tr("Go to %@", session.title))
            } else {
                MoodTag(mood: session.mood, tone: tone)
            }
        }
        .padding(.horizontal, 12)
        .frame(height: Self.height)
    }
}

private struct Divider: View {
    let tone: Tone
    var body: some View { Rectangle().fill(tone.line).frame(height: 1) }
}

/// Those that wait, always on top: three, and the rest on request.
struct WaitingList: View {
    static let first = 3
    let sessions: [PanelState.Session]
    let tone: Tone
    let go: (PanelState.Session) -> Void
    private let all = State(initialValue: false)

    init(sessions: [PanelState.Session], tone: Tone, go: @escaping (PanelState.Session) -> Void) {
        (self.sessions, self.tone, self.go) = (sessions, tone, go)
    }

    var body: some View {
        let more = sessions.count - Self.first
        PanelCard(tone: tone, tint: tone.fill(.wait), outlined: true) {
            VStack(spacing: 0) {
                if all.wrappedValue && sessions.count > 6 {
                    Scroller(height: CGFloat(sessions.count) * (SessionRow.height + 1)) { rows(sessions) }
                } else {
                    rows(all.wrappedValue ? sessions : Array(sessions.prefix(Self.first)))
                }
                if more > 0 {
                    Divider(tone: tone)
                    Button { all.wrappedValue.toggle() } label: {
                        Text(all.wrappedValue ? tr("Show fewer") : tr("%ld more waiting for you", more))
                            .foregroundColor(tone.quiet)
                            .padding(.horizontal, 12).padding(.vertical, 9)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func rows(_ shown: [PanelState.Session]) -> some View {
        VStack(spacing: 0) {
            ForEach(shown) { session in
                if session.id != shown.first?.id { Divider(tone: tone) }
                SessionRow(session: session, tone: tone, go: go)
            }
        }
    }
}

/// As high as its content, up to a limit, so that the panel never grows out of the screen.
private struct Scroller<Content: View>: View {
    let height: CGFloat
    @ViewBuilder let content: Content
    private var limit: CGFloat { 222 }

    var body: some View { ScrollView(showsIndicators: false) { content }.frame(height: min(limit, height)) }
}

struct SessionList: View {
    let sessions: [PanelState.Session]
    let tone: Tone
    let go: (PanelState.Session) -> Void

    var body: some View {
        PanelCard(tone: tone) {
            Scroller(height: CGFloat(sessions.count) * (SessionRow.height + 1) - 1) {
                LazyVStack(spacing: 0) {
                    ForEach(sessions) { session in
                        if session.id != sessions.first?.id { Divider(tone: tone) }
                        SessionRow(session: session, tone: tone, go: go)
                    }
                }
            }
        }
    }
}

/// Dozens of sessions: one line for a project, which opens to show its own.
struct ProjectList: View {
    private static let faces = 5
    let sessions: [PanelState.Session]
    let tone: Tone
    private let open = State<String?>(initialValue: nil)

    init(sessions: [PanelState.Session], tone: Tone) { (self.sessions, self.tone) = (sessions, tone) }

    struct Project: Identifiable {
        let id: String
        var sessions: [PanelState.Session]
    }

    /// In the order of the sessions, so a project with trouble comes first.
    static func projects(_ sessions: [PanelState.Session]) -> [Project] {
        var projects: [Project] = []
        for session in sessions {
            if let place = projects.firstIndex(where: { $0.id == session.name }) {
                projects[place].sessions.append(session)
            } else {
                projects.append(Project(id: session.name, sessions: [session]))
            }
        }
        return projects
    }

    var body: some View {
        let projects = Self.projects(sessions)
        let opened = projects.first { $0.id == open.wrappedValue }?.sessions.count ?? 0
        PanelCard(tone: tone) {
            Scroller(height: CGFloat(projects.count) * 45 - 1 + CGFloat(opened) * 38) {
                VStack(spacing: 0) {
                    ForEach(projects) { project in
                        if project.id != projects.first?.id { Divider(tone: tone) }
                        row(project)
                        if project.id == open.wrappedValue { ForEach(project.sessions) { inner($0) } }
                    }
                }
            }
        }
    }

    private func row(_ project: Project) -> some View {
        let isOpen = project.id == open.wrappedValue
        return Button { open.wrappedValue = isOpen ? nil : project.id } label: {
            HStack(spacing: 10) {
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .bold)).foregroundColor(tone.quiet)
                    .rotationEffect(.degrees(isOpen ? 90 : 0))
                Text(project.id).fontWeight(.semibold).lineLimit(1).help(project.id)
                Spacer(minLength: 6)
                HStack(spacing: -2) {
                    ForEach(project.sessions.prefix(Self.faces)) { Face(mood: $0.mood, color: Tone.agent($0.agent), size: 23) }
                }
                Text("\(project.sessions.count)").foregroundColor(tone.quiet).monospacedDigit()
                    .frame(width: 20, alignment: .trailing)
            }
            .padding(.horizontal, 12)
            .frame(height: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityValue(isOpen ? tr("Open") : tr("Closed"))
    }

    private func inner(_ session: PanelState.Session) -> some View {
        HStack(spacing: 10) {
            Face(mood: session.mood, color: Tone.agent(session.agent), size: 23)
            Text(tr("%@, %@", session.title, session.what)).font(.system(size: 12)).foregroundColor(tone.quiet).lineLimit(1)
            Spacer(minLength: 0)
            Text(PanelState.length(session.seconds)).font(.system(size: 12)).foregroundColor(tone.quiet).fixedSize()
            MoodTag(mood: session.mood, tone: tone)
        }
        .padding(.leading, 22).padding(.trailing, 12)
        .frame(height: 38)
        .background(tone.soft)
        .accessibilityElement(children: .combine)
    }
}
