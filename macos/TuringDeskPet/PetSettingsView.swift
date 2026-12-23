import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct PetSettingsView: View {
    private static let builtinID = "builtin"
    private static let builtinFallback = PetDetails(
        name: "内置橘猫",
        description: "应用内置的橘猫桌宠。")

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
    @State private var visibleCount = 12
    @State private var installedImages: [String: NSImage] = [:]
    @State private var installedDetails: [String: PetDetails] = [:]
    @State private var installedFailed: Set<String> = []
    @State private var installedLoading: Set<String> = []
    @State private var installedEpoch = 0

    /// 卡片的形象区与文字区自适应列宽：宽窗口三列，窄窗口两列。
    private let cardColumns = [GridItem(.adaptive(minimum: 156), spacing: 12, alignment: .top)]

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

    private var visiblePets: [CatalogPet] {
        Array(matches.prefix(visibleCount))
    }

    private var installedKey: String {
        let ids = library.pets.map(\.id).joined(separator: ",")
        return "\(supervisor.state == .running ? "running" : "stopped")|\(ids)|\(installedEpoch)"
    }

    private var catalogKey: String {
        "\(search)|\(visibleCount)|\(catalog.revision)"
    }

    private var thumbnailScale: Int {
        displayScale > 1 ? 2 : 1
    }

    /// 目录画廊的渲染入口：下载到独立暂存目录，用核心生成 1x/2x 的空闲小场景图，不改动素材库或当前桌宠。
    private var catalogRenderer: @Sendable (CatalogPet) async throws -> NSImage {
        let library = library
        let supervisor = supervisor
        let scale = thumbnailScale
        return { pet in
            try await library.thumbnail(pet) { stage in
                try await supervisor.makePreview(scene: "idle", pet: .path(stage), thumbnail: true, scale: scale)
            }
        }
    }

    var body: some View {
        Group {
            Section("已安装桌宠") {
                LazyVGrid(columns: cardColumns, alignment: .leading, spacing: 12) {
                    builtinCard
                    ForEach(library.pets) { pet in installedCard(pet) }
                }
                .task(id: installedKey) { await loadInstalledPreviews() }
                HStack {
                    Button("导入本地素材…") { selectPet() }
                        .keyboardShortcut("o", modifiers: .command)
                        .disabled(disabled)
                    if task != nil { Button("取消") { task?.cancel() } }
                }
                if !library.message.isEmpty { Text(library.message).foregroundStyle(.secondary) }
                if !operationError.isEmpty { Text(operationError).foregroundStyle(.red) }
            }
            .alert("移除桌宠？", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } })) {
                Button("取消", role: .cancel) { removing = nil }
                Button("移除", role: .destructive) {
                    guard let pet = removing else { return }
                    removing = nil
                    run { try await supervisor.removePet(pet) }
                }
            } message: {
                Text("原始文件不受影响。")
            }
            Section("Petdex 公开目录") {
                HStack {
                    Button(catalog.loading ? "读取中…" : "读取 / 更新目录") {
                        catalogTask = Task { await catalog.refresh(); catalogTask = nil }
                    }.disabled(catalog.loading)
                    if catalog.loading { Button("取消") { catalogTask?.cancel() } }
                }
                if !catalog.message.isEmpty { Text(catalog.message).font(.caption).foregroundStyle(.secondary) }
                TextField("搜索名称、作者或 slug", text: $search)
                    .onChange(of: search) { _, _ in visibleCount = 12 }
                if visiblePets.isEmpty {
                    Text(catalog.pets.isEmpty ? "读取目录后可按名称或作者搜索。缩略图由本机核心生成，只访问 Petdex 官方 HTTPS 域名，仅用于展示；点“下载并使用”才会安装。" : "没有匹配项")
                        .font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    LazyVGrid(columns: cardColumns, alignment: .leading, spacing: 12) {
                        ForEach(visiblePets) { pet in
                            CatalogCard(
                                pet: pet,
                                image: catalog.thumbnails[pet.id],
                                loading: catalog.loadingThumbnails.contains(pet.id),
                                failed: catalog.failedThumbnails.contains(pet.id),
                                disabled: disabled,
                                onDownload: { run { try await supervisor.downloadPet(pet) } },
                                onLoad: { requestThumbnail(pet) })
                        }
                    }
                    .task(id: catalogKey) {
                        await catalog.loadThumbnails(for: visiblePets, scale: thumbnailScale, render: catalogRenderer)
                    }
                }
                if matches.count > visibleCount {
                    Button("显示更多（共 \(matches.count) 项）") { visibleCount += 12 }
                }
            }
            Section("场景预览") {
                Picker("场景", selection: $previewScene) {
                    ForEach(["idle", "working", "waiting", "done", "failed"], id: \.self) { kind in
                        Text(["idle": "空闲", "working": "工作中", "waiting": "等你处理", "done": "已完成", "failed": "失败"][kind]!).tag(kind)
                    }
                }
                Button("生成预览") {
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
                        } catch { operationError = "预览生成失败。" }
                    }
                }.disabled(supervisor.state != .running || previewing)
                if let preview {
                    Image(nsImage: preview).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                        .frame(maxWidth: 480).accessibilityLabel("桌宠场景预览")
                }
                Text("只生成本机 PNG，不改变当前 Agent 状态或副屏。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var builtinCard: some View {
        let details = installedDetails[Self.builtinID] ?? Self.builtinFallback
        return PetCard(
            name: details.name,
            author: nil,
            summary: details.description,
            keywords: Array(details.keywords.prefix(6)),
            license: nil,
            image: installedImages[Self.builtinID],
            loading: installedLoading.contains(Self.builtinID),
            failed: installedFailed.contains(Self.builtinID),
            selected: configuration.desired.petPath == nil,
            disabled: disabled,
            onUse: { supervisor.updateConfiguration { $0.petPath = nil } },
            onRemove: nil,
            onRetry: { retryInstalled() })
    }

    private func installedCard(_ pet: InstalledPet) -> some View {
        let details = installedDetails[pet.id]
            ?? PetDetails(name: pet.record.name, description: pet.record.license, author: pet.record.author)
        return PetCard(
            name: details.name,
            author: details.author ?? pet.record.author,
            summary: details.description,
            keywords: Array(details.keywords.prefix(6)),
            license: pet.record.license,
            image: installedImages[pet.id],
            loading: installedLoading.contains(pet.id),
            failed: installedFailed.contains(pet.id),
            selected: configuration.desired.petPath == pet.content.path,
            disabled: disabled,
            onUse: { supervisor.updateConfiguration { $0.petPath = pet.content.path } },
            onRemove: { removing = pet },
            onRetry: { retryInstalled() })
    }

    private func retryInstalled() {
        installedFailed.removeAll()
        installedEpoch += 1
    }

    @MainActor
    private func loadInstalledPreviews() async {
        installedFailed.removeAll()
        let liveIDs = Set(library.pets.map(\.id))
        installedImages = installedImages.filter { $0.key == Self.builtinID || liveIDs.contains($0.key) }
        installedDetails = installedDetails.filter { $0.key == Self.builtinID || liveIDs.contains($0.key) }
        guard supervisor.state == .running else { return }
        let scale = displayScale > 1 ? 2 : 1
        if installedImages[Self.builtinID] == nil || installedDetails[Self.builtinID] == nil {
            await loadInstalledPreview(id: Self.builtinID, target: .builtin, scale: scale)
            if Task.isCancelled { return }
        }
        for pet in library.pets {
            if Task.isCancelled { return }
            guard installedImages[pet.id] == nil || installedDetails[pet.id] == nil else { continue }
            await loadInstalledPreview(id: pet.id, target: .path(pet.content), scale: scale)
        }
    }

    @MainActor
    private func loadInstalledPreview(id: String, target: PreviewPet, scale: Int) async {
        installedLoading.insert(id)
        installedFailed.remove(id)
        defer { installedLoading.remove(id) }
        do {
            let result = try await supervisor.makePetPreview(scene: "idle", pet: target, thumbnail: true, scale: scale)
            defer { try? FileManager.default.removeItem(at: result.url) }
            let data = try PetLibrary.readFile(result.url, limit: 1024 * 1024)
            guard let image = NSImage(data: data) else { throw CoreSupervisor.ControlError.unavailable }
            try Task.checkCancellation()
            installedImages[id] = image
            if let details = result.details { installedDetails[id] = details }
        } catch is CancellationError {
            // 页面离开或重新加载：本次结果作废，下次进入会重新生成。
        } catch {
            installedFailed.insert(id)
        }
    }

    private func requestThumbnail(_ pet: CatalogPet) {
        catalog.clearThumbnailFailure(pet.id)
        Task { await catalog.loadThumbnails(for: [pet], scale: thumbnailScale, render: catalogRenderer) }
    }

    private func run(_ operation: @escaping () async throws -> Void) {
        guard task == nil else { return }
        operationError = ""
        task = Task { @MainActor in
            defer { task = nil }
            do { try await operation() }
            catch is CancellationError { operationError = "已取消。" }
            catch { operationError = "操作失败。" }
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

/// 已安装桌宠的卡片：上方是核心生成的形象，下面是 pet.json 的展示信息与操作。
private struct PetCard: View {
    let name: String
    let author: String?
    let summary: String
    let keywords: [String]
    let license: String?
    let image: NSImage?
    let loading: Bool
    let failed: Bool
    let selected: Bool
    let disabled: Bool
    let onUse: () -> Void
    let onRemove: (() -> Void)?
    let onRetry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 8) {
                picture
                texts
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .onTapGesture { if !selected && !disabled { onUse() } }
            .help(selected ? "当前正在使用" : "点按选用 \(name)")
            footer
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color(nsColor: .controlBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
            .strokeBorder(selected ? Color.accentColor.opacity(0.65) : Color.primary.opacity(0.08),
                          lineWidth: selected ? 1.5 : 1))
    }

    private var picture: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.primary.opacity(0.05))
            if let image {
                Image(nsImage: image)
                    .resizable().interpolation(.none).aspectRatio(contentMode: .fit)
                    .accessibilityLabel("\(name) 的空闲形象")
            } else if loading {
                ProgressView().controlSize(.small)
            } else if failed {
                VStack(spacing: 4) {
                    Text("形象加载失败").font(.caption2).foregroundStyle(.secondary)
                    Button("重试", action: onRetry).controlSize(.mini)
                }
            } else {
                Image(systemName: "pawprint.fill").font(.title2).foregroundStyle(.tertiary)
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: 128)
        .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
    }

    private var texts: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(.headline).lineLimit(1)
            if let author, !author.isEmpty {
                Text("作者：\(author)").font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            if !summary.isEmpty {
                Text(summary).font(.caption).foregroundStyle(.secondary)
                    .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
            if !keywords.isEmpty {
                Text(keywords.joined(separator: " · ")).font(.caption2).foregroundStyle(.tertiary)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
            if let license, !license.isEmpty {
                Text(license).font(.caption2).foregroundStyle(.tertiary)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 6) {
            if selected {
                Label("使用中", systemImage: "checkmark.circle.fill")
                    .font(.caption.weight(.medium)).foregroundStyle(Color.accentColor)
            } else {
                Button("使用", action: onUse)
                    .buttonStyle(.borderedProminent).controlSize(.small).disabled(disabled)
                    .accessibilityLabel("使用桌宠：\(name)")
            }
            Spacer(minLength: 0)
            if let onRemove {
                Button("移除…", role: .destructive, action: onRemove).controlSize(.small).disabled(disabled)
                    .accessibilityLabel("移除桌宠：\(name)")
            }
        }
    }
}

/// 公开目录的卡片：缩略图由页面自动加载；下载并按“下载并使用”才会进入素材库。
private struct CatalogCard: View {
    let pet: CatalogPet
    let image: NSImage?
    let loading: Bool
    let failed: Bool
    let disabled: Bool
    let onDownload: () -> Void
    let onLoad: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ZStack {
                RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.primary.opacity(0.05))
                if let image {
                    Image(nsImage: image)
                        .resizable().interpolation(.none).aspectRatio(contentMode: .fit)
                        .accessibilityLabel("\(pet.displayName) 的缩略图")
                } else if loading {
                    ProgressView().controlSize(.small)
                } else if failed {
                    VStack(spacing: 3) {
                        Text("缩略图加载失败").font(.caption2).foregroundStyle(.secondary)
                        Button("重试", action: onLoad).controlSize(.mini)
                    }
                } else {
                    VStack(spacing: 4) {
                        Image(systemName: "photo").font(.title3).foregroundStyle(.tertiary)
                        Button("加载形象", action: onLoad).controlSize(.mini)
                    }
                }
            }
            .frame(maxWidth: .infinity)
            .frame(height: 108)
            .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
            Text(pet.displayName).font(.subheadline.weight(.semibold)).lineLimit(1)
            Text(pet.submittedBy.map { "作者：\($0)" } ?? "作者未注明")
                .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            Button("下载并使用", action: onDownload).controlSize(.small).disabled(disabled)
                .accessibilityLabel("下载并使用桌宠：\(pet.displayName)")
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color(nsColor: .controlBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.primary.opacity(0.08)))
    }
}
