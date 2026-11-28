import XCTest
@testable import ATIV

final class TranscriptionCuePreviewTests: XCTestCase {
    private func cue(_ text: String, _ start: Double?, _ end: Double?) -> JSONValue {
        .object(["text": .string(text), "startSeconds": start.map(JSONValue.number) ?? .null,
                 "endSeconds": end.map(JSONValue.number) ?? .null])
    }

    func testIndexedLookupKeepsGapsAndExclusiveEndBoundaries() {
        let a = cue("a", 1, 2)
        let b = cue("b", 3, 4)
        let c = cue("c", 4, 5)
        let noStart = cue("duration only", nil, 9)
        let preview = TranscriptionCuePreview([a, b, noStart, c])
        XCTAssertEqual(preview.duration, 9)
        XCTAssertEqual(preview.activeCue(at: 1), a)
        XCTAssertNil(preview.activeCue(at: 2))
        XCTAssertNil(preview.activeCue(at: 2.9))
        XCTAssertEqual(preview.activeCue(at: 3), b)
        XCTAssertEqual(preview.activeCue(at: 4), c)
        XCTAssertNil(preview.activeCue(at: 5))
        XCTAssertNil(preview.activeCue(at: .nan))
        XCTAssertEqual(TranscriptionCuePreview().duration, 1)
    }

    func testOverlappingOrUnorderedCuesKeepOriginalPreference() {
        let first = cue("first in wire order", 2, 6)
        let second = cue("earlier start", 1, 5)
        let inverted = cue("never active", 8, 7)
        let preview = TranscriptionCuePreview([first, inverted, second])
        XCTAssertEqual(preview.duration, 7)
        XCTAssertEqual(preview.activeCue(at: 1), second)
        XCTAssertEqual(preview.activeCue(at: 2), first)
        XCTAssertEqual(preview.activeCue(at: 5), first)
        XCTAssertNil(preview.activeCue(at: 6))
    }
}
