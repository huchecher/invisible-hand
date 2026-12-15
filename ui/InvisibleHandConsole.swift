import AppKit
import Carbon
import Combine
import Foundation
import SwiftUI

// MARK: - Design System: Obsidian Carbon & Moonlight Wireframes (Raycast × Linear × Alcove)

private enum DS {
    // 4-Step Obsidian Surface Ladder (Cool Blue-Tinted Near-Black, Zero Muddy Gray)
    static let canvasL0 = Color(red: 0.031, green: 0.035, blue: 0.047)       // #08090C
    static let wellL1 = Color.white.opacity(0.035)                           // Recessed precision well
    static let surfaceL2 = Color.white.opacity(0.058)                        // Resting tactile pill
    static let surfaceL2Hover = Color.white.opacity(0.098)                   // Hovered tactile pill

    // 4-Step White Opacity Ink Hierarchy (Linear Standard)
    static let inkPrimary = Color(red: 0.969, green: 0.973, blue: 0.980)     // #F7F8FA (97%)
    static let inkSecondary = Color.white.opacity(0.64)
    static let inkTertiary = Color.white.opacity(0.38)
    static let hairline = Color.white.opacity(0.074)
    static let specularTop = Color.white.opacity(0.185)

    // Restrained Bioluminescent Signal Accents (Strictly reserved for living indicators)
    static let cyan = Color(red: 0.22, green: 0.78, blue: 0.97)              // #38C7F7
    static let indigo = Color(red: 0.52, green: 0.44, blue: 0.96)            // #8570F5
    static let emerald = Color(red: 0.20, green: 0.83, blue: 0.60)           // #34D399
    static let amber = Color(red: 0.96, green: 0.66, blue: 0.16)             // #F5A829
    static let rose = Color(red: 0.95, green: 0.27, blue: 0.37)              // #F2455E

    // Mathematical Concentric Geometry: R_inner = R_outer - Padding
    static let vesselWidth: CGFloat = 368
    static let outerRadius: CGFloat = 20
    static let outerPadding: CGFloat = 10
    static let innerRadius: CGFloat = 10    // 20 - 10 = 10
    static let subRadius: CGFloat = 7       // 10 - 3 = 7

    // Calibrated Fluid Spring Physics
    static let morphSpring = Animation.spring(response: 0.32, dampingFraction: 0.78, blendDuration: 0.06)
    static let tabSpring = Animation.spring(response: 0.25, dampingFraction: 0.82)
    static let microSpring = Animation.spring(response: 0.18, dampingFraction: 0.76)
}

enum DeckTab: String, CaseIterable {
    case control = "control"
    case replay = "replay"
    case trust = "trust"

    var title: String {
        switch self {
        case .control: return "控制台"
        case .replay: return "时光回放"
        case .trust: return "记忆与护盾"
        }
    }

    var symbol: String {
        switch self {
        case .control: return "slider.horizontal.3"
        case .replay: return "film"
        case .trust: return "shield.lefthalf.filled"
        }
    }
}

// MARK: - API Models

struct HandsHealth: Codable {
    let ax: Bool
    let web: Bool
    let vision: Bool
    let mcp: Bool
}

struct BudgetInfo: Codable, Equatable {
    let steps_used: Int
    let max_steps: Int
}

struct RecorderStateInfo: Codable {
    let recording: Bool
    let name: String
    let step_count: Int
}

struct ProactiveSuggestionModel: Codable, Equatable {
    let signature: String
    let occurrences: Int
    let prompt: String
}

struct PlaybookPreviewItem: Codable, Identifiable, Equatable {
    let name: String
    let description: String?
    let app_name: String
    let step_count: Int
    let has_vars: Bool
    var id: String { name }
}

struct ReplayStepItem: Codable, Identifiable, Equatable {
    let step: Int
    let ts: String
    let app: String
    let action: String
    let ok: Bool
    let ui_diff: String?
    let frame: String?
    var id: Int { step }
}

struct ReplaySessionPreview: Codable, Equatable {
    let session_id: String
    let primary_app: String
    let started_at: String
    let steps: [ReplayStepItem]
}

struct MemoryPreviewItem: Codable, Identifiable, Equatable {
    let category: String
    let key: String
    let value: String
    let hit_count: Int?
    var id: String { "\(category)::\(key)" }
}

struct TrustSummaryInfo: Codable, Equatable {
    let apps_touched: [String]
    let active_taints: Int
    let memories: [MemoryPreviewItem]
}

struct ApprovalCardModel: Codable, Identifiable, Equatable {
    let approval_id: String
    let level: String
    let reason: String
    let action_summary: String
    let app_name: String
    let agent_id: String
    let status: String
    let remaining_seconds: Int
    var id: String { approval_id }
}

struct UIStateResponse: Codable {
    let ok: Bool
    let version: String?
    let state_light: String
    let state_label: String
    let capsule_label: String?
    let pinned_apps: String?
    let panic_locked: Bool
    let profile: String
    let delay_scale: Double?
    let hands: HandsHealth
    let budget: BudgetInfo
    let recorder: RecorderStateInfo?
    let undo_available: Bool?
    let proactive_suggestion: ProactiveSuggestionModel?
    let playbooks_preview: [PlaybookPreviewItem]?
    let latest_replay: ReplaySessionPreview?
    let trust_summary: TrustSummaryInfo?
    let pending_approvals: [ApprovalCardModel]
}

// MARK: - Tactile Micro-Interaction Button Styles

struct TactilePillButtonStyle: ButtonStyle {
    var active: Bool = false
    var tint: Color = DS.inkPrimary
    var activeFillOpacity: Double = 0.13
    var radius: CGFloat = DS.subRadius
    @State private var hovered = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .fill(active ? tint.opacity(hovered ? activeFillOpacity + 0.05 : activeFillOpacity) : (hovered ? DS.surfaceL2Hover : DS.surfaceL2))
                    .overlay(
                        RoundedRectangle(cornerRadius: radius, style: .continuous)
                            .stroke(
                                LinearGradient(
                                    colors: [
                                        active ? tint.opacity(0.42) : Color.white.opacity(hovered ? 0.16 : 0.095),
                                        active ? tint.opacity(0.14) : Color.white.opacity(0.02)
                                    ],
                                    startPoint: .top,
                                    endPoint: .bottom
                                ),
                                lineWidth: 0.75
                            )
                    )
            )
            .scaleEffect(configuration.isPressed ? 0.96 : 1.0)
            .animation(DS.microSpring, value: configuration.isPressed)
            .animation(.easeOut(duration: 0.14), value: hovered)
            .onHover { h in hovered = h }
    }
}

struct TactileIconButton: View {
    let symbol: String
    var tint: Color = DS.inkSecondary
    var active: Bool = false
    var helpText: String = ""
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundColor(active ? tint : (hovered ? DS.inkPrimary : tint))
                .frame(width: 24, height: 24)
        }
        .buttonStyle(TactilePillButtonStyle(active: active, tint: tint, radius: DS.subRadius))
        .onHover { h in hovered = h }
        .help(helpText)
    }
}

// MARK: - ViewModel & Authenticated Keyframe Loader

final class ConsoleViewModel: ObservableObject {
    @Published var connected: Bool = false
    @Published var versionText: String = "5.4.0"
    @Published var stateLight: String = "ready"
    @Published var stateLabel: String = "静默巡航待命 · 零光标干扰"
    @Published var capsuleLabel: String = "静默待命"
    @Published var panicLocked: Bool = false
    @Published var profile: String = "brisk"
    @Published var rhythmProgress: Double = 0.28
    @Published var isDraggingSlider: Bool = false
    @Published var budget = BudgetInfo(steps_used: 0, max_steps: 60)
    @Published var isRecordingTeach: Bool = false
    @Published var recordedSteps: Int = 0
    @Published var undoAvailable: Bool = false
    @Published var proactiveSuggestion: ProactiveSuggestionModel? = nil
    @Published var playbooks: [PlaybookPreviewItem] = []
    @Published var latestReplay: ReplaySessionPreview? = nil
    @Published var selectedStepIndex: Int = 0
    @Published var currentFrameImage: NSImage? = nil
    @Published var trustSummary = TrustSummaryInfo(apps_touched: [], active_taints: 0, memories: [])
    @Published var pendingApprovals: [ApprovalCardModel] = []

    // UI Presentation State
    @Published var collapsedToIsland: Bool = false
    @Published var activeTab: DeckTab = .control
    @Published var showSystemDrawer: Bool = false
    @Published var toastBanner: String = ""

    var onApprovalArrived: (() -> Void)?
    var onAllApprovalsCleared: (() -> Void)?
    var onStateColorChanged: ((NSColor) -> Void)?
    var onGeometryInvalidated: (() -> Void)?

