import Foundation
import XCTest
@testable import ATIV

private actor ProgressCapture {
    private var old: (@Sendable (JSONValue) -> Void)?
    private var current: (@Sendable (JSONValue) -> Void)?
    private var finish: CheckedContinuation<JSONValue, Never>?

    func remember(_ progress: @escaping @Sendable (JSONValue) -> Void) { old = progress }
    func aligning(_ progress: @escaping @Sendable (JSONValue) -> Void, started: XCTestExpectation) async -> JSONValue {
        current = progress
        return await withCheckedContinuation { finish = $0; started.fulfill() }
    }
    func emitOld() { old?(.object(["message": .string("obsolete text correction"), "fraction": .number(0.1)])) }
    func emitCurrent() { current?(.object(["message": .string("current alignment"), "fraction": .number(0.7)])) }
    func complete(_ result: JSONValue) { finish?.resume(returning: result); finish = nil }
}

@MainActor
final class TranscriptionReadinessTests: XCTestCase {
    private func fixture(segments: [JSONValue]) async throws -> (URL, URL, URL, JSONValue) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("ativ-readiness-\(UUID())")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let audio = dir.appendingPathComponent("local.wav"), document = dir.appendingPathComponent("local.json")
        try Data("opaque source fixture".utf8).write(to: audio)
        let fingerprint = try await TranscriptionSourceIdentity.fingerprint(of: audio)
        let value: JSONValue = .object(["segments": .array(segments), "provenance": .object(["modelID": .string("fixture"), "engineID": .string("fixture")])])
        try await TranscriptionDocument(source: fingerprint, transcript: value).save(to: document, sourceURL: audio)
        return (dir, audio, document, value)
    }

    private func segment(timed: Bool) -> JSONValue {
        let word: JSONValue = timed
            ? .object(["text": .string("word"), "startSeconds": .number(1), "endSeconds": .number(2)])
            : .object(["text": .string("word")])
        return .object(["text": .string("word"), "words": .array([word])])
    }

    func testPriorHelperProgressCannotOverwriteActiveAlignment() async throws {
        let (dir, audio, document, original) = try await fixture(segments: [segment(timed: true)])
        defer { try? FileManager.default.removeItem(at: dir) }
        let capture = ProgressCapture()
        let started = expectation(description: "alignment helper is active")
        let edited: JSONValue = .object(["segments": .array([.object(["text": .string("corrected"), "words": .array([])])])])
        let store = TranscriptionStore(runner: { request, progress in
            switch request["operation"]?.stringValue {
            case "catalog":
                return .object(["models": .array([.object(["id": .string("qwen3-forced-aligner-0.6b-4bit"),
                                                          "role": .string("aligner"), "installed": .bool(true)])])])
            case "edit":
                await capture.remember(progress)
                return .object(["transcript": edited])
            case "align":
                return await capture.aligning(progress, started: started)
            default:
                return .object([:])
            }
        }, capability: .init(isSupported: true, reason: "fixture"))
        store.loadCatalog()
        await store.waitForCurrentOperation()
        store.setSource(audio)
        store.loadDocument(from: document)
        await store.waitForCurrentOperation()
        store.updateSelectedText("corrected")
        store.align()
        await fulfillment(of: [started], timeout: 3)
        await capture.emitCurrent()
        for _ in 0..<50 where store.status != "current alignment" {
            try await Task.sleep(nanoseconds: 2_000_000)
        }
        XCTAssertEqual(store.status, "current alignment")
        await capture.emitOld()
        try await Task.sleep(nanoseconds: 40_000_000)
        XCTAssertEqual(store.status, "current alignment")
        XCTAssertEqual(store.progress, 0.7)
        await capture.complete(.object(["transcript": original]))
        await store.waitForCurrentOperation()
    }

    func testReadinessTracksDraftsAndReplacementDocuments() async throws {
        let (dir, _, timed, _) = try await fixture(segments: [segment(timed: true)])
        let (other, _, untimed, _) = try await fixture(segments: [segment(timed: false)])
        defer { try? FileManager.default.removeItem(at: dir); try? FileManager.default.removeItem(at: other) }
        let store = TranscriptionStore(runner: { _, _ in .object([:]) }, capability: .init(isSupported: true, reason: "fixture"))
        XCTAssertFalse(store.hasWordTiming)
        store.loadDocument(from: timed)
        await store.waitForCurrentOperation()
        XCTAssertTrue(store.hasWordTiming)
        store.updateSelectedText("corrected")
        XCTAssertFalse(store.hasWordTiming)
        store.updateSelectedText("word")
        XCTAssertTrue(store.hasWordTiming)
        store.loadDocument(from: untimed)
        await store.waitForCurrentOperation()
        XCTAssertFalse(store.hasWordTiming)
    }

    func testBenchmarkFrequentlyReadReadiness() async throws {
        guard ProcessInfo.processInfo.environment["ATIV_READINESS_BENCH"] == "1" else { throw XCTSkip("Opt-in benchmark") }
        for count in [300, 3000] {
            let (dir, _, document, _) = try await fixture(segments: Array(repeating: segment(timed: true), count: count))
            defer { try? FileManager.default.removeItem(at: dir) }
            let store = TranscriptionStore(runner: { _, _ in .object([:]) }, capability: .init(isSupported: true, reason: "fixture"))
            store.loadDocument(from: document)
            await store.waitForCurrentOperation()
            var samples: [Double] = []
            for _ in 0..<9 {
                let start = ProcessInfo.processInfo.systemUptime
                var ready = 0
                for _ in 0..<120 where store.hasWordTiming { ready += 1 }
                samples.append((ProcessInfo.processInfo.systemUptime - start) * 1000)
                XCTAssertEqual(ready, 120)
            }
            print("ATIV_READINESS segments=\(count) median_ms=\(samples.sorted()[4])")
        }
    }
}
