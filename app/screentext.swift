// Text on screen: macOS's built-in Vision text recognition, used by app/screentext.py.
//
// Reads image paths on stdin, one per line, and writes one JSON line per image:
//   {"boxes": <text-like areas found>, "lines": [{"text", "conf", "x", "y", "w", "h"}, ...]}
// Boxes are 0..1 of the picture, origin bottom-left.
//
// Two passes per image: a quick search for text-like areas (about 15 ms, any script), then, only when one
// was found, full recognition with the language detected automatically (Latin, Chinese, Japanese, Korean,
// Arabic, Cyrillic, Thai, Hindi…). Text that can be read is what counts: the quick pass alone also fires
// on patterns such as rows of windows, birds or leaves.
//
// Built on first use by screentext.py with `xcrun swiftc -O` (Xcode Command Line Tools).
import Foundation
import Vision

let out = FileHandle.standardOutput

func emit(_ obj: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: obj) {
        out.write(data)
        out.write("\n".data(using: .utf8)!)
    }
}

func round3(_ v: CGFloat) -> Double { (Double(v) * 1000).rounded() / 1000 }

while let raw = readLine() {
    let path = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if path.isEmpty { continue }
    var boxes = 0
    var lines: [[String: Any]] = []
    var failed = false
    autoreleasepool {
        let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
        let find = VNDetectTextRectanglesRequest()
        find.reportCharacterBoxes = true
        do { try handler.perform([find]) } catch { failed = true; return }
        boxes = (find.results ?? []).filter { ($0.characterBoxes?.count ?? 0) >= 2 }.count
        if boxes == 0 { return }
        let read = VNRecognizeTextRequest()
        read.recognitionLevel = .accurate
        read.usesLanguageCorrection = false
        if #available(macOS 13.0, *) { read.automaticallyDetectsLanguage = true }
        do { try handler.perform([read]) } catch { failed = true; return }
        for r in read.results ?? [] {
            guard let c = r.topCandidates(1).first else { continue }
            let b = r.boundingBox
            lines.append([
                "text": c.string, "conf": (Double(c.confidence) * 100).rounded() / 100,
                "x": round3(b.origin.x), "y": round3(b.origin.y), "w": round3(b.size.width), "h": round3(b.size.height),
            ])
        }
    }
    if failed { emit(["error": "could not read the image"]) } else { emit(["boxes": boxes, "lines": lines]) }
}
