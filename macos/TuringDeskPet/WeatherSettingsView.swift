import SwiftUI

struct WeatherSearch {
    private struct Response: Decodable {
        struct Candidate: Decodable {
            let id: Int
            let name: String
            let admin1: String?
            let country: String?
            let latitude: Double
            let longitude: Double
        }
        let results: [Candidate]?
    }

    static func decode(_ data: Data) throws -> [WeatherCity] {
        guard data.count <= 64 * 1024 else { throw SafeDownload.Failure.tooLarge }
        let response = try JSONDecoder().decode(Response.self, from: data)
        guard (response.results?.count ?? 0) <= 10 else { throw SafeDownload.Failure.response }
        let cities = (response.results ?? []).map {
            WeatherCity(id: $0.id, name: $0.name, admin: $0.admin1 ?? "", country: $0.country ?? "",
                        latitude: $0.latitude, longitude: $0.longitude)
        }
        guard Set(cities.map(\.id)).count == cities.count else { throw SafeDownload.Failure.response }
        for city in cities { try city.validate() }
        return cities
    }

    static func search(_ name: String) async throws -> [WeatherCity] {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (2...128).contains(name.count), !name.contains("\0") else { throw SafeDownload.Failure.response }
        var url = URLComponents(string: "https://geocoding-api.open-meteo.com/v1/search")!
        url.queryItems = [URLQueryItem(name: "name", value: name), URLQueryItem(name: "count", value: "10"),
                         URLQueryItem(name: "language", value: "zh"), URLQueryItem(name: "format", value: "json")]
        let data = try await SafeDownload.get(url.url!, limit: 64 * 1024, hosts: ["geocoding-api.open-meteo.com"])
        try Task.checkCancellation()
        return try decode(data)
    }
}

struct WeatherSettingsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @ObservedObject private var store: ConfigurationStore
    @State private var mode: String
    @State private var name = ""
    @State private var candidates: [WeatherCity] = []
    @State private var searchTask: Task<Void, Never>?
    @State private var searchMessage = ""

    init(supervisor: CoreSupervisor) {
        self.supervisor = supervisor
        store = supervisor.configuration
        _mode = State(initialValue: supervisor.configuration.desired.weatherCity == nil ? "auto" : "custom")
    }

    private var disabled: Bool {
        supervisor.state != .running || store.blocked || supervisor.applyingConfiguration
    }

    var body: some View {
        Group {
            Section("天气与城市") {
                Toggle("在副屏显示天气", isOn: Binding(get: { store.desired.weatherEnabled }, set: { value in
                    supervisor.updateConfiguration { $0.weatherEnabled = value }
                })).disabled(disabled)
                Picker("城市来源", selection: $mode) {
                    Text("自动（公网出口城市）").tag("auto")
                    Text("自定义城市").tag("custom")
                }.disabled(disabled || !store.desired.weatherEnabled)
                    .onChange(of: mode) { _, value in
                        searchTask?.cancel()
                        if value == "auto" { supervisor.updateConfiguration { $0.weatherCity = nil } }
                    }
                if mode == "custom" {
                    LabeledContent("已保存城市", value: store.desired.weatherCity?.label ?? "尚未选择；仍使用自动城市")
                    TextField("城市名称（至少两个字符）", text: $name)
                        .onChange(of: name) { _, _ in searchTask?.cancel(); candidates = [] }
                    HStack {
                        Button(searchTask == nil ? "查找候选城市" : "正在查找…") { search() }
                            .disabled(searchTask != nil || name.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
                        if searchTask != nil { Button("取消") { searchTask?.cancel() } }
                    }
                    ForEach(candidates) { city in
                        HStack {
                            Text(city.label)
                            Spacer()
                            Button("选择此城市") { supervisor.updateConfiguration { $0.weatherCity = city } }.disabled(disabled)
                                .accessibilityLabel("选择天气城市：\(city.label)")
                        }
                    }
                    if !searchMessage.isEmpty { Text(searchMessage).font(.caption).foregroundStyle(.secondary) }
                    Text("同名城市请核对行政区和国家；只有点击选择才保存。")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Text("关闭天气后仅显示本地日期时间；在途请求的结果会被忽略，不影响 Agent 或副屏。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("当前缓存") {
                LabeledContent("状态", value: statusText)
                if let weather = supervisor.snapshot?.weather {
                    if let city = weather.city { LabeledContent("城市", value: city) }
                    if let text = weather.text { LabeledContent("天气", value: text) }
                    if let time = weather.fetchedAt {
                        LabeledContent("更新时间") { Text(Date(timeIntervalSince1970: time), style: .time) }
                    }
                }
                Button("刷新天气") { supervisor.perform("refresh_weather") }
                    .disabled(disabled || !store.desired.weatherEnabled || supervisor.snapshot?.weather?.status == "loading")
                Text("每 10 分钟刷新，有效期 2 小时；手动请求合并并限频，失败保留同一城市的有效缓存。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("联网与数据") {
                Text("自动模式向 ipip.net 查询公网出口城市，再向 Open-Meteo 查询天气；自定义模式仅向 Open-Meteo 发送所选城市坐标，不请求 IP 城市接口。城市搜索也使用 Open-Meteo。")
                Text("坐标只保存在本机 0600 配置中；天气缓存、日志和状态通道不包含 IP、坐标或任务内容。服务会看到公网 IP，不申请系统定位权限。")
                Text("天气数据：Open-Meteo（CC BY 4.0）。公开或商业分发前仍需核实 API 使用条件。")
            }.font(.caption).foregroundStyle(.secondary)
        }
    }

    private var statusText: String {
        switch supervisor.snapshot?.weather?.status {
        case "disabled": return "已关闭"
        case "loading": return "正在刷新"
        case "fresh": return "缓存有效"
        case "error": return "刷新失败；有效缓存仍可显示"
        default: return supervisor.previewDirectory == nil ? "没有有效缓存 / 已过期" : "离线预览，不请求天气"
        }
    }

    private func search() {
        guard searchTask == nil else { return }
        let query = name
        searchMessage = ""
        searchTask = Task { @MainActor in
            defer { searchTask = nil }
            do {
                let values = try await WeatherSearch.search(query)
                try Task.checkCancellation()
                candidates = values
                searchMessage = values.isEmpty ? "没有找到候选城市，请换一个名称。" : "请选择具体城市。"
            } catch is CancellationError { searchMessage = "已取消，没有修改城市。" }
            catch { searchMessage = "查询失败，没有修改城市；请稍后重试。" }
        }
    }
}
