# Turing 桌宠

把 DSH 和 Codex 的任务状态放到桌边的一块小屏上。

Turing 桌宠让一块 480×320 的 Turing 3.5 英寸 USB 屏常驻显示 AI 任务状态：正在执行什么、是否在等你批准或回答、是否完成或出错，不用反复切回 DSH 或 Codex 的窗口。配置通过原生 macOS 菜单栏应用完成，日常使用不需要手改配置文件。

> **开发中**：当前版本 0.3.3 仅支持 macOS 26（Apple Silicon）。安装包使用 ad hoc 签名，尚未做 Apple Developer ID 签名和公证，首次打开可能需要在「系统设置 → 隐私与安全性」中放行。功能与界面仍可能调整。

![工作中状态的内置橘猫和任务卡片](previews/working.png)

*内置橘猫的离线预览，不含顶栏的日期、时间与天气；更多画面见 [previews/](previews/)。*

## 五种状态

| 状态 | 屏幕显示 | 说明 |
| --- | --- | --- |
| 空闲 | 桌宠休息，显示最近 3 个结束的任务和绿色勾，顶栏显示日期、时间与天气 | 没有正在进行的 DSH 或 Codex 任务 |
| 工作中 | 桌宠工作，卡片显示任务标题 | 有任务正在执行 |
| 等你处理 | 提示需要你的批准或回答 | 一直保留，直到你处理完 |
| 已完成 | 显示完成提示 | 默认约 20 秒后回到空闲 |
| 出错了 | 显示错误摘要 | 默认约 30 秒后回到空闲 |

同一时间有多个任务运行时，卡片会逐行显示各任务的标题；超过 3 个后合并为「N 个任务进行中」。右上角标明来源是 DSH 还是 Codex。完成和失败的提醒时长可在设置中调整，任务标题也可以关闭。

## 主要功能

