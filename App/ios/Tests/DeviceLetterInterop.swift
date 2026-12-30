// Compiled beside Core and the authenticated request methods by device_letters_contract.py.
// No network client is linked to the test transport. Only synthetic data crosses the pipe.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

private struct Fixture: Decodable {
    let owner, session, token, installation: String
    let now: Int64
    let line: LocalLine
    let quiet: CloudFilters.Quiet
}

private struct Packet: Encodable {
    let step: String
    let now: Int64
    let url, method: String
    let headers: [String: String]
    let body: Data?
}

private struct Reply: Decodable {
    let code: Int
    let body: Data
    let drop: Bool
}

private enum Fault: Error { case contract(Int) }

private func require(_ ok: Bool, line: Int = #line) throws {
    if !ok { throw Fault.contract(line) }
}

private func unpack<T>(_ value: T?, line: Int = #line) throws -> T {
    guard let value else { throw Fault.contract(line) }
    return value
}

private func exchange<T: Decodable>(_ outbound: String) throws -> T {
    FileHandle.standardOutput.write(Data(("INTEROP " + outbound + "\n").utf8))
    let raw = try unpack(readLine())
    return try JSONDecoder().decode(T.self, from: unpack(Data(base64Encoded: raw)))
}

final class Transport {
    var now: Int64
    let token: String
    var step = "account"
    init(now: Int64, token: String) { self.now = now; self.token = token }

    func bytes(for request: URLRequest) async throws -> (AsyncStream<UInt8>, URLResponse) {
        try require(!request.httpShouldHandleCookies && request.cachePolicy == .reloadIgnoringLocalCacheData)
        let url = try unpack(request.url)
        let packet = Packet(step: step, now: now, url: url.absoluteString, method: request.httpMethod ?? "GET",
                            headers: request.allHTTPHeaderFields ?? [:], body: request.httpBody)
        let reply: Reply = try exchange(JSONEncoder().encode(packet).base64EncodedString())
        if reply.drop { throw URLError(.networkConnectionLost) }
        let response = try unpack(HTTPURLResponse(url: url, statusCode: reply.code, httpVersion: nil,
                                      headerFields: ["Content-Length": String(reply.body.count)]))
        return (AsyncStream { stream in
            for byte in reply.body { stream.yield(byte) }
            stream.finish()
        }, response)
    }
}

@main
private struct Probe {
    @MainActor static func main() async {
        do {
            let fixture: Fixture = try exchange("ready")
            let transport = Transport(now: fixture.now, token: fixture.token)
            try await run(fixture, transport)
            print("INTEROP passed")
        } catch Fault.contract(let line) {
            print("INTEROP failed line \(line)")
        } catch is DecodingError {
            print("INTEROP failed decoding")
        } catch {
            // Never print thrown values or a credential-bearing URLRequest.
            print("INTEROP failed")
        }
    }

