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
                Toggle("显示天气", isOn: Binding(get: { store.desired.weatherEnabled }, set: { value in
                    supervisor.updateConfiguration { $0.weatherEnabled = value }
                })).disabled(disabled)
                Picker("城市来源", selection: $mode) {
                    Text("自动").tag("auto")
                    Text("自定义").tag("custom")
                }.disabled(disabled || !store.desired.weatherEnabled)
                    .onChange(of: mode) { _, value in
                        searchTask?.cancel()
                        candidates = []
                        searchMessage = ""
                        if value == "auto" { supervisor.updateConfiguration { $0.weatherCity = nil } }
                    }
                if mode == "custom" {
                    LabeledContent("当前城市", value: store.desired.weatherCity?.label ?? "未选择")
                    TextField("输入城市名称", text: $name)
                        .onChange(of: name) { _, _ in
                            searchTask?.cancel()
                            candidates = []
                            searchMessage = ""
                        }
                    HStack {
                        Button(searchTask == nil ? "查找城市" : "正在查找…") { search() }
                            .disabled(searchTask != nil || name.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
                        if searchTask != nil { Button("取消") { searchTask?.cancel() } }
                    }
                    if !searchMessage.isEmpty { Text(searchMessage).font(.caption).foregroundStyle(.secondary) }
                    ForEach(candidates) { city in
                        HStack {
                            Text(city.label)
                            Spacer()
                            Button("选择此城市") { supervisor.updateConfiguration { $0.weatherCity = city } }.disabled(disabled)
                                .accessibilityLabel("选择天气城市：\(city.label)")
                        }
                    }
                }
            }
            Section("当前天气") {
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
            }
        }
    }

    private var statusText: String {
        switch supervisor.snapshot?.weather?.status {
        case "disabled": return "已关闭"
        case "loading": return "更新中…"
        case "fresh": return "已更新"
        case "error": return "更新失败"
        default: return supervisor.previewDirectory == nil ? "暂无数据" : "离线预览"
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
                searchMessage = values.isEmpty ? "没有找到匹配的城市" : ""
            } catch is CancellationError {
                searchMessage = "已取消"
            } catch {
                searchMessage = "查询失败，请重试。"
            }
        }
    }
}