- **菜单栏应用**：常驻 macOS 菜单栏，不占 Dock；首次启动有引导，设置窗口包含开始使用、概览、屏幕、桌宠、天气、Agent 接入、通用、旧版迁移、诊断与关于九页，可在窗口内用 ⌘1–⌘9 切换。菜单里可以直接暂停或恢复副屏、切换亮度、切换最近使用的桌宠、开关主屏休眠跟随、刷新天气和重启核心。
- **应用内更新**：内置 [Sparkle](https://sparkle-project.org/) 2。默认每 24 小时检查一次 GitHub Releases 的最新正式版本，也可通过菜单栏或「诊断与关于」页的「检查更新…」立即检查。发现新版本后显示 Sparkle 标准更新窗口，由用户决定安装、跳过此版本或稍后提醒；不会静默安装。后台检查失败不打扰用户，手动检查失败会显示原因。
- **屏幕显示**：亮度可在 0–100% 之间调整，菜单提供 25%、50%、75%、100% 预设。任务或文案变化时整屏重绘；同一画面下，开启动画后只在桌宠区域播放动画，每秒最多 1 帧。
- **桌宠与素材**：内置一只橘猫；也可以浏览和下载第三方 [Petdex](https://github.com/crafter-station/petdex) 公共目录里的素材，或导入本地的目录、`pet.json`、zip 压缩包。导入和下载的素材由应用统一管理，支持五种状态的动画与 1×、Retina 2× 预览；某个状态缺少动画时会回退到空闲状态的帧。
- **天气**：可在设置中关闭。自动模式根据公网 IP 判断所在城市，也可以搜索并指定城市；自定义城市时不会用 IP 定位。每 10 分钟刷新一次，网络失败时会保留上一次的天气，不影响桌宠和其他状态显示。
- **自动关屏**：系统锁屏时关闭副屏并释放 USB 设备，解锁后恢复显示；主屏休眠和亮起时也可以自动跟随。锁屏期间仍会接收任务事件，只是不写屏。
- **登录项与旧版迁移**：可在「通用」中把应用登记为登录项；如果之前通过 LaunchAgent 运行过旧版，可在「旧版迁移」中迁移或恢复，不会改动其他 LaunchAgent。

## 安装

### 需要

- macOS 26，Apple Silicon（arm64）
- 一块 Turing Smart Screen 3.5 英寸 USB 屏（480×320，VID:PID `1a86:5722`）。目前只适配这一款屏幕。

### 安装包

从 [GitHub Releases](https://github.com/zwh8800/turing-desk-pet/releases) 下载 `TuringDeskPet-<版本>-arm64.dmg`，打开后把「Turing 桌宠」拖进「Applications」。当前提供的是开发构建；如果系统阻止打开，请到「系统设置 → 隐私与安全性」中允许运行。

首个包含自动更新的版本需要手动安装一次；之后的正式版本可在应用内检查并安装。更新清单与安装包使用同一个 Release 托管，不需要另装更新器或运行其他服务。

### 首次使用

1. 连接 Turing 屏幕并打开应用。菜单栏会出现图标，按引导完成设置；需要开机自动启动时，在「通用」中登记登录项。
2. 在「桌宠」中选择内置橘猫、Petdex 目录里的素材，或导入自己的 Petdex 素材。
3. 在「Agent 接入」中按提示连接 DSH 和 Codex，详见下一节。

安装版自带运行所需的 Python 核心和依赖库，不需要另外安装 Python、Homebrew 或 Node.js。

## 连接 DSH 与 Codex

Turing 桌宠只观察状态，不会替你批准操作、回答问题或改变 DSH 或 Codex 的行为。目前支持 DSH 和 Codex：

- **DSH**：在「Agent 接入」中准备插件，再通过 DSH 的官方插件安装流程安装并启用。插件只监听顶层会话的工作和等待状态。
- **Codex**：在「Agent 接入」中合并安装本项目的 hooks。安装时会保留你已有的 hooks，也不会改动 `notify` 设置；移除时只删除本项目添加的条目。装好后还需要在 Codex 的「设置 → Hooks」或 `/hooks` 中审核并信任这些 hooks，Codex 才会执行它们。

## 隐私与联网

- **任务信息留在本机**：DSH 和 Codex 的事件只在本机传给屏幕核心，不发送到网络。接入组件只传递显示状态所需的会话、轮次、任务标题等短信息，不转发提示词、工具参数、模型回复或工具输出；任务标题不会写入日志，也不会改变 DSH 或 Codex 的审批与执行结果。
- **会联网的功能**：
  - 天气：开启后访问 `myip.ipip.net` 判断所在城市，再向 Open-Meteo 查询天气；自定义城市时不查询 IP。自动模式不保存 IP 或坐标，天气功能可以完全关闭。
  - Petdex：你浏览目录、加载缩略图和下载素材时会访问 Petdex 相关服务。和普通网络请求一样，对方能看到你的 IP 等常规请求信息。
  - 自动更新：应用读取本仓库 GitHub Releases 中的更新清单；经你确认安装后，再从对应的 Release 下载 DMG。请求不包含任务、会话或屏幕内容；GitHub 与其他普通网络请求一样能看到你的 IP 等常规请求信息。
- **诊断导出**：在「诊断与关于」中可以导出排查问题的文件，导出内容会按白名单做脱敏，不包含任务标题或对话内容。

项目没有账号系统，也没有使用统计或遥测。第三方桌宠素材不随本仓库分发；使用、修改或再分发前，请查看素材卡片上标明的作者和许可。

## 参与开发

需要 macOS 26（arm64）、完整的 Xcode、Homebrew 提供的 `libusb`、Python 3.12+ 和 Node.js 20+。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev,packaging]'
.venv/bin/python -m pip install -r packaging/requirements-build.txt

# 构建核心与原生应用（默认 Debug）
.venv/bin/python packaging/build.py
```

产物位于 `build/DerivedData/Build/Products/Debug/Turing 桌宠.app`。构建只写仓库里的 `build/`，不会安装应用，也不会修改 DSH 或 Codex 的配置。打包依赖的锁定版本见 `packaging/requirements-build.txt`。

打包生成的 DMG 带专用安装底图与 Finder 图标布局（左侧橘猫 App、右侧 Applications 链接），效果预览见 [packaging/dmg/preview.png](packaging/dmg/preview.png)（模拟 Finder 绘制）。修改 `packaging/dmg/make_background.py` 后可重新生成 1×/2× 底图；`packaging/release.py` 会把底图与布局写入临时可写镜像，再生成只读压缩 DMG。

自动更新由 Sparkle 2 负责，完整设计、发布流程和密钥管理见 [自动更新方案](docs/auto-update-plan.md)。源码中的 `SUPublicEDKey` 已配置生产 Ed25519 公钥，私钥只保存在 GitHub `release` Environment 的 `SPARKLE_ED_PRIVATE_KEY` Secret 与离线备份中，该 Environment 只允许 `v*` 标签部署。推送版本 tag 后，发布工作流会构建 DMG、生成并核对清单，再发布 Release。正式打 tag、配置 Secret 和发布 Release 需要仓库管理员按方案执行。

```bash
# Python 核心与流程测试
.venv/bin/python -m pytest

# DSH 插件测试
npm --prefix dsh-plugin test

# macOS 原生应用测试
.venv/bin/python macos/Tests/run.py
```

天气、HiDPI 预览等界面专项测试需要已解锁的图形会话，用法见 [macos/Tests/ui/README.md](macos/Tests/ui/README.md)。

主要目录：

- `macos/`：原生菜单栏应用、Swift 测试和 Codex 适配器 `PetHook`
- `pet/`：本地核心，负责事件状态机、画面渲染、天气缓存和 USB 屏幕驱动
- `dsh-plugin/`：DSH Host 插件
- `codex-hooks/`：旧版 Python Codex hook 与 hooks.json 安装器
- `packaging/`：核心打包、Sparkle 清单生成与校验、发布脚本和 DMG 生成
- `launchd/`：旧版 LaunchAgent 安装/卸载与迁移参考
- `docs/`、`previews/`：设计文档、架构图和离线预览

更多资料：

- [原生 macOS 应用设计与架构](docs/macos-app-design.md)（[架构图](docs/macos-app-architecture.svg)）
- [应用自动更新方案](docs/auto-update-plan.md)（Sparkle 2、更新清单与发布流水线）
- [核心技术方案](docs/technical-design.md)（[架构图](docs/architecture.svg)、[屏幕布局草图](docs/ui-layout.svg)）

## 许可证

除另有说明的第三方内容外，本仓库原创的代码、界面、文档和内置橘猫素材采用 [MIT 许可证](LICENSE)，版权归 wastecat 所有。

从 Petdex 下载或自行导入的第三方桌宠素材不适用 MIT，仍遵循原作者或其许可；随安装包分发的 Python、Pillow、numpy、pyusb、libusb 等组件继续遵循各自许可证，可在应用的「诊断与关于 → 查看随包依赖许可」中查看。
