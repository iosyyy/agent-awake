import Foundation

/// Runs the installed command line tool.
public struct Tool: Sendable {
    public struct Failure: Error {
        public var message: String
    }

    /// The tool answered, but in a form this app does not know: one of the two is from another version.
    public struct OtherVersion: Error {}

    public let home: URL
    /// The program that came with the app; it installs itself.
    private let bundled: URL?

    public init(
        environment: [String: String] = ProcessInfo.processInfo.environment,
        bundled: URL? = Bundle.main.url(forResource: "agent-awake", withExtension: nil)
    ) {
        self.bundled = bundled
        if let path = environment["AGENT_AWAKE_HOME"], !path.isEmpty {
            home = URL(fileURLWithPath: path)
        } else {
            home = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share/agent-awake")
        }
    }

    public var program: URL { home.appendingPathComponent("bin/agent-awake") }
    public var log: URL { home.appendingPathComponent("log") }
    public var installed: Bool { FileManager.default.isExecutableFile(atPath: program.path) }

    /// Blocks until the command ends, or a little longer than `timeout`, so call it away from the main thread.
    ///
    /// The output goes to files without a name rather than to pipes: a pipe can fill up, and it stays open
    /// as long as any process the command started still holds it.
    @discardableResult
    public func run(_ arguments: [String], timeout: TimeInterval = 20) throws -> Data {
        try run(program, arguments, timeout)
    }

    /// The same with the program inside the app, which works before anything is installed.
    @discardableResult
    public func setUp(_ arguments: [String]) throws -> Data {
        guard let bundled else { throw Failure(message: tr("This build of the app has no installer in it.")) }
        return try run(bundled, arguments, 200)  // `uninstall` may wait 170 for a password
    }

    private func run(_ program: URL, _ arguments: [String], _ timeout: TimeInterval) throws -> Data {
        let output = try Self.unnamedFile(), errors = try Self.unnamedFile()
        let process = Process()
        let ended = DispatchSemaphore(value: 0)
        process.executableURL = program
        process.arguments = arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = errors
        process.terminationHandler = { _ in ended.signal() }
        try process.run()
        if ended.wait(timeout: .now() + timeout) == .timedOut {
            process.terminate()
            if ended.wait(timeout: .now() + 2) == .timedOut { kill(process.processIdentifier, SIGKILL) }
            throw Failure(message: tr("It did not answer within %ld seconds.", Int(timeout.rounded(.up))))
        }
        guard process.terminationStatus == 0 else {
            let message = String(decoding: try Self.contents(errors), as: UTF8.self)
            throw Failure(message: message.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        return try Self.contents(output)
    }

    public func report() throws -> Report { try Self.decode(try run(["status", "--json"])) }

    public func history() throws -> History {
        let data = try run(["history", "--json"])
        do { return try History.decode(data) } catch { throw OtherVersion() }
    }

    public func setUpReport() throws -> Report { try Self.decode(try setUp(["status", "--json"])) }

    private static func decode(_ data: Data) throws -> Report {
        do { return try Report.decode(data) } catch { throw OtherVersion() }
    }

    private static func unnamedFile() throws -> FileHandle {
        let path = FileManager.default.temporaryDirectory.appendingPathComponent("agent-awake-\(UUID().uuidString)").path
        let descriptor = open(path, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        unlink(path)
        return FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    }

    private static func contents(_ file: FileHandle) throws -> Data {
        try file.seek(toOffset: 0)
        return try file.read(upToCount: 1 << 20) ?? Data()  // an answer is a few kilobytes
    }
}