    private var timer: Timer?
    private var lastApprovalIds: Set<String> = []
    private var lastLoadedFrameKey: String = ""
    private let frameCache = NSCache<NSString, NSImage>()
    private var debounceWork: DispatchWorkItem?
    private let baseURL = URL(string: "http://127.0.0.1:17880")!
    private let session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:] // Strictly bypass HTTP_PROXY on loopback!
        cfg.timeoutIntervalForRequest = 1.5
        cfg.timeoutIntervalForResource = 2.5
        return URLSession(configuration: cfg)
    }()

    init() {
        startPolling()
    }

    private func readDaemonToken() -> String {
        let path = (NSHomeDirectory() as NSString).appendingPathComponent(".invisible-hand/daemon.token")
        if let raw = try? String(contentsOfFile: path, encoding: .utf8) {
            return raw.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return ""
    }

    func startPolling() {
        pollOnce()
        timer = Timer.scheduledTimer(withTimeInterval: 0.55, repeats: true) { [weak self] _ in
            self?.pollOnce()
        }
        RunLoop.main.add(timer!, forMode: .common)
    }

    func pollOnce() {
        let token = readDaemonToken()
        guard !token.isEmpty else { return }
        var req = URLRequest(url: baseURL.appendingPathComponent("/api/ui-state"))
        req.setValue(token, forHTTPHeaderField: "X-IHand-Token")

        session.dataTask(with: req) { [weak self] data, resp, err in
            guard let self = self else { return }
            guard err == nil,
                  let http = resp as? HTTPURLResponse, http.statusCode == 200,
                  let data = data,
                  let decoded = try? JSONDecoder().decode(UIStateResponse.self, from: data)
            else {
                DispatchQueue.main.async {
                    self.connected = false
                    self.stateLight = "offline"
                    self.stateLabel = "守护服务重连中"
                    self.capsuleLabel = "离线重连"
                    self.onStateColorChanged?(NSColor.systemGray)
                }
                return
            }

            DispatchQueue.main.async {
                var needsResize = false
                self.connected = true
                if let v = decoded.version {
                    self.versionText = v
                }
                self.stateLight = decoded.state_light
                self.stateLabel = decoded.state_label
                self.capsuleLabel = decoded.capsule_label ?? decoded.state_label
                self.panicLocked = decoded.panic_locked
                self.budget = decoded.budget

                if !self.isDraggingSlider && self.profile != decoded.profile {
                    self.profile = decoded.profile
                    self.rhythmProgress = Self.defaultProgress(for: decoded.profile)
                }
                if let rec = decoded.recorder {
                    self.isRecordingTeach = rec.recording
                    self.recordedSteps = rec.step_count
                }
                self.undoAvailable = decoded.undo_available ?? false

                if self.proactiveSuggestion != decoded.proactive_suggestion {
                    self.proactiveSuggestion = decoded.proactive_suggestion
                    needsResize = true
                }
                let incomingPbs = decoded.playbooks_preview ?? []
                if self.playbooks.isEmpty != incomingPbs.isEmpty || self.playbooks.count != incomingPbs.count {
                    needsResize = true
                }
                self.playbooks = incomingPbs

                if let ts = decoded.trust_summary {
                    if self.trustSummary.memories.count != ts.memories.count {
                        needsResize = true
                    }
                    self.trustSummary = ts
                }

                if let rep = decoded.latest_replay {
                    let sessionChanged = (self.latestReplay?.session_id != rep.session_id) || (self.latestReplay?.steps.count != rep.steps.count)
                    if (self.latestReplay == nil) != rep.steps.isEmpty {
                        needsResize = true
                    }
                    self.latestReplay = rep
                    if sessionChanged {
                        self.selectedStepIndex = max(0, rep.steps.count - 1)
                        self.loadSelectedKeyframeIfNeeded()
                        needsResize = true
                    }
                } else if self.latestReplay != nil {
                    self.latestReplay = nil
                    needsResize = true
                }

                let newIds = Set(decoded.pending_approvals.map { $0.approval_id })
                let added = newIds.subtracting(self.lastApprovalIds)
                let hadPending = !self.lastApprovalIds.isEmpty
                if self.pendingApprovals.count != decoded.pending_approvals.count {
                    needsResize = true
                }
                self.lastApprovalIds = newIds
                self.pendingApprovals = decoded.pending_approvals

                if !added.isEmpty {
                    NSSound(named: NSSound.Name("Glass"))?.play()
                    self.onApprovalArrived?()
                } else if hadPending && newIds.isEmpty {
                    self.onAllApprovalsCleared?()
                } else if needsResize {
                    self.onGeometryInvalidated?()
                }
                self.onStateColorChanged?(self.nsColorForLight(decoded.state_light))
            }
        }.resume()
    }

    func selectReplayStep(_ index: Int) {
        guard let steps = latestReplay?.steps, !steps.isEmpty else { return }
        let clamped = max(0, min(steps.count - 1, index))
        selectedStepIndex = clamped
        loadSelectedKeyframeIfNeeded()
    }

    func loadSelectedKeyframeIfNeeded() {
        guard let rep = latestReplay,
              selectedStepIndex >= 0,
              selectedStepIndex < rep.steps.count else {
            currentFrameImage = nil
            return
        }
        let step = rep.steps[selectedStepIndex]
        guard let fname = step.frame, !fname.isEmpty else {
            lastLoadedFrameKey = ""
            currentFrameImage = nil
            return
        }
        let cacheKey = "\(rep.session_id)/\(fname)"
        if cacheKey == lastLoadedFrameKey, currentFrameImage != nil {
            return
        }
        if let cached = frameCache.object(forKey: cacheKey as NSString) {
            lastLoadedFrameKey = cacheKey
            currentFrameImage = cached
            return
        }
        let token = readDaemonToken()
        let url = baseURL.appendingPathComponent("/api/replays/\(rep.session_id)/frame/\(fname)")
        var req = URLRequest(url: url)
        req.setValue(token, forHTTPHeaderField: "X-IHand-Token")
        session.dataTask(with: req) { [weak self] data, resp, _ in
            guard let self = self,
                  let http = resp as? HTTPURLResponse, http.statusCode == 200,
                  let data = data,
                  let img = NSImage(data: data) else { return }
            self.frameCache.setObject(img, forKey: cacheKey as NSString)
            DispatchQueue.main.async {
                self.lastLoadedFrameKey = cacheKey
                self.currentFrameImage = img
            }
        }.resume()
    }

    static func defaultProgress(for profile: String) -> Double {
        switch profile {
        case "instant": return 0.0
        case "brisk": return 0.28
        case "careful": return 0.65
        case "slow": return 1.0
        default: return 0.28
        }
    }

    var estimatedSeconds: Double {
        let p = max(0.0, min(1.0, rhythmProgress))
        return (p * p * 2.4 + p * 0.6)
    }

    var rhythmGearMeta: (symbol: String, title: String) {
        let p = rhythmProgress
        if p < 0.10 { return ("bolt.fill", "极速直驱") }
        if p < 0.46 { return ("wind", "敏捷灵动") }
        if p < 0.80 { return ("shield.lefthalf.filled", "谨慎巡航") }
        return ("tortoise.fill", "深度慢放")
    }

    func updateRhythmFromSlider(_ progress: Double, commitNow: Bool) {
        let clamped = max(0.0, min(1.0, progress))
        self.rhythmProgress = clamped

        let chosenProfile: String
        let scale: Double
        if clamped < 0.10 {
            chosenProfile = "instant"; scale = 0.0
        } else if clamped < 0.46 {
            chosenProfile = "brisk"; scale = 0.5 + (clamped - 0.10) / 0.36 * 0.9
        } else if clamped < 0.80 {
            chosenProfile = "careful"; scale = 0.75 + (clamped - 0.46) / 0.34 * 0.65
        } else {
            chosenProfile = "slow"; scale = 0.85 + (clamped - 0.80) / 0.20 * 0.45
        }
        self.profile = chosenProfile

        debounceWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.postJSON("/api/profile", body: ["profile": chosenProfile, "delay_scale": scale])
        }
        debounceWork = work
        if commitNow {
            DispatchQueue.main.async(execute: work)
        } else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.12, execute: work)
        }
    }

    private func flashToast(_ msg: String) {
        withAnimation(DS.microSpring) {
            self.toastBanner = msg
        }
        self.onGeometryInvalidated?()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.2) { [weak self] in
            guard let self = self else { return }
            if self.toastBanner == msg {
                withAnimation(.easeOut(duration: 0.2)) {
                    self.toastBanner = ""
                }
                self.onGeometryInvalidated?()
            }
        }
    }

    private func postJSON(_ path: String, body: [String: Any], completion: (([String: Any]?) -> Void)? = nil) {
        let token = readDaemonToken()
        var req = URLRequest(url: baseURL.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue(token, forHTTPHeaderField: "X-IHand-Token")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        session.dataTask(with: req) { [weak self] data, _, _ in
            var parsed: [String: Any]? = nil
            if let data = data {
                parsed = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            }
            DispatchQueue.main.async {
                completion?(parsed)
                self?.pollOnce()
            }
        }.resume()
    }

    func togglePanic() {
        let next = !panicLocked
        self.panicLocked = next
        postJSON("/api/panic", body: ["locked": next])
    }

    func toggleTeachRecorder() {
        if isRecordingTeach {
            NSSound(named: NSSound.Name("Pop"))?.play()
            postJSON("/api/recorder/stop", body: [:]) { [weak self] res in
                let cnt = (res?["step_count"] as? Int) ?? 0
                self?.flashToast(cnt > 0 ? "已保存为可复用剧本 (\(cnt) 步)" : "录制已结束（未捕获动作）")
            }
        } else {
            NSSound(named: NSSound.Name("Tink"))?.play()
            postJSON("/api/recorder/start", body: [:])
        }
    }

    func runPlaybookQuick(_ item: PlaybookPreviewItem) {
        if item.has_vars {
            flashToast("该剧本含动态参数，请通过智能体调用")
            return
        }
        flashToast("后台直驱执行 · \(item.name)")
        postJSON("/api/playbooks/\(item.name)/run", body: ["variables": [:], "verify_at_end": true]) { [weak self] res in
            let ok = (res?["ok"] as? Bool) ?? false
            self?.flashToast(ok ? "剧本闭环完成 · \(item.name)" : "剧本已中止，请核查状态")
        }
    }

    func resetBudget() {
        postJSON("/api/budget/reset", body: [:])
        flashToast("护盾计步已归零")
    }

    func triggerUndo() {
        NSSound(named: NSSound.Name("Submarine"))?.play()
        postJSON("/api/timemachine/undo", body: [:]) { [weak self] res in
            let msg = (res?["message"] as? String) ?? "已执行回滚指令"
            self?.flashToast(msg)
        }
    }

    func forgetMemory(_ item: MemoryPreviewItem) {
        postJSON("/api/memory", body: ["action": "forget", "category": item.category, "key": item.key]) { [weak self] _ in
            self?.flashToast("已移除记忆 · \(item.key)")
        }
    }

    func openReplayCenter() {
        NSWorkspace.shared.open(baseURL.appendingPathComponent("/replay"))
    }

    func dismissSuggestion(_ sig: String) {
        self.proactiveSuggestion = nil
        postJSON("/api/memory", body: ["action": "dismiss_habit", "signature": sig])
    }

    func decide(approvalId: String, approve: Bool) {
        postJSON("/api/approvals/\(approvalId)/decide", body: ["approve": approve]) { [weak self] res in
            if let msg = res?["message"] as? String, !msg.isEmpty {
                self?.flashToast(msg)
            }
        }
    }

    func openAccessibilitySettings() {
        postJSON("/api/permissions/open?pane=accessibility", body: [:])
    }

    func shutdownAllAndQuit() {
        let token = readDaemonToken()
        var req = URLRequest(url: baseURL.appendingPathComponent("/api/shutdown"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue(token, forHTTPHeaderField: "X-IHand-Token")
        req.httpBody = Data("{}".utf8)
        session.dataTask(with: req) { _, _, _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { NSApp.terminate(nil) }
        }.resume()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { NSApp.terminate(nil) }
    }

    func nsColorForLight(_ light: String) -> NSColor {
        switch light {
        case "panic": return NSColor(calibratedRed: 0.95, green: 0.27, blue: 0.37, alpha: 1.0)
        case "recording": return NSColor(calibratedRed: 0.95, green: 0.27, blue: 0.37, alpha: 1.0)
        case "waiting_approval": return NSColor(calibratedRed: 0.96, green: 0.66, blue: 0.16, alpha: 1.0)
        case "working": return NSColor(calibratedRed: 0.22, green: 0.78, blue: 0.97, alpha: 1.0)
        case "pinned": return NSColor(calibratedRed: 0.52, green: 0.44, blue: 0.96, alpha: 1.0)
        case "permission_needed": return NSColor(calibratedRed: 0.96, green: 0.66, blue: 0.16, alpha: 1.0)
        case "ready", "completed": return NSColor(calibratedRed: 0.20, green: 0.83, blue: 0.60, alpha: 1.0)
        default: return NSColor.systemGray
        }
    }
}

// MARK: - AppKit Material & Drag Helpers

struct FrostedObsidianMaterial: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .hudWindow
        v.blendingMode = .behindWindow
        v.state = .active
        v.appearance = NSAppearance(named: .vibrantDark)
        return v
    }
    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

final class DraggableAreaNSView: NSView {
    var onClick: (() -> Void)?
    private var startPoint: NSPoint = .zero
    private var didDrag = false

    override func mouseDown(with event: NSEvent) {
        startPoint = event.locationInWindow
        didDrag = false
        if onClick == nil {
            window?.performDrag(with: event)
        }
    }

    override func mouseDragged(with event: NSEvent) {
        let cur = event.locationInWindow
        if hypot(cur.x - startPoint.x, cur.y - startPoint.y) > 3 {
            didDrag = true
            window?.performDrag(with: event)
        }
    }

    override func mouseUp(with event: NSEvent) {
        if !didDrag {
            onClick?()
        }
    }
}

struct WindowDragArea: NSViewRepresentable {
    var onClick: (() -> Void)? = nil
    func makeNSView(context: Context) -> DraggableAreaNSView {
        let v = DraggableAreaNSView()
        v.onClick = onClick
        return v
    }
    func updateNSView(_ nsView: DraggableAreaNSView, context: Context) {
        nsView.onClick = onClick
    }
}

// MARK: - Precision Phantom Dynamic Island & Command Vessel View

struct PhantomConsoleView: View {
    @ObservedObject var vm: ConsoleViewModel
    var onToggleIsland: (Bool) -> Void
    var onLayoutChange: () -> Void
    var onHideBackground: () -> Void

    @Namespace private var segNS
    @State private var pulse = false
    @State private var capsuleHovered = false

    private var signalColor: Color {
        switch vm.stateLight {
        case "panic", "recording": return DS.rose
        case "waiting_approval", "permission_needed": return DS.amber
        case "working": return DS.cyan
        case "pinned": return DS.indigo
        case "ready", "completed": return DS.emerald
        default: return Color.gray
        }
    }

    private var signalSymbol: String {
        switch vm.stateLight {
        case "panic": return "bolt.slash.fill"
        case "recording": return "record.circle.fill"
        case "waiting_approval": return "exclamationmark.shield.fill"
        case "working": return "waveform"
        case "pinned": return "pin.fill"
        case "completed": return "checkmark.circle.fill"
        case "permission_needed": return "key.fill"
        default: return "sparkle"
        }
    }

    private var logoImage: NSImage? {
        if let bundlePath = Bundle.main.path(forResource: "icon-256", ofType: "png"),
           let img = NSImage(contentsOfFile: bundlePath) {
            return img
        }
        return nil
    }

    var body: some View {
        let isIsland = vm.collapsedToIsland && vm.pendingApprovals.isEmpty
        let radius: CGFloat = isIsland ? 19 : DS.outerRadius

        ZStack(alignment: .topTrailing) {
            Group {
                if isIsland {
                    dynamicIslandCapsule
                } else {
                    expandedCommandVessel
                }
            }
            .background(
                ZStack {
                    FrostedObsidianMaterial()
                    DS.canvasL0.opacity(0.925)

                    // Studio overhead ambient sheen (strictly restrained 5–13% opacity)
                    LinearGradient(
                        colors: [
                            signalColor.opacity(vm.stateLight == "working" || !vm.pendingApprovals.isEmpty ? 0.13 : 0.045),
                            Color.clear
                        ],
                        startPoint: .topLeading,
                        endPoint: .center
                    )
                }
            )
            .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
            .overlay(
                // 1pt Moonlight Specular Glass Rim
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .stroke(
                        LinearGradient(
                            colors: [
                                !vm.pendingApprovals.isEmpty ? DS.amber.opacity(0.65) : DS.specularTop,
                                Color.white.opacity(0.068),
                                Color.white.opacity(0.024)
                            ],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        ),
                        lineWidth: 1.0
                    )
            )
            .shadow(color: Color.black.opacity(0.56), radius: isIsland ? 10 : 18, x: 0, y: isIsland ? 4 : 10)
        }
        .padding(10)
        .onAppear {
            withAnimation(.easeInOut(duration: 1.8).repeatForever(autoreverses: true)) {
                pulse = true
            }
        }
    }

    // MARK: - MODE A: Precision Dynamic Island Capsule (246 × 38pt)

    private var dynamicIslandCapsule: some View {
        let stepRatio = min(1.0, Double(vm.budget.steps_used) / Double(max(1, vm.budget.max_steps)))

        return HStack(spacing: 8.5) {
            // Optical Emblem + Living Micro-LED
            ZStack(alignment: .bottomTrailing) {
                if let img = logoImage {
                    Image(nsImage: img)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: 22, height: 22)
                        .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .stroke(Color.white.opacity(0.18), lineWidth: 0.5)
                        )
                }
                Circle()
                    .fill(signalColor)
                    .frame(width: 6.5, height: 6.5)
                    .overlay(Circle().stroke(DS.canvasL0, lineWidth: 1.2))
                    .offset(x: 1.8, y: 1.8)
            }

            Text(vm.capsuleLabel)
                .font(.system(size: 11.5, weight: .medium))
                .tracking(-0.1)
                .foregroundColor(DS.inkPrimary)
                .lineLimit(1)

            Spacer(minLength: 4)

            // Two-Tone Tabular Telemetry Pill
            HStack(spacing: 4) {
                if vm.budget.steps_used == 0 {
                    Image(systemName: "checkmark.shield.fill")
                        .font(.system(size: 9.5, weight: .semibold))
                        .foregroundColor(DS.emerald)
                } else {
                    ZStack {
                        Circle()
                            .stroke(Color.white.opacity(0.12), lineWidth: 1.4)
                            .frame(width: 12, height: 12)
                        Circle()
                            .trim(from: 0, to: max(0.08, stepRatio))
                            .stroke(signalColor, style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
                            .rotationEffect(.degrees(-90))
                            .frame(width: 12, height: 12)
                    }
                }
                HStack(spacing: 0) {
                    Text(String(format: "%02d", vm.budget.steps_used))
                        .foregroundColor(DS.inkPrimary)
                    Text("/\(vm.budget.max_steps)")
                        .foregroundColor(DS.inkTertiary)
                }
                .font(.system(size: 9.5, weight: .semibold, design: .monospaced))
                .monospacedDigit()
            }
            .padding(.horizontal, 6.5)
            .padding(.vertical, 3)
            .background(
                Capsule()
                    .fill(DS.wellL1)
                    .overlay(Capsule().stroke(DS.hairline, lineWidth: 0.5))
            )

            Image(systemName: "chevron.down")
                .font(.system(size: 8.5, weight: .bold))
                .foregroundColor(capsuleHovered ? DS.inkPrimary : DS.inkTertiary)
        }
        .padding(.horizontal, 10)
        .frame(width: 248, height: 38)
        .scaleEffect(capsuleHovered ? 1.012 : 1.0)
        .animation(.easeOut(duration: 0.15), value: capsuleHovered)
        .onHover { h in capsuleHovered = h }
        .overlay(
            WindowDragArea {
                onToggleIsland(false)
            }
        )
        .help("点击展开控制台 · 按住可拖动位置")
    }

    // MARK: - MODE B: Expanded Command Vessel (368pt Concentric Architecture)

    private var expandedCommandVessel: some View {
        VStack(spacing: 8) {
            vesselHeader

            if vm.showSystemDrawer {
                systemActionDrawer
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }

            if !vm.toastBanner.isEmpty {
                toastNotificationBar
                    .transition(.opacity.combined(with: .scale(scale: 0.98)))
            }

            if !vm.pendingApprovals.isEmpty {
                approvalGateDeck
                    .transition(.opacity.combined(with: .move(edge: .top)))
            } else {
                segmentedInstrumentBar

                Group {
                    switch vm.activeTab {
                    case .control:
                        controlDeckContent
                    case .replay:
                        inlineReplayAndTimeMachineContent
                    case .trust:
                        trustAndMemoryContent
                    }
                }
            }
        }
        .padding(DS.outerPadding)
        .frame(width: DS.vesselWidth)
        .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: 1. Vessel Header (Machined Emblem + Unclipped Typography + Grouped Controls)

    private var vesselHeader: some View {
        HStack(spacing: 6) {
            HStack(spacing: 9) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(DS.surfaceL2)
                        .frame(width: 30, height: 30)
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .stroke(
                                    LinearGradient(colors: [Color.white.opacity(0.22), Color.white.opacity(0.04)], startPoint: .top, endPoint: .bottom),
                                    lineWidth: 0.75
                                )
                        )

                    if let img = logoImage {
                        Image(nsImage: img)
                            .resizable()
                            .interpolation(.high)
                            .frame(width: 26, height: 26)
                            .clipShape(RoundedRectangle(cornerRadius: 6.5, style: .continuous))
                    }
                }

                VStack(alignment: .leading, spacing: 1.5) {
                    HStack(spacing: 5) {
                        Text("无形之手")
                            .font(.system(size: 13.5, weight: .semibold))
                            .tracking(-0.2)
                            .foregroundColor(DS.inkPrimary)

                        Text("PRO")
                            .font(.system(size: 8.5, weight: .bold, design: .monospaced))
                            .tracking(0.5)
                            .padding(.horizontal, 4.5)
                            .padding(.vertical, 1)
                            .background(
                                Capsule()
                                    .fill(DS.cyan.opacity(0.14))
                                    .overlay(Capsule().stroke(DS.cyan.opacity(0.38), lineWidth: 0.6))
                            )
                            .foregroundColor(DS.cyan)
                    }

                    Text("PHANTOM OS · v\(vm.versionText)")
                        .font(.system(size: 8.5, weight: .medium, design: .monospaced))
                        .tracking(0.35)
                        .foregroundColor(DS.inkTertiary)
                        .fixedSize(horizontal: true, vertical: false)
                }
                Spacer(minLength: 4)
            }
            .overlay(WindowDragArea())

            // Precision Machined Control Cluster (Zero Emojis)
            HStack(spacing: 4.5) {
                Button(action: { vm.togglePanic() }) {
                    HStack(spacing: 3.5) {
                        Image(systemName: vm.panicLocked ? "play.fill" : "bolt.slash.fill")
                            .font(.system(size: 9, weight: .semibold))
                        Text(vm.panicLocked ? "恢复" : "急停")
                            .font(.system(size: 10.5, weight: .semibold))
                    }
                    .foregroundColor(vm.panicLocked ? DS.emerald : DS.rose)
                    .padding(.horizontal, 8)
                    .frame(height: 24)
                }
                .buttonStyle(TactilePillButtonStyle(active: true, tint: vm.panicLocked ? DS.emerald : DS.rose, activeFillOpacity: 0.11, radius: DS.subRadius))
                .help("冻结或恢复所有智能体动作")

                TactileIconButton(
                    symbol: vm.isRecordingTeach ? "stop.fill" : "record.circle",
                    tint: vm.isRecordingTeach ? DS.rose : DS.inkSecondary,
                    active: vm.isRecordingTeach,
                    helpText: vm.isRecordingTeach ? "停止录制并保存剧本 (已录 \(vm.recordedSteps) 步)" : "示教录制：操作一遍自动生成零 Token 剧本"
                ) {
                    vm.toggleTeachRecorder()
                }

                TactileIconButton(
                    symbol: "chevron.up",
                    tint: DS.inkSecondary,
                    helpText: "收拢为右上角灵动胶囊"
                ) {
                    vm.showSystemDrawer = false
                    onToggleIsland(true)
                }

                TactileIconButton(
                    symbol: "ellipsis",
                    tint: DS.inkSecondary,
                    active: vm.showSystemDrawer,
                    helpText: "隐身、大屏回放台与电源选项"
                ) {
                    withAnimation(DS.microSpring) {
                        vm.showSystemDrawer.toggle()
                    }
                    onLayoutChange()
                }
            }
        }
    }

    // MARK: 1B. System Drawer & Toast Strip

    private var systemActionDrawer: some View {
        VStack(spacing: 5) {
            HStack(spacing: 5) {
                Button(action: {
                    vm.showSystemDrawer = false
                    onHideBackground()
                }) {
                    HStack(spacing: 4) {
                        Image(systemName: "eye.slash")
                            .font(.system(size: 9.5, weight: .medium))
                        Text("后台静默 (⌃⌥⌘H)")
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundColor(DS.inkPrimary)
                    .frame(maxWidth: .infinity)
                    .frame(height: 26)
                }
                .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))

                Button(action: {
                    vm.showSystemDrawer = false
                    vm.openReplayCenter()
                }) {
                    HStack(spacing: 4) {
                        Image(systemName: "arrow.up.right.square")
                            .font(.system(size: 9.5, weight: .medium))
                        Text("大屏回放台")
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundColor(DS.inkSecondary)
                    .padding(.horizontal, 10)
                    .frame(height: 26)
                }
                .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))
            }

            HStack(spacing: 5) {
                Button(action: { NSApp.terminate(nil) }) {
                    Text("仅关闭浮窗")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundColor(DS.inkSecondary)
                        .frame(maxWidth: .infinity)
                        .frame(height: 25)
                }
                .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))

                Button(action: { vm.shutdownAllAndQuit() }) {
                    HStack(spacing: 4) {
                        Image(systemName: "power")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text("停止后台引擎并退出")
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundColor(DS.rose)
                    .frame(maxWidth: .infinity)
                    .frame(height: 25)
                }
                .buttonStyle(TactilePillButtonStyle(active: true, tint: DS.rose, activeFillOpacity: 0.11, radius: DS.subRadius))
            }
        }
        .padding(6)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.wellL1)
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
        )
    }

    private var toastNotificationBar: some View {
        HStack(spacing: 6) {
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundColor(DS.cyan)
            Text(vm.toastBanner)
                .font(.system(size: 10.5, weight: .medium))
                .foregroundColor(DS.inkPrimary)
                .lineLimit(1)
            Spacer()
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.cyan.opacity(0.10))
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.cyan.opacity(0.28), lineWidth: 0.6))
        )
    }

    // MARK: 2. Sliding Segmented Instrument Bar (MatchedGeometry Glass Pill)

    private var segmentedInstrumentBar: some View {
        HStack(spacing: 2) {
            ForEach(DeckTab.allCases, id: \.rawValue) { tab in
                let isSelected = (vm.activeTab == tab)
                Button(action: {
                    withAnimation(DS.tabSpring) {
                        vm.activeTab = tab
                    }
                    if tab == .replay {
                        vm.loadSelectedKeyframeIfNeeded()
                    }
                    onLayoutChange()
                }) {
                    HStack(spacing: 4.5) {
                        Image(systemName: tab.symbol)
                            .font(.system(size: 10, weight: isSelected ? .semibold : .medium))
                        Text(tab.title)
                            .font(.system(size: 11, weight: isSelected ? .semibold : .medium))
                            .tracking(0.1)
                        if tab == .replay, let steps = vm.latestReplay?.steps, !steps.isEmpty {
                            Circle()
                                .fill(isSelected ? DS.cyan : DS.inkTertiary)
                                .frame(width: 4.5, height: 4.5)
                        }
                    }
                    .foregroundColor(isSelected ? DS.inkPrimary : DS.inkTertiary)
                    .frame(maxWidth: .infinity)
                    .frame(height: 24)
                    .background(
                        ZStack {
                            if isSelected {
                                RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous)
                                    .fill(Color.white.opacity(0.088))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous)
                                            .stroke(
                                                LinearGradient(
                                                    colors: [Color.white.opacity(0.18), Color.white.opacity(0.03)],
                                                    startPoint: .top,
                                                    endPoint: .bottom
                                                ),
                                                lineWidth: 0.65
                                            )
                                    )
                                    .matchedGeometryEffect(id: "activeSegPill", in: segNS)
                            }
                        }
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(3)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.wellL1)
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
        )
    }

    // MARK: - TAB 1: Control Deck (Live Telemetry + Laser Rhythm Fader + Playbook Chips)

    private var controlDeckContent: some View {
        VStack(spacing: 8) {
            statusBeaconWell
            machinedRhythmFaderWell
            if !vm.playbooks.isEmpty {
                quickPlaybookStripWell
            }
            if let sug = vm.proactiveSuggestion {
                proactiveHabitStrip(sug)
            }
        }
    }

    private var statusBeaconWell: some View {
        let stepRatio = min(1.0, Double(vm.budget.steps_used) / Double(max(1, vm.budget.max_steps)))

        return HStack(spacing: 10) {
            ZStack {
                Circle()
                    .fill(signalColor.opacity(pulse ? 0.22 : 0.08))
                    .frame(width: 26, height: 26)
                Image(systemName: signalSymbol)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(signalColor)
            }

            VStack(alignment: .leading, spacing: 1.5) {
                Text(stateHeadline)
                    .font(.system(size: 12, weight: .semibold))
                    .tracking(-0.15)
                    .foregroundColor(DS.inkPrimary)
                Text(vm.stateLabel)
                    .font(.system(size: 10.5, weight: .regular))
                    .foregroundColor(DS.inkSecondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 4)

            if vm.stateLight == "permission_needed" {
                Button(action: { vm.openAccessibilitySettings() }) {
                    Text("前往授权")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundColor(DS.amber)
                        .padding(.horizontal, 9)
                        .frame(height: 24)
                }
                .buttonStyle(TactilePillButtonStyle(active: true, tint: DS.amber, radius: DS.subRadius))
            } else {
                Button(action: { vm.resetBudget() }) {
                    HStack(spacing: 5.5) {
                        if vm.budget.steps_used == 0 {
                            Image(systemName: "checkmark.shield.fill")
                                .font(.system(size: 11.5, weight: .semibold))
                                .foregroundColor(DS.emerald)
                        } else {
                            ZStack {
                                Circle()
                                    .stroke(Color.white.opacity(0.11), lineWidth: 1.7)
                                    .frame(width: 15, height: 15)
                                Circle()
                                    .trim(from: 0, to: max(0.08, stepRatio))
                                    .stroke(
                                        LinearGradient(colors: [DS.cyan, DS.indigo], startPoint: .topLeading, endPoint: .bottomTrailing),
                                        style: StrokeStyle(lineWidth: 1.7, lineCap: .round)
                                    )
                                    .rotationEffect(.degrees(-90))
                                    .frame(width: 15, height: 15)
                            }
                        }
                        HStack(spacing: 0) {
                            Text(String(format: "%02d", vm.budget.steps_used))
                                .foregroundColor(DS.inkPrimary)
                            Text(String(format: "/%02d", vm.budget.max_steps))
                                .foregroundColor(DS.inkTertiary)
                        }
                        .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                        .monospacedDigit()
                    }
                    .padding(.horizontal, 8.5)
                    .frame(height: 26)
                }
                .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))
                .help("动作预算护盾 · 点击归零计步")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8.5)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.wellL1)
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
        )
    }

    private var stateHeadline: String {
        switch vm.stateLight {
        case "panic": return "急停保护中"
        case "recording": return "正在录制人类示教"
        case "waiting_approval": return "安全护盾拦截待批"
        case "working": return "数字分身执行中"
        case "pinned": return "后台透视锁窗巡航"
        case "completed": return "任务执行完毕"
        case "permission_needed": return "等待辅助功能授权"
        case "ready": return "系统总线就绪"
        default: return "离线等待连接"
        }
    }

    private var machinedRhythmFaderWell: some View {
        let gear = vm.rhythmGearMeta

        return VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text("执行节奏")
                    .font(.system(size: 11, weight: .medium))
                    .tracking(0.2)
                    .foregroundColor(DS.inkSecondary)
                Spacer()
                HStack(spacing: 4.5) {
                    Image(systemName: gear.symbol)
                        .font(.system(size: 9.5, weight: .semibold))
                        .foregroundColor(DS.cyan)
                    Text(gear.title)
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundColor(DS.inkPrimary)
                    Text(String(format: "%.1fs", vm.estimatedSeconds))
                        .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                        .monospacedDigit()
                        .foregroundColor(DS.cyan)
                }
            }

            GeometryReader { geo in
                let width = max(1, geo.size.width)
                let thumbX = CGFloat(vm.rhythmProgress) * width

                ZStack(alignment: .leading) {
                    // Recessed 4pt Precision Groove
                    Capsule()
                        .fill(Color.black.opacity(0.55))
                        .frame(height: 4)
                        .overlay(Capsule().stroke(Color.white.opacity(0.08), lineWidth: 0.5))

                    // Machined Calibration Hairlines
                    ForEach([0.0, 0.28, 0.65, 1.0], id: \.self) { tick in
                        Rectangle()
                            .fill(Color.white.opacity(0.20))
                            .frame(width: 1, height: 6)
                            .offset(x: CGFloat(tick) * (width - 1))
                    }

                    // Active Laser Filament
                    Capsule()
                        .fill(LinearGradient(colors: [DS.cyan, DS.indigo], startPoint: .leading, endPoint: .trailing))
                        .frame(width: max(7, thumbX), height: 4)

                    // Anodized Glass Thumb
                    Circle()
                        .fill(DS.inkPrimary)
                        .frame(width: 13, height: 13)
                        .overlay(Circle().stroke(DS.cyan.opacity(0.82), lineWidth: 1.5))
                        .shadow(color: Color.black.opacity(0.55), radius: 3, x: 0, y: 1)
                        .scaleEffect(vm.isDraggingSlider ? 1.16 : 1.0)
                        .animation(DS.microSpring, value: vm.isDraggingSlider)
                        .offset(x: min(max(0, thumbX - 6.5), width - 13))
                }
                .frame(height: 18)
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { value in
                            vm.isDraggingSlider = true
                            vm.updateRhythmFromSlider(Double(value.location.x / width), commitNow: false)
                        }
                        .onEnded { value in
                            vm.updateRhythmFromSlider(Double(value.location.x / width), commitNow: true)
                            vm.isDraggingSlider = false
                        }
                )
            }
            .frame(height: 18)

            HStack {
                Text("0.0s 极速")
                Spacer()
                Text("敏捷")
                Spacer()
                Text("谨慎")
                Spacer()
                Text("3.0s 慢放")
            }
            .font(.system(size: 9, weight: .medium, design: .monospaced))
            .tracking(0.2)
            .foregroundColor(DS.inkTertiary)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8.5)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.wellL1)
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
        )
    }

    private var quickPlaybookStripWell: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("零推理快捷剧本")
                    .font(.system(size: 10.5, weight: .medium))
                    .tracking(0.2)
                    .foregroundColor(DS.inkSecondary)
                Spacer()
                HStack(spacing: 0) {
                    Text("\(vm.playbooks.count)")
                        .foregroundColor(DS.inkSecondary)
                    Text(" 项就绪")
                        .foregroundColor(DS.inkTertiary)
                }
                .font(.system(size: 9.5, weight: .medium, design: .monospaced))
                .monospacedDigit()
            }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 5) {
                    ForEach(vm.playbooks) { pb in
                        Button(action: { vm.runPlaybookQuick(pb) }) {
                            HStack(spacing: 4.5) {
                                Image(systemName: pb.has_vars ? "curlybraces" : "play.fill")
                                    .font(.system(size: 8.5, weight: .semibold))
                                    .foregroundColor(pb.has_vars ? DS.indigo : DS.cyan)
                                Text(pb.name)
                                    .font(.system(size: 10.5, weight: .medium))
                                    .foregroundColor(DS.inkPrimary)
                                    .lineLimit(1)
                                Text("\(pb.step_count)步")
                                    .font(.system(size: 9, weight: .regular, design: .monospaced))
                                    .monospacedDigit()
                                    .foregroundColor(DS.inkTertiary)
                            }
                            .padding(.horizontal, 8.5)
                            .frame(height: 24)
                        }
                        .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))
                        .help(pb.description?.isEmpty == false ? pb.description! : pb.name)
                    }
                }
                .padding(.trailing, 8)
            }
            .mask(
                HStack(spacing: 0) {
                    Color.black
                    LinearGradient(colors: [.black, .clear], startPoint: .leading, endPoint: .trailing)
                        .frame(width: vm.playbooks.count > 2 ? 18 : 0)
                }
            )
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.wellL1)
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
        )
    }

    private func proactiveHabitStrip(_ sug: ProactiveSuggestionModel) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "wand.and.stars")
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundColor(DS.cyan)
            Text(sug.prompt)
                .font(.system(size: 10.5, weight: .regular))
                .foregroundColor(DS.inkPrimary)
                .lineLimit(2)
            Spacer(minLength: 2)
            Button(action: {
                vm.dismissSuggestion(sug.signature)
                onLayoutChange()
            }) {
                Image(systemName: "xmark")
                    .font(.system(size: 8.5, weight: .bold))
                    .foregroundColor(DS.inkTertiary)
                    .frame(width: 18, height: 18)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7.5)
        .background(
            RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                .fill(DS.indigo.opacity(0.09))
                .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.indigo.opacity(0.28), lineWidth: 0.6))
        )
    }

    // MARK: - TAB 2: Native Inline Keyframe Replay & TimeMachine (Zero Browser Needed)

    private var inlineReplayAndTimeMachineContent: some View {
        VStack(spacing: 8) {
            if let rep = vm.latestReplay, !rep.steps.isEmpty {
                let idx = min(max(0, vm.selectedStepIndex), rep.steps.count - 1)
                let curStep = rep.steps[idx]

                VStack(spacing: 7) {
                    // Header Metadata
                    HStack {
                        HStack(spacing: 5) {
                            Circle()
                                .fill(curStep.ok ? DS.emerald : DS.amber)
                                .frame(width: 5.5, height: 5.5)
                            Text(rep.primary_app)
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(DS.inkPrimary)
                        }
                        Text("· \(rep.started_at)")
                            .font(.system(size: 9.5, weight: .regular, design: .monospaced))
                            .foregroundColor(DS.inkTertiary)
                        Spacer()
                        HStack(spacing: 0) {
                            Text(String(format: "%02d", idx + 1))
                                .foregroundColor(DS.cyan)
                            Text(String(format: " / %02d", rep.steps.count))
                                .foregroundColor(DS.inkTertiary)
                        }
                        .font(.system(size: 10, weight: .semibold, design: .monospaced))
                        .monospacedDigit()
                    }

                    // 16:10 Precision Optical Viewport
                    ZStack(alignment: .bottomLeading) {
                        RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous)
                            .fill(Color(red: 0.018, green: 0.022, blue: 0.032))

                        if let nsImg = vm.currentFrameImage {
                            Image(nsImage: nsImg)
                                .resizable()
                                .interpolation(.high)
                                .aspectRatio(contentMode: .fit)
                                .frame(maxWidth: .infinity, maxHeight: 136)
                        } else {
                            // Machined Telemetry Blueprint for Zero-Pixel Semantic Actions
                            ZStack {
                                VStack(spacing: 22) {
                                    ForEach(0..<4, id: \.self) { _ in
                                        Rectangle()
                                            .fill(Color.white.opacity(0.03))
                                            .frame(height: 0.5)
                                    }
                                }
                                VStack(spacing: 6) {
                                    HStack(spacing: 4.5) {
                                        Image(systemName: "waveform.path.ecg")
                                            .font(.system(size: 11, weight: .semibold))
                                            .foregroundColor(DS.cyan)
                                        Text("AX DIRECT · 零像素后台直驱")
                                            .font(.system(size: 9.5, weight: .semibold, design: .monospaced))
                                            .tracking(0.4)
                                            .foregroundColor(DS.cyan)
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3.5)
                                    .background(
                                        Capsule()
                                            .fill(DS.cyan.opacity(0.11))
                                            .overlay(Capsule().stroke(DS.cyan.opacity(0.28), lineWidth: 0.5))
                                    )

                                    Text("无需唤醒窗口重绘 · 光标零位移完成指令")
                                        .font(.system(size: 9.5, weight: .regular))
                                        .foregroundColor(DS.inkTertiary)
                                }
                                .offset(y: -12)
                            }
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                        }

                        // Soft Feathered Translucent Scrim Caption
                        VStack(alignment: .leading, spacing: 1.5) {
                            Text(curStep.action)
                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                .foregroundColor(DS.inkPrimary)
                                .lineLimit(1)
                            if let diff = curStep.ui_diff, !diff.isEmpty {
                                Text(diff)
                                    .font(.system(size: 9.5, weight: .regular))
                                    .foregroundColor(DS.emerald)
                                    .lineLimit(1)
                            }
                        }
                        .padding(.horizontal, 8.5)
                        .padding(.top, 10)
                        .padding(.bottom, 6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(
                            LinearGradient(
                                colors: [Color.clear, Color.black.opacity(0.80), Color.black.opacity(0.92)],
                                startPoint: .top,
                                endPoint: .bottom
                            )
                        )
                    }
                    .frame(height: 136)
                    .clipShape(RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.6))

                    // Precision Step Scrubber Bar
                    HStack(spacing: 6) {
                        TactileIconButton(symbol: "chevron.left", helpText: "上一步") {
                            vm.selectReplayStep(idx - 1)
                        }

                        GeometryReader { geo in
                            let w = max(1, geo.size.width)
                            let count = max(1, rep.steps.count)
                            let ratio = count > 1 ? CGFloat(idx) / CGFloat(count - 1) : 1.0

                            ZStack(alignment: .leading) {
                                Capsule()
                                    .fill(Color.white.opacity(0.08))
                                    .frame(height: 3)

                                Capsule()
                                    .fill(LinearGradient(colors: [DS.cyan, DS.indigo], startPoint: .leading, endPoint: .trailing))
                                    .frame(width: max(6, ratio * w), height: 3)

                                Circle()
                                    .fill(DS.inkPrimary)
                                    .frame(width: 11, height: 11)
                                    .overlay(Circle().stroke(DS.cyan, lineWidth: 1.4))
                                    .shadow(color: Color.black.opacity(0.45), radius: 2, x: 0, y: 1)
                                    .offset(x: min(max(0, ratio * w - 5.5), w - 11))
                            }
                            .frame(height: 24)
                            .contentShape(Rectangle())
                            .gesture(
                                DragGesture(minimumDistance: 0)
                                    .onChanged { val in
                                        let r = max(0, min(1, val.location.x / w))
                                        let targetIdx = Int(round(r * CGFloat(count - 1)))
                                        if targetIdx != vm.selectedStepIndex {
                                            vm.selectReplayStep(targetIdx)
                                        }
                                    }
                            )
                        }
                        .frame(height: 24)

                        TactileIconButton(symbol: "chevron.right", helpText: "下一步") {
                            vm.selectReplayStep(idx + 1)
                        }
                    }
                }
                .padding(9)
                .background(
                    RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                        .fill(DS.wellL1)
                        .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
                )
            } else {
                VStack(spacing: 5) {
                    Image(systemName: "film.stack")
                        .font(.system(size: 16, weight: .light))
                        .foregroundColor(DS.inkTertiary)
                    Text("尚无回放帧 · 智能体执行动作时自动静默录制")
                        .font(.system(size: 10.5, weight: .regular))
                        .foregroundColor(DS.inkTertiary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
                .background(
                    RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                        .fill(DS.wellL1)
                        .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
                )
            }

            // TimeMachine One-Click Rollback Button
            Button(action: { vm.triggerUndo() }) {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.uturn.backward")
                        .font(.system(size: 10, weight: .semibold))
                    Text(vm.undoAvailable ? "时光机一键回滚最近修改 (APFS / 原值恢复)" : "当前无待回滚修改检查点")
                        .font(.system(size: 10.5, weight: .medium))
                }
                .foregroundColor(vm.undoAvailable ? DS.amber : DS.inkTertiary)
                .frame(maxWidth: .infinity)
                .frame(height: 28)
            }
            .buttonStyle(TactilePillButtonStyle(active: vm.undoAvailable, tint: DS.amber, activeFillOpacity: 0.11, radius: DS.innerRadius))
            .disabled(!vm.undoAvailable)
        }
    }

    // MARK: - TAB 3: Crystal-Box Trust, Immunity & Personal Memory

    private var trustAndMemoryContent: some View {
        let apps = vm.trustSummary.apps_touched
        let mems = vm.trustSummary.memories

        return VStack(spacing: 8) {
            // Symmetric 2-Cell Telemetry Matrix
            HStack(spacing: 6) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 4) {
                        Image(systemName: "lock.shield")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(DS.emerald)
                        Text("本地离线处理")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundColor(DS.inkSecondary)
                    }
                    Text("接触 \(apps.count) 款应用")
                        .font(.system(size: 11.5, weight: .semibold))
                        .monospacedDigit()
                        .foregroundColor(DS.inkPrimary)
                    Text(apps.isEmpty ? "今日暂无读取记录" : apps.prefix(3).joined(separator: " · "))
                        .font(.system(size: 9.5, weight: .regular))
                        .foregroundColor(DS.inkTertiary)
                        .lineLimit(1)
                }
                .padding(8.5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                        .fill(DS.wellL1)
                        .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
                )

                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 4) {
                        Image(systemName: "waveform.badge.magnifyingglass")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(DS.cyan)
                        Text("注入与泄密护盾")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundColor(DS.inkSecondary)
                    }
                    Text("实时免疫在线")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundColor(DS.inkPrimary)
                    Text("污点追踪 \(vm.trustSummary.active_taints) 项活跃")
                        .font(.system(size: 9.5, weight: .regular, design: .monospaced))
                        .monospacedDigit()
                        .foregroundColor(DS.inkTertiary)
                        .lineLimit(1)
                }
                .padding(8.5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                        .fill(DS.wellL1)
                        .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
                )
            }

            // Personal Memory Vault
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("已沉淀个人偏好与路径")
                        .font(.system(size: 10.5, weight: .medium))
                        .tracking(0.2)
                        .foregroundColor(DS.inkSecondary)
                    Spacer()
                    Text("SQLite · 0600")
                        .font(.system(size: 9, weight: .medium, design: .monospaced))
                        .foregroundColor(DS.inkTertiary)
                }

                if mems.isEmpty {
                    Text("尚未写入偏好 · 在对话中告知常用目录或文风即自动记住")
                        .font(.system(size: 10, weight: .regular))
                        .foregroundColor(DS.inkTertiary)
                        .padding(.vertical, 6)
                } else {
                    ForEach(mems) { m in
                        HStack(spacing: 6) {
                            Text(categoryBadgeLabel(m.category))
                                .font(.system(size: 8.5, weight: .semibold, design: .monospaced))
                                .foregroundColor(DS.cyan)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1.5)
                                .background(
                                    RoundedRectangle(cornerRadius: 4, style: .continuous)
                                        .fill(DS.cyan.opacity(0.12))
                                        .overlay(RoundedRectangle(cornerRadius: 4, style: .continuous).stroke(DS.cyan.opacity(0.25), lineWidth: 0.5))
                                )

                            Text(m.key)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundColor(DS.inkPrimary)
                                .lineLimit(1)

                            Text(m.value)
                                .font(.system(size: 10, weight: .regular, design: .monospaced))
                                .foregroundColor(DS.inkTertiary)
                                .lineLimit(1)

                            Spacer(minLength: 2)

                            Button(action: { vm.forgetMemory(m) }) {
                                Image(systemName: "xmark")
                                    .font(.system(size: 8, weight: .bold))
                                    .foregroundColor(DS.inkTertiary)
                                    .frame(width: 16, height: 16)
                            }
                            .buttonStyle(.plain)
                            .help("移除此条记忆")
                        }
                        .padding(.vertical, 2)
                    }
                }
            }
            .padding(9)
            .background(
                RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                    .fill(DS.wellL1)
                    .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
            )
        }
    }

    private func categoryBadgeLabel(_ cat: String) -> String {
        switch cat {
        case "asset_path": return "路径"
        case "system_entry": return "入口"
        case "taste_style": return "品味"
        case "app_lesson": return "经验"
        default: return "偏好"
        }
    }

    // MARK: - Auto-Popping High-Precision Approval Gate Deck

    private var approvalGateDeck: some View {
        VStack(spacing: 8) {
            ForEach(vm.pendingApprovals.prefix(2)) { item in
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        HStack(spacing: 4.5) {
                            Image(systemName: "exclamationmark.shield.fill")
                                .font(.system(size: 10.5, weight: .semibold))
                            Text("\(item.level) 关键动作待确认")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .foregroundColor(DS.amber)

                        Spacer()

                        Text(formatCountdown(item.remaining_seconds))
                            .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            .monospacedDigit()
                            .foregroundColor(DS.inkSecondary)
                    }

                    VStack(alignment: .leading, spacing: 4.5) {
                        HStack {
                            Text("请求方 · \(item.agent_id)")
                            Spacer()
                            Text("目标 · \(item.app_name)")
                        }
                        .font(.system(size: 10, weight: .regular))
                        .foregroundColor(DS.inkTertiary)

                        Text(item.action_summary)
                            .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                            .foregroundColor(DS.inkPrimary)
                            .padding(7.5)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(
                                RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous)
                                    .fill(Color.black.opacity(0.45))
                                    .overlay(RoundedRectangle(cornerRadius: DS.subRadius, style: .continuous).stroke(DS.hairline, lineWidth: 0.5))
                            )

                        Text(item.reason)
                            .font(.system(size: 10, weight: .regular))
                            .foregroundColor(DS.amber.opacity(0.92))
                    }

                    HStack(spacing: 6) {
                        Button(action: { vm.decide(approvalId: item.approval_id, approve: false) }) {
                            Text("拒绝拦截")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundColor(DS.inkPrimary)
                                .frame(maxWidth: .infinity)
                                .frame(height: 28)
                        }
                        .buttonStyle(TactilePillButtonStyle(radius: DS.subRadius))

                        Button(action: { vm.decide(approvalId: item.approval_id, approve: true) }) {
                            HStack(spacing: 4) {
                                Image(systemName: "checkmark")
                                    .font(.system(size: 10, weight: .bold))
                                Text("批准并立即执行")
                                    .font(.system(size: 11, weight: .semibold))
                            }
                            .foregroundColor(DS.emerald)
                            .frame(maxWidth: .infinity)
                            .frame(height: 28)
                        }
                        .buttonStyle(TactilePillButtonStyle(active: true, tint: DS.emerald, activeFillOpacity: 0.14, radius: DS.subRadius))
                    }
                }
                .padding(10)
                .background(
                    RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous)
                        .fill(DS.amber.opacity(0.06))
                        .overlay(RoundedRectangle(cornerRadius: DS.innerRadius, style: .continuous).stroke(DS.amber.opacity(0.32), lineWidth: 0.8))
                )
            }
        }
    }

    private func formatCountdown(_ secs: Int) -> String {
        String(format: "%02d:%02d", secs / 60, secs % 60)
    }
}

