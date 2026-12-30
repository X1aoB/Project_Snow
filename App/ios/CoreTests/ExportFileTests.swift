import Foundation
import XCTest
@testable import SnowCore

final class ExportFileTests: XCTestCase {
    func testNamesAndSizesAreRestrictedOnTheNativeSide() {
        let limit = 80 * 1024 * 1024
        XCTAssertNotNil(ExportRequest(name: "小吉终端-记录.json", mime: "application/json", size: limit))
        XCTAssertNotNil(ExportRequest(name: "记录.snow", mime: "application/octet-stream", size: limit + 51))
        XCTAssertNil(ExportRequest(name: "记录.snow", mime: "application/octet-stream", size: limit + 52))
        XCTAssertNil(ExportRequest(name: "记录.json", mime: "application/json", size: limit + 1))
        XCTAssertNil(ExportRequest(name: "图.png", mime: "image/png", size: 0))
        XCTAssertNil(ExportRequest(name: "图.png", mime: "application/json", size: 12))
        XCTAssertNil(ExportRequest(name: "图.svg", mime: "image/svg+xml", size: 12))
        for name in ["../a.txt", "/a.txt", "a\\b.txt", "a.txt\n", "a.txt.html", "a.b.txt",
                     "a\u{202e}.txt", " .txt", "a .txt", String(repeating: "字", count: 61) + ".txt"] {
            XCTAssertNil(ExportRequest(name: name, mime: "text/plain", size: 12))
        }
    }

    private func invalid(_ action: () async throws -> Void) async {
        do { try await action(); XCTFail("Invalid fragment accepted") }
        catch ExportFile.Failure.invalid {}
        catch { XCTFail("Unexpected failure") }
    }

    func testOnlyPNGCaresAboutImageHeaderAndOffersSharing() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        for (name, type) in [("codes.txt", "text/plain"), ("history.json", "application/json"),
                             ("backup.snow", "application/octet-stream")] {
            let record = try XCTUnwrap(ExportRequest(name: name, mime: type, size: 65))
            XCTAssertFalse(record.canShare)
        }
        let png = try XCTUnwrap(Data(base64Encoded:
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
        let card = try XCTUnwrap(ExportRequest(name: "合照.png", mime: "image/png", size: png.count))
        XCTAssertTrue(card.canShare)
        let file = try ExportFile(card, under: root)
        let invalidBytes = Data(repeating: 0, count: png.count).base64EncodedString()
        await invalid { try await file.append(offset: 0, encoded: invalidBytes) }
        try await file.append(offset: 0, encoded: png.base64EncodedString())
        let source = try await file.seal()
        XCTAssertEqual(try Data(contentsOf: source), png)
    }

    func testOnlyCompleteOrderedBytesReachAnIsolatedFile() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let n = ExportFile.chunkSize
        let request = try XCTUnwrap(ExportRequest(name: "sample.txt", mime: "text/plain", size: n + 1))
        let bytes = Data(repeating: 97, count: n)
        let encoded = bytes.base64EncodedString()
        let one = try ExportFile(request, under: root)
        let two = try ExportFile(request, under: root)
        await invalid { try await one.append(offset: 0, encoded: "YQ==") }
        await invalid { try await one.append(offset: 0, encoded: encoded + "YQ==") }
        await invalid { try await one.append(offset: 1, encoded: encoded) }
        try await one.append(offset: 0, encoded: encoded)
        await invalid { try await one.append(offset: 0, encoded: encoded) }
        await invalid { try await one.append(offset: n, encoded: "!!!!") }
        await invalid { _ = try await one.seal() }
        try await one.append(offset: n, encoded: "Yg==")
        let first = try await one.seal()
        XCTAssertEqual(try Data(contentsOf: first), bytes + Data([98]))
        await invalid { _ = try await one.seal() }
        await invalid { try await one.append(offset: n + 1, encoded: "Yg==") }
        try await two.append(offset: 0, encoded: encoded)
        try await two.append(offset: n, encoded: "Yw==")
        let second = try await two.seal()
        XCTAssertEqual(try Data(contentsOf: second), bytes + Data([99]))
        XCTAssertNotEqual(first.deletingLastPathComponent(), second.deletingLastPathComponent())
    }

    func testAbandoningAPartialExportRemovesOnlyItsOwnFiles() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        let request = try XCTUnwrap(ExportRequest(name: "one.txt", mime: "text/plain", size: 4))
        var file: ExportFile? = try ExportFile(request, under: root)
        XCTAssertNotNil(file)
        let neighbor = root.appendingPathComponent("unrelated")
        try Data().write(to: neighbor)
        file = nil
        XCTAssertEqual(try fm.contentsOfDirectory(atPath: root.path), ["unrelated"])
    }
}
