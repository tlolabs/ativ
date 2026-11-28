// SPDX-License-Identifier: GPL-3.0-or-later

/// Cues are replaced as a batch, but playback reads them on every slider update.
struct TranscriptionCuePreview {
    let cues: [JSONValue]
    let duration: Double

    private struct Interval {
        let index: Int
        let start: Double
        let end: Double
    }
    private let intervals: [Interval]
    private let orderedAndDisjoint: Bool

    init(_ cues: [JSONValue] = []) {
        self.cues = cues
        var duration = 1.0
        var intervals: [Interval] = []
        intervals.reserveCapacity(cues.count)
        var ordered = true
        for (index, cue) in cues.enumerated() {
            guard let end = cue["endSeconds"]?.doubleValue else { continue }
            duration = max(duration, end)
            guard let start = cue["startSeconds"]?.doubleValue, start < end else { continue }
            if let previousEnd = intervals.last?.end, start < previousEnd { ordered = false }
            intervals.append(.init(index: index, start: start, end: end))
        }
        self.duration = duration
        self.intervals = intervals
        orderedAndDisjoint = ordered
    }

    func activeCue(at time: Double) -> JSONValue? {
        guard orderedAndDisjoint else {
            // The original picker preferred the first matching array entry.
            return intervals.first { time >= $0.start && time < $0.end }.map { cues[$0.index] }
        }
        var low = 0, high = intervals.count
        while low < high {
            let mid = low + (high - low) / 2
            if intervals[mid].end <= time { low = mid + 1 }
            else { high = mid }
        }
        guard low < intervals.count, time >= intervals[low].start else { return nil }
        return cues[intervals[low].index]
    }
}