// MARK: - AppKit Floating Window & Top-Right Anchored Spring Morph Coordinator

final class PhantomFloatingWindow: NSWindow {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var window: PhantomFloatingWindow!
    private let vm = ConsoleViewModel()
    private var hasPositionedOnce = false
    private var hotKeyRef: EventHotKeyRef?
    private var autoReturnToBackground = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        setupFloatingWindow()
        setupStatusItem()
        registerGlobalHotKey()
        registerIPCControlObserver()

        vm.onApprovalArrived = { [weak self] in
            guard let self = self else { return }
            if !self.window.isVisible {
                self.autoReturnToBackground = true
            }
            self.setIslandCollapsed(false)
            self.scheduleCanvasSync()
            self.window.orderFrontRegardless()
        }
        vm.onAllApprovalsCleared = { [weak self] in
            guard let self = self else { return }
            self.scheduleCanvasSync()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.16) {
                if self.autoReturnToBackground && self.vm.pendingApprovals.isEmpty {
                    self.autoReturnToBackground = false
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) {
                        if self.vm.pendingApprovals.isEmpty {
                            self.window.orderOut(nil)
                        }
                    }
                }
            }
        }
        vm.onGeometryInvalidated = { [weak self] in
            self?.scheduleCanvasSync()
        }
        vm.onStateColorChanged = { [weak self] color in
            self?.updateStatusBarDot(color: color)
        }

        showWindowAtTopRight(forceReanchor: true)
        scheduleCanvasSync()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        autoReturnToBackground = false
        setIslandCollapsed(false)
        scheduleCanvasSync()
        window.orderFrontRegardless()
        return true
    }

    private func registerIPCControlObserver() {
        DistributedNotificationCenter.default().addObserver(
            forName: NSNotification.Name("com.hucheche.ihand.hud.mode"),
            object: nil,
            queue: .main
        ) { [weak self] note in
            guard let self = self, let mode = note.object as? String else { return }
            self.window.orderFrontRegardless()
            switch mode {
            case "island":
                self.setIslandCollapsed(true)
            case "control":
                self.vm.activeTab = .control
                self.setIslandCollapsed(false)
                self.scheduleCanvasSync()
            case "replay":
                self.vm.activeTab = .replay
                self.vm.loadSelectedKeyframeIfNeeded()
                self.setIslandCollapsed(false)
                self.scheduleCanvasSync()
            case "trust":
                self.vm.activeTab = .trust
                self.setIslandCollapsed(false)
                self.scheduleCanvasSync()
            case "reanchor":
                self.showWindowAtTopRight(forceReanchor: true)
                self.scheduleCanvasSync()
            default:
                break
            }
        }
    }

    private func scheduleCanvasSync() {
        for delay in [0.02, 0.14, 0.34] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                guard let self = self else { return }
                self.syncWindowCanvasSize(animated: false)
            }
        }
    }

    private func setIslandCollapsed(_ collapse: Bool) {
        if !collapse {
            // Pre-expand transparent window canvas keeping top-right anchor fixed BEFORE SwiftUI spring runs -> zero clipping!
            let cur = window.frame
            let preloadW: CGFloat = DS.vesselWidth + 24
            let preloadH: CGFloat = max(cur.height, 480)
            window.setFrame(
                NSRect(x: cur.maxX - preloadW, y: cur.maxY - preloadH, width: preloadW, height: preloadH),
                display: false,
                animate: false
            )
            withAnimation(DS.morphSpring) {
                vm.collapsedToIsland = false
            }
            scheduleCanvasSync()
        } else {
            withAnimation(DS.morphSpring) {
                vm.collapsedToIsland = true
            }
            // Trim invisible canvas AFTER spring contraction completes so desktop underneath stays 100% clickable!
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
                self?.syncWindowCanvasSize(animated: false)
            }
        }
    }

    private func registerGlobalHotKey() {
        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let selfPtr = UnsafeMutableRawPointer(Unmanaged.passUnretained(self).toOpaque())
        InstallEventHandler(
            GetApplicationEventTarget(),
            { _, _, userData -> OSStatus in
                guard let userData = userData else { return noErr }
                let delegate = Unmanaged<AppDelegate>.fromOpaque(userData).takeUnretainedValue()
                DispatchQueue.main.async { delegate.toggleBackgroundVisibility() }
                return noErr
            },
            1,
            &eventType,
            selfPtr,
            nil
        )
        let hotKeyID = EventHotKeyID(signature: OSType(0x4948_4E44), id: 1)
        let modifiers = UInt32(cmdKey | optionKey | controlKey)
        RegisterEventHotKey(4, modifiers, hotKeyID, GetApplicationEventTarget(), 0, &hotKeyRef)
    }

    func toggleBackgroundVisibility() {
        if window.isVisible {
            window.orderOut(nil)
        } else {
            autoReturnToBackground = false
            setIslandCollapsed(false)
            window.orderFrontRegardless()
        }
    }

    private func setupFloatingWindow() {
        let contentView = PhantomConsoleView(
            vm: vm,
            onToggleIsland: { [weak self] collapse in
                self?.setIslandCollapsed(collapse)
            },
            onLayoutChange: { [weak self] in
                self?.scheduleCanvasSync()
            },
            onHideBackground: { [weak self] in
                self?.autoReturnToBackground = false
                self?.window.orderOut(nil)
            }
        )
        let hosting = NSHostingView(rootView: contentView)
        if #available(macOS 13.0, *) {
            hosting.sizingOptions = [.intrinsicContentSize]
        }
        let fit = hosting.fittingSize
        let w = max(268, fit.width)
        let h = max(58, fit.height)
        hosting.frame = NSRect(x: 0, y: 0, width: w, height: h)

        window = PhantomFloatingWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false // Optical squircle shadow rendered directly inside SwiftUI!
        window.level = .statusBar
        window.canHide = false
        window.hidesOnDeactivate = false
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        window.isMovableByWindowBackground = false
        window.contentView = hosting
    }

    private func syncWindowCanvasSize(animated: Bool) {
        guard let hosting = window?.contentView else { return }
        hosting.invalidateIntrinsicContentSize()
        hosting.layoutSubtreeIfNeeded()
        let fit = hosting.fittingSize
        let newW = max(268, ceil(fit.width))
        let newH = max(58, ceil(fit.height))
        let cur = window.frame
        if abs(cur.height - newH) > 0.5 || abs(cur.width - newW) > 0.5 {
            let nextFrame = NSRect(x: cur.maxX - newW, y: cur.maxY - newH, width: newW, height: newH)
            window.setFrame(nextFrame, display: true, animate: animated)
        }
    }

    private func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            btn.target = self
            btn.action = #selector(toggleWindow)
            updateStatusBarDot(color: NSColor(calibratedRed: 0.20, green: 0.83, blue: 0.60, alpha: 1.0))
        }
    }

    private func updateStatusBarDot(color: NSColor) {
        guard let btn = statusItem?.button else { return }
        let size = NSSize(width: 26, height: 18)
        let canvas = NSImage(size: size)
        canvas.lockFocus()

        if let sym = NSImage(systemSymbolName: "hand.raised.fingers.spread.fill", accessibilityDescription: "无形之手") {
            let cfg = NSImage.SymbolConfiguration(pointSize: 12.5, weight: .medium)
            let configured = sym.withSymbolConfiguration(cfg) ?? sym
            NSColor.white.set()
            configured.draw(in: NSRect(x: 1, y: 1.5, width: 15, height: 15))
        }

        color.setFill()
        NSBezierPath(ovalIn: NSRect(x: 18, y: 5.5, width: 6, height: 6)).fill()

        canvas.unlockFocus()
        canvas.isTemplate = false
        btn.image = canvas
        btn.toolTip = "无形之手 Pro · 点击切换灵动胶囊与控制台"
    }

    @objc private func toggleWindow() {
        if !window.isVisible {
            window.orderFrontRegardless()
            setIslandCollapsed(false)
        } else {
            setIslandCollapsed(!vm.collapsedToIsland)
        }
    }

    private func showWindowAtTopRight(forceReanchor: Bool = false) {
        if (!hasPositionedOnce || forceReanchor), let screen = NSScreen.main {
            syncWindowCanvasSize(animated: false)
            let vis = screen.visibleFrame
            let x = vis.maxX - window.frame.width - 14
            let y = vis.maxY - window.frame.height - 8
            window.setFrameOrigin(NSPoint(x: x, y: y))
            hasPositionedOnce = true
        }
        window.orderFrontRegardless()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
