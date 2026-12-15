import AppKit
import Foundation
import SwiftUI

final class InstallerModel: ObservableObject {
    @Published var statusText: String = "一键部署守护引擎、黑曜石灵动浮窗与全智能体 MCP 总线"
    @Published var progress: Double = 0.0
    @Published var installing: Bool = false
    @Published var finished: Bool = false
    @Published var hasError: Bool = false
    @Published var logOutput: String = ""

    func runInstall() {
        guard !installing else { return }
        installing = true
        hasError = false
        progress = 0.16
        statusText = "正在释放无形之手 Pro v5.4 核心引擎载荷..."

        DispatchQueue.global(qos: .userInitiated).async {
            let fm = FileManager.default
            let appSupport = (NSHomeDirectory() as NSString).appendingPathComponent("Library/Application Support/InvisibleHandPro")
            guard let bundledPayload = Bundle.main.resourcePath.map({ ($0 as NSString).appendingPathComponent("payload") }),
                  fm.fileExists(atPath: bundledPayload) else {
                DispatchQueue.main.async {
                    self.installing = false
                    self.hasError = true
                    self.statusText = "安装包缺少内置 payload 资源"
                }
                return
            }

            try? fm.createDirectory(atPath: (appSupport as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
            if fm.fileExists(atPath: appSupport) {
                try? fm.removeItem(atPath: appSupport)
            }
            do {
                try fm.copyItem(atPath: bundledPayload, toPath: appSupport)
            } catch {
                DispatchQueue.main.async {
                    self.installing = false
                    self.hasError = true
                    self.statusText = "复制文件出错：\(error.localizedDescription)"
                }
                return
            }

            DispatchQueue.main.async {
                self.progress = 0.52
                self.statusText = "正在编译本机守护进程、灵动浮窗并注册智能体 MCP..."
            }

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/bin/bash")
            proc.arguments = ["\(appSupport)/install.sh"]
            proc.currentDirectoryURL = URL(fileURLWithPath: appSupport)
            let pipe = Pipe()
            proc.standardOutput = pipe
            proc.standardError = pipe

            do {
                try proc.run()
                proc.waitUntilExit()
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                let out = String(data: data, encoding: .utf8) ?? ""
                DispatchQueue.main.async {
                    self.logOutput = out
                    self.installing = false
                    if proc.terminationStatus == 0 {
                        self.progress = 1.0
                        self.finished = true
                        self.statusText = "部署完成 · 灵动浮窗已启动，首次请勾选辅助功能授权"
                        NSSound(named: NSSound.Name("Glass"))?.play()
                    } else {
                        self.hasError = true
                        self.statusText = "安装脚本返回码 \(proc.terminationStatus)，请查看下方终端日志"
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self.installing = false
                    self.hasError = true
                    self.statusText = "执行安装脚本异常：\(error.localizedDescription)"
                }
            }
        }
    }

    func openAccessibilityPane() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }
}

struct InstallerView: View {
    @StateObject private var model = InstallerModel()

    private let canvasL0 = Color(red: 0.031, green: 0.035, blue: 0.047)
    private let wellL1 = Color.white.opacity(0.036)
    private let surfaceL2 = Color.white.opacity(0.065)
    private let inkPrimary = Color(red: 0.969, green: 0.973, blue: 0.980)
    private let inkSecondary = Color.white.opacity(0.64)
    private let inkTertiary = Color.white.opacity(0.38)
    private let cyan = Color(red: 0.22, green: 0.78, blue: 0.97)
    private let emerald = Color(red: 0.20, green: 0.83, blue: 0.60)
    private let rose = Color(red: 0.95, green: 0.27, blue: 0.37)

    private var logoImage: NSImage? {
        if let p = Bundle.main.path(forResource: "icon-256", ofType: "png") {
            return NSImage(contentsOfFile: p)
        }
        return nil
    }

    var body: some View {
        ZStack {
            canvasL0.ignoresSafeArea()

            VStack(spacing: 16) {
                HStack(spacing: 14) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 15, style: .continuous)
                            .fill(surfaceL2)
                            .frame(width: 60, height: 60)
                            .overlay(
                                RoundedRectangle(cornerRadius: 15, style: .continuous)
                                    .stroke(
                                        LinearGradient(colors: [Color.white.opacity(0.22), Color.white.opacity(0.04)], startPoint: .top, endPoint: .bottom),
                                        lineWidth: 0.85
                                    )
                            )
                        if let img = logoImage {
                            Image(nsImage: img)
                                .resizable()
                                .interpolation(.high)
                                .frame(width: 52, height: 52)
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            Text("无形之手")
                                .font(.system(size: 19, weight: .semibold))
                                .tracking(-0.3)
                                .foregroundColor(inkPrimary)
                            Text("PRO · v5.4")
                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(
                                    Capsule()
                                        .fill(cyan.opacity(0.14))
                                        .overlay(Capsule().stroke(cyan.opacity(0.38), lineWidth: 0.6))
                                )
                                .foregroundColor(cyan)
                        }
                        Text("零光标后台分身引擎 · 自动挂载 Claude Code / Antigravity / Codex")
                            .font(.system(size: 11.5))
                            .foregroundColor(inkSecondary)
                    }
                    Spacer()
                }

                VStack(alignment: .leading, spacing: 9) {
                    HStack(spacing: 6) {
                        Image(systemName: model.hasError ? "exclamationmark.triangle.fill" : (model.finished ? "checkmark.circle.fill" : "bolt.horizontal.circle"))
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundColor(model.hasError ? rose : (model.finished ? emerald : cyan))
                        Text(model.statusText)
                            .font(.system(size: 12, weight: .medium))
                            .foregroundColor(inkPrimary)
                            .lineLimit(1)
                    }

                    GeometryReader { geo in
                        ZStack(alignment: .leading) {
                            Capsule()
                                .fill(Color.black.opacity(0.55))
                                .frame(height: 5)
                                .overlay(Capsule().stroke(Color.white.opacity(0.08), lineWidth: 0.5))
                            Capsule()
                                .fill(model.finished ? emerald : cyan)
                                .frame(width: max(6, CGFloat(model.progress) * geo.size.width), height: 5)
                                .animation(.easeOut(duration: 0.25), value: model.progress)
                        }
                    }
                    .frame(height: 5)
                }
                .padding(14)
                .frame(maxWidth: .infinity)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(wellL1)
                        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Color.white.opacity(0.08), lineWidth: 0.6))
                )

                if !model.logOutput.isEmpty {
                    ScrollView {
                        Text(model.logOutput)
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(inkSecondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(height: 86)
                    .padding(10)
                    .background(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(Color.black.opacity(0.48))
                            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Color.white.opacity(0.07), lineWidth: 0.5))
                    )
                }

                HStack(spacing: 10) {
                    if model.finished {
                        Button(action: { model.openAccessibilityPane() }) {
                            HStack(spacing: 6) {
                                Image(systemName: "checkmark.shield.fill")
                                    .font(.system(size: 12, weight: .semibold))
                                Text("前往「辅助功能」开启系统授权")
                                    .font(.system(size: 12.5, weight: .semibold))
                            }
                            .foregroundColor(emerald)
                            .frame(maxWidth: .infinity)
                            .frame(height: 36)
                            .background(
                                RoundedRectangle(cornerRadius: 9, style: .continuous)
                                    .fill(emerald.opacity(0.14))
                                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).stroke(emerald.opacity(0.42), lineWidth: 0.8))
                            )
                        }
                        .buttonStyle(.plain)

                        Button(action: { NSApp.terminate(nil) }) {
                            Text("完成")
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundColor(inkPrimary)
                                .padding(.horizontal, 18)
                                .frame(height: 36)
                                .background(
                                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                                        .fill(surfaceL2)
                                        .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).stroke(Color.white.opacity(0.12), lineWidth: 0.7))
                                )
                        }
                        .buttonStyle(.plain)
                    } else {
                        Button(action: { model.runInstall() }) {
                            HStack(spacing: 6) {
                                Image(systemName: model.installing ? "hourglass" : "arrow.down.circle.fill")
                                    .font(.system(size: 12.5, weight: .semibold))
                                Text(model.installing ? "正在部署核心组件..." : "立即部署无形之手 Pro v5.4")
                                    .font(.system(size: 13, weight: .semibold))
                            }
                            .foregroundColor(cyan)
                            .frame(maxWidth: .infinity)
                            .frame(height: 38)
                            .background(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .fill(cyan.opacity(0.14))
                                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(cyan.opacity(0.42), lineWidth: 0.8))
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(model.installing)
                    }
                }
            }
            .padding(22)
        }
        .frame(width: 488)
    }
}

final class InstallerAppDelegate: NSObject, NSApplicationDelegate {
    var win: NSWindow!
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let host = NSHostingView(rootView: InstallerView())
        win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 488, height: 310),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        win.appearance = NSAppearance(named: .darkAqua)
        win.title = "安装无形之手 Pro v5.4"
        win.contentView = host
        win.center()
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
let del = InstallerAppDelegate()
app.delegate = del
app.run()
