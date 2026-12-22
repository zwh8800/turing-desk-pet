import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct PetSettingsView: View {
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var supervisor: CoreSupervisor
    @ObservedObject private var library: PetLibrary
    @ObservedObject private var catalog: PetdexCatalog
    @ObservedObject private var configuration: ConfigurationStore
    @State private var search = ""
    @State private var task: Task<Void, Never>?
    @State private var catalogTask: Task<Void, Never>?
    @State private var removing: InstalledPet?
    @State private var operationError = ""
    @State private var previewScene = "idle"
    @State private var preview: NSImage?
    @State private var previewing = false
    @State private var visibleCount = 30
    @State private var thumbnails: [String: NSImage] = [:]

    init(supervisor: CoreSupervisor) {
        self.supervisor = supervisor
        library = supervisor.library
        catalog = supervisor.catalog
        configuration = supervisor.configuration
    }

    private var disabled: Bool {
        supervisor.state != .running || configuration.blocked || supervisor.applyingConfiguration || task != nil
    }

    private var matches: [CatalogPet] {
        search.isEmpty ? catalog.pets : catalog.pets.filter {
            $0.displayName.localizedCaseInsensitiveContains(search) || $0.slug.localizedCaseInsensitiveContains(search)
                || ($0.submittedBy?.localizedCaseInsensitiveContains(search) ?? false)
        }
    }

    var body: some View {
        Group {
            Section("已安装桌宠") {
                HStack {
                    Label("内置橘猫", systemImage: "pawprint")
                    Spacer()
                    Button(configuration.desired.petPath == nil ? "正在使用" : "使用") {
                        supervisor.updateConfiguration { $0.petPath = nil }
                    }.disabled(disabled || configuration.desired.petPath == nil)
                }
                ForEach(library.pets) { pet in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(pet.record.name)
                            Text(pet.record.author.map { "作者：\($0) · \(pet.record.license)" } ?? pet.record.license)
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button(configuration.desired.petPath == pet.content.path ? "正在使用" : "使用") {
                            supervisor.updateConfiguration { $0.petPath = pet.content.path }
                        }.disabled(disabled || configuration.desired.petPath == pet.content.path)
                            .accessibilityLabel("\(pet.record.name)：\(configuration.desired.petPath == pet.content.path ? "正在使用" : "使用")")
                        Button("移除…", role: .destructive) { removing = pet }.disabled(disabled)
                            .accessibilityLabel("移除桌宠：\(pet.record.name)")
                    }
                }
                Button("导入本地素材…") { selectPet() }
                    .keyboardShortcut("o", modifiers: .command)
                    .disabled(disabled)
                Text("支持目录、pet.json、zip；复制到应用素材库并由核心校验后才使用，不依赖 Downloads。")
                    .font(.caption).foregroundStyle(.secondary)
                if !library.message.isEmpty { Text(library.message).foregroundStyle(.secondary) }
                if task != nil { Button("取消素材操作") { task?.cancel() } }
                if !operationError.isEmpty { Text(operationError).foregroundStyle(.red) }
            }
            .alert("移除桌宠素材？", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } })) {
                Button("取消", role: .cancel) { removing = nil }
                Button("移除", role: .destructive) {
                    guard let pet = removing else { return }
                    removing = nil
                    run { try await supervisor.removePet(pet) }
                }
            } message: {
                Text("只删除应用托管的这份素材。若正在使用，会先切回内置橘猫；原始文件不受影响。")
            }
            Section("Petdex 公开目录") {
                HStack {
                    Button(catalog.loading ? "正在读取…" : "读取 / 更新目录") {
                        catalogTask = Task { await catalog.refresh(); catalogTask = nil }
                    }.disabled(catalog.loading)
                    if catalog.loading { Button("取消读取") { catalogTask?.cancel() } }
                }
                Text(catalog.message).font(.caption).foregroundStyle(.secondary)
                TextField("搜索名称、作者或 slug", text: $search)
                    .onChange(of: search) { _, _ in visibleCount = 30; thumbnails.removeAll() }
                ForEach(Array(matches.prefix(visibleCount))) { pet in
                    HStack {
                        if let image = thumbnails[pet.id] {
                            Image(nsImage: image).resizable().interpolation(.none).aspectRatio(contentMode: .fit)
                                .frame(width: 64, height: 70).accessibilityLabel("\(pet.displayName) 空闲缩略图")
                        }
                        VStack(alignment: .leading) {
                            Text(pet.displayName)
                            Text(pet.submittedBy.map { "作者：\($0)" } ?? "作者未注明")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("查看缩略图") {
                            run {
                                let url = try await library.preview(pet) {
                                    try await supervisor.makePreview(scene: "idle", pet: $0, thumbnail: true)
                                }
                                defer { try? FileManager.default.removeItem(at: url) }
                                try Task.checkCancellation()
                                let data = try PetLibrary.readFile(url, limit: 1024 * 1024)
                                guard let image = NSImage(data: data) else { throw CoreSupervisor.ControlError.unavailable }
                                if thumbnails.count >= 30 { thumbnails.removeAll() }
                                thumbnails[pet.id] = image
                            }
                        }.disabled(disabled || thumbnails[pet.id] != nil)
                            .accessibilityLabel("查看桌宠缩略图：\(pet.displayName)")
                        Button("下载并使用") { run { try await supervisor.downloadPet(pet) } }.disabled(disabled)
                            .accessibilityLabel("下载并使用桌宠：\(pet.displayName)")
                    }
                }
                if matches.count > visibleCount { Button("显示更多（共 \(matches.count) 项）") { visibleCount += 30 } }
                Text("查看缩略图会临时下载该项 manifest 和图集，由核心校验生成静态预览；不安装或切换素材，不批量加载。内存最多保留 30 张，临时素材与 PNG 用后清理。目录与素材只访问 Petdex 官方 HTTPS 域名；服务会看到公网 IP。美术版权归作者，目录未声明的许可不代表可再分发。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("离线场景预览") {
                Picker("场景", selection: $previewScene) {
                    ForEach(["idle", "working", "waiting", "done", "failed"], id: \.self) { kind in
                        Text(["idle": "空闲", "working": "工作中", "waiting": "等你处理", "done": "已完成", "failed": "失败"][kind]!).tag(kind)
                    }
                }
                Button(previewing ? "正在生成…" : "生成预览") {
                    previewing = true
                    operationError = ""
                    Task { @MainActor in
                        defer { previewing = false }
                        do {
                            let url = try await supervisor.makePreview(scene: previewScene, scale: displayScale > 1 ? 2 : 1)
                            guard let image = NSImage(contentsOf: url) else { throw CoreSupervisor.ControlError.unavailable }
                            image.size = NSSize(width: 480, height: 320)
                            preview = image
                            try? FileManager.default.removeItem(at: url)
                        } catch { operationError = "预览生成失败，请确认核心正在运行。" }
                    }
                }.disabled(supervisor.state != .running || previewing)
                if let preview {
                    Image(nsImage: preview).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                        .frame(maxWidth: 480).accessibilityLabel("桌宠场景预览")
                }
                Text("只生成本机 PNG，不改变当前 Agent 状态或副屏。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func run(_ operation: @escaping () async throws -> Void) {
        guard task == nil else { return }
        operationError = ""
        task = Task { @MainActor in
            defer { task = nil }
            do { try await operation() }
            catch is CancellationError { operationError = "已取消，当前桌宠保持不变。" }
            catch { operationError = "素材操作未完成，当前桌宠保持不变；请检查素材或稍后重试。" }
        }
    }

    private func selectPet() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json, .zip]
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.prompt = "导入桌宠"
        panel.begin { response in
            if response == .OK, let url = panel.url { run { try await supervisor.importPet(url) } }
        }
    }
}
