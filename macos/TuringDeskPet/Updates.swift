import AppKit
import Sparkle

@MainActor
final class UpdateCoordinator: NSObject, SPUUpdaterDelegate, SPUStandardUserDriverDelegate {
    private static let feedURLString = "https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml"
    private var controller: SPUStandardUpdaterController?

    static func configurationIssue(bundle: Bundle = .main) -> String? {
        guard let info = bundle.infoDictionary else {
            return "应用缺少更新配置，请从 GitHub Releases 下载正式版本。"
        }
        guard info["SUFeedURL"] as? String == feedURLString else {
            return "更新源配置不正确，请从 GitHub Releases 下载正式版本。"
        }
        guard let encodedKey = info["SUPublicEDKey"] as? String,
              encodedKey != "REPLACE_WITH_PRODUCTION_EDDSA_PUBLIC_KEY",
              let key = Data(base64Encoded: encodedKey), key.count == 32 else {
            return "此版本尚未配置有效的更新公钥，请从 GitHub Releases 下载正式版本。"
        }
        guard info["SUEnableAutomaticChecks"] as? Bool == true,
              info["SUAutomaticallyUpdate"] as? Bool == false else {
            return "自动更新配置不完整，请从 GitHub Releases 下载正式版本。"
        }
        return nil
    }

    func start() {
        guard controller == nil, Self.configurationIssue() == nil else { return }
        controller = SPUStandardUpdaterController(
            startingUpdater: true,
            updaterDelegate: self,
            userDriverDelegate: self
        )
    }

    func checkForUpdates() {
        if let issue = Self.configurationIssue() {
            NSApp.activate(ignoringOtherApps: true)
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "无法检查更新"
            alert.informativeText = issue
            alert.addButton(withTitle: "好")
            alert.runModal()
            return
        }
        start()
        controller?.checkForUpdates(nil)
    }
}
