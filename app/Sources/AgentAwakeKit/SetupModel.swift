import AppKit
import Foundation

@MainActor
public final class SetupModel: ObservableObject {
    @Published public internal(set) var state = SetupState()
    @Published public private(set) var copied = false

    private let tool: Tool?
    private let finished: () -> Void
    private var watcher: Foundation.Timer?
    private var asking = false

    /// Shows a fixed state; for drawing the window to a file.
    public init(fixed state: SetupState) {
        tool = nil
        finished = {}
        self.state = state
    }

    public init(tool: Tool, finished: @escaping () -> Void) {
        self.tool = tool
        self.finished = finished
    }

    /// Starts from the first page with what is true right now.
    public func begin() {
        stopWatching()
        copied = false
        state = SetupState()
        ask { self.state = SetupState($0) }
    }

    public func choose(_ id: String, _ on: Bool) { state.choose(id, on) }

    public func install() {
        if state.olderIsInTheWay {
            state.step = .olderSetup
        } else {
            perform(replaceOlder: false)
        }
    }

    public func replaceOlderSetup() { perform(replaceOlder: true) }

    private func perform(replaceOlder: Bool) {
        guard let tool, !state.working else { return }
        state.working = true
        let chosen = state.chosen.flatMap { ["--agent", $0] }
        let removed = state.removed.flatMap { ["--agent", $0] }
        Task.detached(priority: .userInitiated) {
            let result = Result {
                if !removed.isEmpty { try tool.setUp(["uninstall"] + removed) }
                if !chosen.isEmpty { try tool.setUp(["install"] + chosen + (replaceOlder ? ["--replace-other-copy"] : [])) }
                return try tool.setUpReport()
            }
            await self.installed(result)
        }
    }

    private func installed(_ result: Result<Report, Error>) {
        state.working = false
        switch result {
        case .success(let report):
            state.proceed(report)
            watchForTheStep()
        case .failure(let error):
            state.step = .choose
            Model.alert(tr("agent-awake could not do that"), Self.reason(error))
        }
        finished()
    }

    /// Opens Codex, or copies the command for the others.
    public func helpWithTheStep() {
        guard case .oneStep(_, _, _, let command) = state.step else { return }
        if !command.isEmpty {
            copy(command)
        } else {
            Model.openCodex()
        }
    }

    public func doTheStepLater() {
        state.postpone()
        copied = false
        ask { self.advance($0) }
    }

    public func copyPrompt() { copy(SetupState.prompt) }

    public func closed() { stopWatching() }

    private func copy(_ text: String) {
        Model.copy(text)
        copied = true
    }

    /// The step happens in another program, so look every two seconds whether it is done.
    private func watchForTheStep() {
        stopWatching()
        guard case .oneStep = state.step else { return }
        let timer = Foundation.Timer(timeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.ask { self?.advance($0) } }
        }
        RunLoop.main.add(timer, forMode: .common)
        watcher = timer
    }

    private func stopWatching() {
        watcher?.invalidate()
        watcher = nil
    }

    private func advance(_ report: Report) {
        guard case .oneStep = state.step else { return }
        let before = state.step
        state.proceed(report)
        if state.step != before { copied = false }
        if state.step == .done { stopWatching() }
    }

    private func ask(_ use: @escaping @MainActor (Report) -> Void) {
        guard let tool, !asking else { return }
        asking = true
        Task.detached(priority: .userInitiated) {
            let result = Result { try tool.setUpReport() }
            await MainActor.run {
                self.asking = false
                switch result {
                case .success(let report): use(report)
                case .failure(let error) where self.state.rows.isEmpty:
                    Model.alert(tr("agent-awake cannot start"), Self.reason(error))
                case .failure: break  // the next look may work
                }
            }
        }
    }

    private nonisolated static func reason(_ error: Error) -> String {
        if error is Tool.OtherVersion { return tr("The parts of this app do not fit together. Get it again.") }
        return (error as? Tool.Failure)?.message ?? error.localizedDescription
    }
}
