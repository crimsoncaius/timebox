import Foundation
import Synchronization
import TimeboxCore

private func milliseconds(_ duration: Duration) -> Int {
    let value = duration.components
    return Int(min(60000, value.seconds * 1000 + value.attoseconds / 1_000_000_000_000_000))
}

// The caller can stop waiting while the native worker is still running.
final class OwnerTiming: Sendable {
    typealias Instant = ContinuousClock.Instant
    private let times = Mutex<(start: Instant?, end: Instant?)>((nil, nil))

    func start(at now: Instant = .now) { times.withLock { $0.start = now } }
    func finish(at now: Instant = .now) { times.withLock { $0.end = now } }

    func elapsed(at now: Instant, includePartial: Bool = false) -> Int? {
        times.withLock {
            guard let start = $0.start, start <= now else { return nil }
            if let end = $0.end, end <= now { return milliseconds(end - start) }
            return includePartial ? milliseconds(now - start) : nil
        }
    }
}

/// The phone suggests a destination. The API applies the confidence and timer gates.
actor PhoneQuickOwner {
    static let shared = PhoneQuickOwner()
    private var running = false
    private let initialization = OwnerTiming()
    private let model: Task<QuickOwnerModel?, Never>

    init() {
        model = Task.detached(priority: .userInitiated) { [initialization] in
            guard ProcessInfo.processInfo.physicalMemory >= 3_000_000_000 else { return nil }
            initialization.start()
            guard let model = try? QuickOwnerModel(),
                  model.score("Track reading")["choice"].string != nil else { return nil }
            initialization.finish()
            return model
        }
    }

    func warm() async -> Bool { await model.value != nil }

    func predict(_ message: String, budget: Duration = .milliseconds(150)) async -> JSON {
        let start = ContinuousClock.now
        let wasWarm = initialization.elapsed(at: start) != nil
        let inference = OwnerTiming()
        func measured(_ value: JSON) -> JSON {
            let now = ContinuousClock.now
            var result = value
            result["elapsed_ms"] = .int(milliseconds(now - start))
            result["model_was_warm"] = .bool(wasWarm)
            if let ms = initialization.elapsed(at: now) { result["model_init_ms"] = .int(ms) }
            if let ms = inference.elapsed(at: now, includePartial: true) { result["inference_ms"] = .int(ms) }
            return result
        }
        guard budget > .zero else { return measured(["reason": "timeout"]) }
        guard !running else { return measured(["reason": "busy"]) }
        running = true
        let cutoff = start + budget
        let (results, continuation) = AsyncStream<JSON>.makeStream()
        // Native calls cannot be cancelled. Keep the slot until the worker actually returns.
        Task.detached(priority: .userInitiated) { [model] in
            let runtime = await model.value
            let result: JSON = .now >= cutoff
                ? ["reason": "timeout"]
                : (runtime?.score(message, inference: inference) ?? ["reason": "unavailable"])
            await self.finished()
            continuation.yield(result)
            continuation.finish()
        }
        let deadline = Task {
            try await Task.sleep(until: cutoff, clock: .continuous)
            continuation.finish()
        }
        defer { deadline.cancel() }
        var iterator = results.makeAsyncIterator()
        return measured(await iterator.next() ?? ["reason": "timeout"])
    }

    private func finished() { running = false }
}

private struct QuickOwnerModel: Sendable {
    private let labels = ["battle_plan", "change_history", "chronicle", "clarify", "continue",
                          "day", "goals", "habits", "internal", "recurring", "settings", "task_types", "trends"]
    private let path: String
    private let tokenizer: QuickByteBPE

    init() throws {
        let folder = Bundle.main.bundleURL.appendingPathComponent("QuickOwner")
        path = folder.appendingPathComponent("owner.onnx").path
        tokenizer = try QuickByteBPE(data: Data(contentsOf: folder.appendingPathComponent("tokenizer.json")))
    }

    func score(_ text: String, inference: OwnerTiming? = nil) -> JSON {
        guard let ids = tokenizer.encode(text) else { return ["reason": "unsupported"] }
        var scores = [Float](repeating: 0, count: labels.count)
        inference?.start()
        let success = TBQuickOwnerScore(path, ids, &scores)
        inference?.finish()
        guard success,
              scores.allSatisfy({ (0...1).contains($0) }),
              abs(scores.reduce(0, +) - 1) < 0.00001,
              let best = scores.indices.max(by: { scores[$0] < scores[$1] }) else {
            return ["reason": "invalid"]
        }
        return ["choice": .string(labels[best]), "confidence": .double(Double(scores[best]))]
    }
}

/// Printable ASCII subset of the pinned ByteLevel tokenizer, shared limits with Android.
struct QuickByteBPE: Sendable {
    private struct File: Decodable {
        struct Token: Decodable { let content: String }
        struct Model: Decodable { let vocab: [String: Int64]; let merges: [[String]] }
        let added_tokens: [Token]
        let model: Model
    }
    private let added: [String]
    private let vocab: [String: Int64]
    private let ranks: [String: Int]
    private static let split = try! NSRegularExpression(pattern: "'s|'t|'re|'ve|'m|'ll|'d| ?[a-zA-Z]+| ?[0-9]+| ?[^ a-zA-Z0-9]+| ")

    init(data: Data) throws {
        let file = try JSONDecoder().decode(File.self, from: data)
        added = file.added_tokens.map(\.content)
        vocab = file.model.vocab
        var ranks = [String: Int]()
        for (rank, pair) in file.model.merges.enumerated() {
            ranks[pair.joined(separator: "\0")] = rank
        }
        self.ranks = ranks
    }

    func encode(_ text: String) -> [Int64]? {
        guard text.utf8.count <= 256, text.utf8.allSatisfy({ (32...126).contains($0) }),
              text.contains(where: { $0 != " " }), !added.contains(where: { text.contains($0) }) else { return nil }
        var ids: [Int64] = [50281]
        let range = NSRange(text.startIndex..., in: text)
        for match in Self.split.matches(in: text, range: range) {
            let word = (text as NSString).substring(with: match.range)
            var parts = word.map { $0 == " " ? "Ġ" : String($0) }
            while parts.count > 1 {
                var best = Int.max
                var index = 0
                for i in 0..<(parts.count - 1) {
                    if let rank = ranks[parts[i] + "\0" + parts[i + 1]], rank < best {
                        best = rank
                        index = i
                    }
                }
                if best == Int.max { break }
                let suffix = parts.remove(at: index + 1)
                parts[index] += suffix
            }
            for part in parts {
                guard ids.count <= 22, let token = vocab[part] else { return nil }
                ids.append(token)
            }
        }
        ids.append(50282)
        return ids + [Int64](repeating: 50283, count: 64 - ids.count)
    }
}