    @MainActor private static func run(_ fixture: Fixture, _ client: Transport) async throws {
        let api = PrivateHTTP(client: client)
        let account = try unpack(AccountBinding(owner: fixture.owner, session: fixture.session))
        let line = fixture.line
        let off = try unpack(LetterClock(.init(enabled: false, start: "22:00", end: "06:00", timeZone: "UTC")))
        let on = try unpack(LetterClock(fixture.quiet))
        let stamp = Data(repeating: 1, count: 32)
        var state = DeviceLetterState(account)

        func post(_ step: String, _ op: LetterOperation, as binding: AccountBinding? = nil) async throws -> Data {
            client.step = step
            return try await api.deviceLetter(op, binding: binding ?? account, installation: fixture.installation,
                                              current: { true })
        }
        func restore() throws {
            var book = DeviceLetterBook()
            book[account] = state
            let data = try JSONEncoder().encode(book)
            let restored = try DeviceLetterBook.read(data)[account]
            try require(restored == state)
            state = restored
        }
        func consent(lost: Bool) async throws {
            let challenge = try await post("challenge", .challenge(line, off))
            let proof = try unpack(LetterProof.read(challenge, challenge: true, now: client.now, ceiling: line.expiresAt))
            try require(state.approving(expires: proof.expires_ms, now: client.now))
            try restore()
            let operation = LetterOperation.consent(line, off, nonce: try unpack(proof.nonce))
            do {
                let data = try await post(lost ? "lost-consent" : "consent", operation)
                let reply = try unpack(LetterProof.read(data, challenge: false, now: client.now, ceiling: proof.expires_ms))
                let grant = DeviceLetterState.Grant(stamp: stamp, expires: reply.expires_ms,
                                                    permit: try unpack(reply.permit), clock: off)
                try require(!lost && state.accepted(grant, now: client.now))
            } catch is URLError {
                try restore()
                try require(lost && state.grant == nil && state.pending)
            }
        }
        func revoke() async throws {
            state.close()
            try restore()
            try require(LetterProof.withdrew(try await post("revoke", .revoke)))
            state.withdrew()
        }
        func reserve() throws -> String {
            let id = try unpack(state.reserve(now: client.now, stamp: stamp))
            try restore()
            try require(state.attempt?.id == id && state.reserve(now: client.now, stamp: stamp) == nil)
            return id
        }
        func reconcile(_ id: String, _ status: LetterReceipt.Status, sent: Data? = nil) async throws {
            let data: Data
            if let sent { data = sent } else { data = try await post("receipt", .receipt(id)) }
            let reply = try unpack(LetterReceipt.read(data, request: id))
            try require(reply.status == status)
            let delivered = state.reconcile(reply, lookup: sent == nil, now: client.now)
            try require(delivered == (status == .completed))
        }

        try require(await api.verify(account))
        let stale = try unpack(AccountBinding(owner: fixture.owner, session: UUID().uuidString.lowercased()))
        do {
            _ = try await post("stale-session", .challenge(line, off), as: stale)
            throw Fault.contract(#line)
        } catch PrivateHTTP.Failure.invalidDeviceGrant {}
        try await consent(lost: true)
        try await revoke()
        // An explicit session revocation from the older client and a disabled
        // server capability both invalidate the grant. A missing route does not.
        for step in ["legacy-revoked", "feature-off"] {
            try await consent(lost: false)
            let active = try unpack(state.grant)
            do {
                _ = try await post(step, .clock(line, on, permit: active.permit))
                throw Fault.contract(#line)
            } catch PrivateHTTP.Failure.invalidDeviceGrant {
                state.close(.revoked)
            }
            try restore()
            try require(state.stop == .revoked && state.reserve(now: client.now, stamp: stamp) == nil)
            try await revoke()
        }
        try await consent(lost: false)
        let original = try unpack(state.grant)
        state.prefer(on)
        try require(state.confirm(on))
        try restore()
        let change = LetterOperation.clock(line, on, permit: original.permit)
        do {
            _ = try await post("lost-clock", change)
            throw Fault.contract(#line)
        } catch is URLError {}
        try restore()
        try require(state.pending && state.reserve(now: client.now, stamp: stamp) == nil)
        let recovered = try await post("retry-clock", change)
        let rebound = try unpack(LetterProof.read(recovered, challenge: false, now: client.now, ceiling: original.expires))
        let permit = try unpack(rebound.permit)
        try require(permit != original.permit && state.rebound(to: on, permit: permit,
                                                              expires: rebound.expires_ms, now: client.now))
        do {
            _ = try await post("stale-clock", .clock(line, off, permit: original.permit))
            throw Fault.contract(#line)
        } catch PrivateHTTP.Failure.invalidDeviceGrant {}

        let first = try reserve()
        do {
            _ = try await post("lost-send", .send(line, on, permit: permit, request: first))
            throw Fault.contract(#line)
        } catch is URLError {}
        try restore()
        client.now += 60_000
        do {
            _ = try await post("old-receipt", .receipt(first))
            throw Fault.contract(#line)
        } catch PrivateHTTP.Failure.rejected {}
        try restore()
        try require(state.pending)
        try await reconcile(first, .completed)
        try require(!state.pending && state.reserve(now: client.now, stamp: stamp) == nil)

        client.now = fixture.now + 1_860_000
        let second = try reserve()
        let response = try await post("timeout", .send(line, on, permit: permit, request: second))
        try await reconcile(second, .unknown, sent: response)
        try restore()
        try require(state.pending && state.unknown.isEmpty)
        try await revoke()
        client.now += 60_000
        try await reconcile(second, .unknown)
        try require(!state.pending && state.unknown.map(\.id) == [second])
        try await consent(lost: false)
        try require(state.reserve(now: client.now, stamp: stamp) == nil)
        client.now = fixture.now + 3_720_000
        let third = try reserve()
        let grant = try unpack(state.grant)
        do {
            _ = try await post("old-send", .send(line, off, permit: grant.permit, request: third))
            throw Fault.contract(#line)
        } catch PrivateHTTP.Failure.rejected {}
        try restore()
        client.now += 60_000
        try await reconcile(third, .missing)
        try require(state.pending)
        client.now += 1_800_000
        try await reconcile(third, .missing)
        try require(!state.pending && state.unknown.map(\.id) == [second, third])
        try require(state.reserve(now: client.now, stamp: stamp) == nil)
        client.now = grant.expires
        state.expired(at: client.now)
        try require(state.grant == nil && state.stop == .expired)
        try require(state.reserve(now: client.now, stamp: stamp) == nil)
        do {
            _ = try await post("expired", .clock(line, off, permit: grant.permit))
            throw Fault.contract(#line)
        } catch PrivateHTTP.Failure.invalidDeviceGrant {}
    }
}
