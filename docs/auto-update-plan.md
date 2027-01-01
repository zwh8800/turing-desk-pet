# 技术方案：应用自动更新

> 状态：应用与发布链路已实现并通过本机预演、脚本测试；生产密钥已配置，v0.3.0、v0.3.1、v0.3.2、v0.3.3 与 v0.3.4 已正式发布并核对清单、签名与 DMG；应用内更新验收待做，记录见第 7.1 节（方案确认 2026-12-23，实施记录 2026-12-24，v0.3.1、v0.3.2 与 v0.3.3 发布记录 2026-12-25，v0.3.4 发布记录 2027-01-02）
> 适用：原生 macOS 菜单栏应用（macOS 26，arm64）
> 更新框架：Sparkle 2
> 更新清单：[appcast.xml](https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml)
> 安装包：GitHub Release 上的 DMG

相关方案：[原生 macOS 应用设计](macos-app-design.md)、[原核心技术方案](technical-design.md)。本文只描述自动更新，不改动宿主接入、屏幕策略和设备驱动。

## 1. 目标与结果

用户从 GitHub Release 手动安装第一个带自动更新能力的版本后，后续正式版通过应用内提示完成升级：

1. 应用按 Sparkle 的周期自动检查更新，默认每 24 小时一次；菜单和「诊断与关于」页也可立即检查。
2. 发现更高的正式版本时，显示 Sparkle 的标准更新窗口，说明新版本号，由用户决定安装、跳过此版本或稍后提醒。
3. 用户点安装后，Sparkle 下载 DMG、校验更新包签名、让当前应用正常退出、替换 App 并重新打开。默认不自动安装。
4. 用户配置、登录项、宿主接入配置和素材继续保留；不修改宿主目录和系统里其他服务。

不启用独立更新服务器、GitHub Pages 或单独的清单分支：

- 每个 tag 发布一个只属于自己的 `appcast.xml`，作为该 tag 的 GitHub Release 资产，和 DMG 放在同一个 Release；
- App 读取 GitHub 的固定地址 `https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml`，由 GitHub 定位到最新正式 Release 中的清单；
- 发布流程先准备草稿 Release，上传并核对 DMG 和清单，最后发布草稿。整个发布过程由 tag 触发，不需要人工上线。

### 1.1 本次不做

- beta 渠道、分阶段发布、增量更新包、回退到旧版本、保留历史版本清单。
- 自定义更新窗口、更新设置页、后台静默安装机制。
- 把 DSH 宿主里已安装的插件副本一起更新；那需要重新走 DSH 的插件安装流程。
- 用自动更新解决 Developer ID 签名和 Apple 公证；这是独立事项。当前 ad hoc 发行方式能否可靠更新，要在实施第一阶段实测，见 5.1。

### 1.2 采用的决定

| 项目 | 决定 | 原因 |
| --- | --- | --- |
| 更新实现 | Sparkle 2，Swift Package Manager 嵌入 | 下载、Ed25519 更新包签名、安装替换、重开和标准更新窗口都由框架负责，不再自写更新器 |
| 更新清单地址 | `https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml` | GitHub 的固定入口各自定位到最新正式 Release 的资产，不依赖分支文件 |
| 安装包位置 | 同一 tag 的 GitHub Release 资产 | 清单与所指的 DMG 同属一个 Release，不跨版本引用 |
| 清单产生方式 | 草稿 Release 内先放好 DMG 和签名清单，再正式发布 | 草稿未发布时用户读不到；正式发布一次切换，失败不留下半套产物 |
| 自动检查 | 默认开启；手动检查共用同一入口 | 达到「有新版本就提示」；用户仍需点安装 |
| 清单内容 | 只列当前最新正式版 | 旧版本直接与最新版比较；不用每次收集历史 DMG |
| 发布说明 | 首版使用 Sparkle 默认界面，不嵌入自定义 HTML | 现有发布说明由 GitHub 自动生成，不为此增加另一套手写流程 |

## 2. 现状与限制

以下事实核实于 2026-12-23。

| 项目 | 现状 | 对方案的影响 |
| --- | --- | --- |
| 原应用版本号 | `macos/TuringDeskPet/Info.plist` 的 `CFBundleShortVersionString` 为 `0.2.1`，`CFBundleVersion` 固定为 `1` | Sparkle 用 `CFBundleVersion` 比较版本，固定不变不会触发更新；必须每版递增。关于页和诊断导出还把版本写死为 `0.2.1`，需要改为读包信息 |
| 已有发行链 | `.github/workflows/release.yml` 在 tag 推送时检查 tag 与 `CFBundleShortVersionString` 一致，构建 Release、生成 DMG，并直接创建/更新已经公开的 GitHub Release | 保留构建与 DMG 生成；发布步骤改为先建草稿、上传 DMG 和清单并核对，再发布；已公开的 Release 不再覆盖资产 |
| 签名方式 | `packaging/release.py` 以 ad hoc 身份签名，主 App 带 Hardened Runtime；当前没有 Developer ID 和公证 | Sparkle 的 Ed25519 包签名是更新可信的主要依据；嵌入框架后能否在当前运行时限制下加载并完成替换，必须先实测 |
| 退出流程 | 应用实现 `applicationShouldTerminate`，返回 `.terminateLater`，等核心退出后才完成退出 | 更新替换 App 前必须走这条路，先停核心、关屏、释放 USB；不能被强制结束 |
| 清单地址 | 目标地址是 GitHub 文档规定的「最新正式 Release 的指定资产」固定链接；现有 Release 没有 `appcast.xml`，无法读取有效清单 | 首个带 Sparkle 的版本发布后才会有可用清单；实施时要实测 Sparkle 跟随 GitHub 跳转读取清单，以及正式发布后何时切到新清单 |
| 历史版本 | 已发布的 0.2.x 不含 Sparkle，也不会产生清单 | 首个带 Sparkle 的版本必须手动安装一次；只能从它升级到下一版开始验证自动更新 |

更新检查和下载都依赖 GitHub。部分网络环境访问 GitHub 不稳定；更新检查或下载失败不能影响桌宠、核心和宿主正常工作。

## 3. 更新流程

```text
推正式 tag vX.Y.Z
   │
   ▼
GitHub Actions：校验版本 → 构建 → 签名/审计 → 生成 DMG
   │
   ▼
生成签名 appcast.xml → 创建草稿 Release
   │
   ▼
上传 DMG 和 appcast.xml → 核对两个资产和清单
   │
   ├─ 任一步失败：保留草稿或停止，用户仍读旧清单
   │
   ▼
正式发布草稿（设为 latest）→ 固定地址切到本次 appcast.xml

已安装的 App（Sparkle）
   │  读取固定地址（GitHub 定位到最新正式 Release 的清单）
   ▼
有新版本 → 标准更新窗口 → 用户点安装
   │
   ▼
下载该 Release 的 DMG → 校验 Ed25519 签名和更新内容
   │
   ▼
正常退出当前 App 与核心 → 替换 App → 重新打开
```

### 3.1 清单内容与托管

`appcast.xml` 由 Sparkle 官方发布工具 `generate_appcast` 从本次 DMG 生成，不由人手拼接。每个可用版本包含：

- 展示版本 `sparkle:shortVersionString` 和比较版本 `sparkle:version`；
- 同一个 tag 的 GitHub Release 中的 DMG 下载地址、文件大小；
- Sparkle Ed25519 更新包签名 `sparkle:edSignature`。

签名使用发布密钥。公钥固定写在 App 的 `Info.plist`；私钥只放受标签限制的 GitHub Actions Environment Secret 和离线备份。清单不靠手改字段维护，也不放在 DMG 里。

固定清单地址指向最新正式 Release 中的 `appcast.xml`：

- 草稿、预发布 Release 不算 latest；其中的文件和清单对普通更新客户端不可用；
- 新 tag 的 Release 正式发布后，固定地址随 GitHub 的 latest 一起指向它；
- 旧 tag 的 Release 保留自己的清单和 DMG，不覆盖、不删除；
- `master` 不保存也不托管清单，改源码、合并 PR 或回滚 `master` 都不会改变用户读到的内容。

GitHub 的 latest 是发布状态，不按语义版本挑选最大值。发布必须按版本递增进行；不要事后把旧版本补发成新的 latest。如确实需要补发旧版本维护版而不作为最新版，要明确设为非 latest。

### 3.2 App 内改动

- 通过 Swift Package Manager 引入 Sparkle 2，并嵌入 App；实现时锁定 `2.11.1` 并提交 `Package.resolved`，升级 Sparkle 需要单独改动。
- `Info.plist` 增加：

| 键 | 值 | 作用 |
| --- | --- | --- |
| `SUFeedURL` | `https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml` | 最新正式 Release 中清单的固定地址 |
| `SUPublicEDKey` | 发布密钥对的 Ed25519 公钥 | 验证 DMG 的更新包签名 |
| `SUEnableAutomaticChecks` | `true` | 默认后台自动检查，不额外询问是否允许检查 |
| `SUAutomaticallyUpdate` | `false` | 默认只提示，不自动安装 |

  `SUScheduledCheckInterval` 不覆盖，沿用 Sparkle 默认的 86400 秒。

- 应用菜单增加「检查更新…」；「诊断与关于」页显示当前版本并提供「检查更新…」按钮。两者调用 Sparkle 的标准检查入口，界面和安装进度由 Sparkle 提供。
- 关于页、诊断导出等处的版本号改读 `Bundle.main` 的 `CFBundleShortVersionString`，不再写死。
- 不新增自定义更新设置页。跳过此版本、稍后提醒、自动下载等选择由 Sparkle 自己的界面和偏好管理。
- 更新安装前仍走现有的正常退出路径。若 Sparkle 的退出请求不能等待现有清理完成，必须在 App 的更新委托里先完成清理并正常退出，不能绕过已有生命周期去强制结束旧进程。

### 3.3 版本号规则

Sparkle 比较的是 `CFBundleVersion`，不是 `CFBundleShortVersionString`。从首个带 Sparkle 的版本开始，一次正式发布只维护一个 `X.Y.Z`：

| 位置 | 值 |
| --- | --- |
| Git tag | `vX.Y.Z`，如 `v0.3.0` |
| `CFBundleShortVersionString` | `X.Y.Z` |
| `CFBundleVersion` | `X.Y.Z`，与展示版本相同且每版递增 |
| DMG 文件名 | `TuringDeskPet-X.Y.Z-arm64.dmg`，沿用现有生成规则 |

`vX.Y.Z` 只接受正式的纯数字语义版本。CI 在构建前校验 tag、两个 Info.plist 字段和版本格式全部一致，不一致直接失败，不进入发布步骤。

首个带 Sparkle 的版本升到尚未发布过的版本号（建议 `0.3.0`），不复用 `0.2.1` 或已存在的 tag。它需要用户从 GitHub 手动安装一次；以后例如 `0.3.0 → 0.4.0` 才由自动更新处理。

## 4. 发布链路

### 4.1 一次性准备

1. 用官方 `generate_keys` 生成 Sparkle Ed25519 密钥对。公钥写入 `Info.plist`；私钥导出后存入 GitHub `release` Environment 的 Secret（如 `SPARKLE_ED_PRIVATE_KEY`），并存一份离线备份。私钥不提交、不进日志、不进构建产物、不写进 DMG。
2. 给 `release` Environment 设置部署标签规则，只允许正式发布标签使用。发布工作流由 tag 推送触发，不提供 `workflow_dispatch`；版本格式与版本一致性校验在进入该 Environment 之前完成，失败就不启动需要私钥的发布作业。
3. 私钥只由创建草稿、上传并核对产物、正式发布这一个作业使用；构建作业不读取私钥。普通 `master` 构建拿不到 Environment Secret，不能签出 App 接受的新清单。
4. 创建发布 tag 的权限等同发布权限。单人仓库无需额外拆权限；多人协作时用仓库标签规则限制谁能创建发布 tag。GitHub Environment 的管理员可以修改或绕过规则，这属于仓库所有者权限，不是普通提交能做到的。
5. 把 Sparkle 的许可证文本和必要声明加入现有的随包依赖清单与 `audit` 检查。许可证取自锁定版本，不手工改摘要。

### 4.2 每次正式发布

全部步骤在推送新 tag 后自动完成，无人工步骤：

1. 推送 `vX.Y.Z` tag，触发发布工作流。tag 格式或版本字段不一致时直接失败，不创建 Release。
2. 构建作业编译嵌入 Sparkle 的 Release App，签名、审计并生成 DMG，把 DMG 作为本次作业的构建产物交给发布作业。发布作业在 `release` Environment 中运行。
3. 发布作业以该 tag 的 GitHub Release 资产地址为下载地址前缀，用 `generate_appcast` 从本次 DMG 生成 `appcast.xml`，只用本次作业临时取得的私钥签名。不把私钥写入工作区产物、命令行日志或 Release。
4. 为当前 tag 创建**草稿 Release**，上传 DMG 和 `appcast.xml`。草稿中的文件此时还没有公开下载地址，最新清单也不指向它。
5. 核对草稿中同时存在 DMG 和 `appcast.xml`；核对清单的版本、DMG 下载地址、文件大小和更新包签名与本 tag 及上传的 DMG 一致。任一项失败就停止，不发布草稿。
6. 核对通过后，用一次发布操作把草稿变成正式 Release，并设它为 latest。此时固定地址开始返回本次 `appcast.xml`。这一步之后不再往该 Release 上传或覆盖文件。
7. 同一 tag 已有正式 Release 时流程失败，不覆盖旧资产。重试只允许继续处理同一 tag 尚未发布的草稿，而且仍要重新核对两份资产后才发布。

顺序要求：**先把 DMG 和清单一起放进草稿，再正式发布**。不存在「Release 已公开、清单稍后才上传」的阶段，也不能先更新清单、后补 DMG。

### 4.3 失败与回滚

- 构建、生成清单、上传或核对失败时，用户读到的最新清单不变；修复后重新运行该 tag 的草稿步骤，或发布更高版本。不能把不完整草稿直接公开。
- 正式发布之后才发现坏版本时，不移动或重打 tag，不覆盖已公开 Release 里的资产。立即发布更高的修正版本；已经装上的用户需手动重装旧版或等修正版。
- 更新包下载失败、签名不匹配、版本低于当前版本或安装条件不满足时，Sparkle 不替换 App 并显示错误；后台检查失败不弹窗、不打断任务。
- 新 tag 发布时，GitHub 会在发布动作处把 latest 切到本 Release；清单在上传前已核对，因此更新客户端要么读到上一份完整清单，要么读到新一份完整清单。

## 5. 打包与安全要求

### 5.1 Sparkle、Hardened Runtime 与 ad hoc 签名

Sparkle 使用 Ed25519 签名确认更新包来源。当前 App 是 ad hoc 签名，macOS 代码签名不能证明「新旧 App 来自同一开发者」，因此更新包签名是主要校验；不能因为框架提示签名通过就跳过实机替换测试。

实施第一阶段先验证这一点：把锁定版本的 Sparkle 嵌入当前签名的 App，生成两个测试版本，在测试 App 上走一遍完整替换。重点确认：

- App 能加载包内 Sparkle，不会因 Hardened Runtime 或 Library Validation 被系统拒绝；
- Sparkle 能读取 `releases/latest/download/appcast.xml` 的跳转后清单，并在新 Release 正式发布后读到新版本；
- EdDSA 签名通过后，Sparkle 能替换 ad hoc 签名的旧 App 并重新打开；
- 如加载确实受限，仅为 ad hoc 构建评估最小的 `com.apple.security.cs.disable-library-validation` entitlement，并在签名审计中明确记录；不关闭 Sparkle 的签名验证，不扩大到无关进程。若这样仍不能可靠更新，就先转为 Developer ID 签名与公证，再启用自动更新，不用不安全的方案强行上线。

### 5.2 打包清单

- `packaging/release.py` 的签名顺序要覆盖 Sparkle 内的 framework、XPC 服务和其余辅助程序，按由内到外的顺序签名，再签主 App；不能只把整个 Sparkle 目录当一个普通 bundle 签名。
- 从 Sparkle 2 开始，自动更新安装器在 App 外运行。重签后的 App 必须仍保留 Sparkle 要求的目录结构和可执行权限，不能因为压缩或复制丢符号链接、改路径。
- `audit` 要识别 Sparkle 带来的新增 Mach-O 二进制和嵌套 bundle，继续检查 arm64、包内依赖、严格签名和必要的许可证；审计记录不应把 Sparkle 的辅助程序漏掉。
- 关键边界不变：不把 `pet-core`、登录项、DSH 配置、Codex hooks、`config.toml` 或用户数据打包或覆盖进更新包。
- 发布流程只生成和上传 DMG、清单，不把私钥、临时下载的旧 Release 或本地缓存放进 Release 资产。

### 5.3 更新期间的用户数据

更新只替换 `/Applications/Turing 桌宠.app`。以下位置不由 Sparkle 或我们新增的脚本改动：

- 用户配置、素材和天气快照在 `~/Library/Application Support/turing-desk-pet/` 及缓存目录；
- 登录项由系统 `SMAppService.mainApp` 维护；
- `~/.codex/hooks.json` 和 `~/.codex/config.toml` 不变；Codex 的 `pet-hook` 路径仍在 App 包内，更新后只需确认事件照常到达；
- DSH 宿主里的插件副本不会随 App 更新；新版插件需要用户按 DSH 官方流程重新安装。更新说明不能暗示 App 升级会同步插件。

### 5.4 信任与备份

- 私钥丢失后，已安装的 ad hoc 版本无法验证后续更新包，只能手动安装新版；离线备份是必需项，不是可选项。
- 不要用同一把 Ed25519 密钥做其他用途。不要把私钥放在仓库、普通构建缓存、诊断导出或 GitHub 日志里。
- 拿到仓库写权限或能修改发布工作流，不等于能签名合法的新清单；私钥受 tag 和 Environment 限制。但能创建发布 tag 的人可以触发合法发布，所以标签创建权限需要按发布权限管理。
- 更新检查只向 GitHub 请求清单和更新包，不上传配置、天气、任务、会话或屏幕内容。联网失败时应用照常运行。

## 6. 验证计划

| 层次 | 做法 | 通过标准 |
| --- | --- | --- |
| 版本与配置 | CI 检查；读取最终 App 的 `Info.plist` | tag、`CFBundleShortVersionString`、`CFBundleVersion` 一致；`SUFeedURL` 是固定的 Release latest 资产地址，`SUPublicEDKey` 与发布密钥匹配 |
| 打包 | 构建并运行 `audit`，检查嵌套组件和许可证 | Sparkle 全部组件被正确签名、权限和符号链接完整；arm64 与依赖检查通过；许可文本存在；Release 资产不含私钥 |
| 清单 | 用临时目录放 DMG，运行 `generate_appcast`，核对产物 | 版本、同一 tag 的下载 URL、文件大小、Ed25519 签名与 DMG 一致；只列当前正式版；改一个字节的 DMG 或错误签名不能通过校验 |
| 草稿与正式发布 | 在测试仓库或用户明确允许的测试版本上走完整工作流，并在各阶段从外部访问固定地址 | 草稿未公开时普通用户读不到，固定地址仍返回上一份清单；缺 DMG、缺清单或核对失败时不发布草稿；正式发布后固定地址下载到本次清单和 DMG；旧 Release 资产不变 |
| 权限边界 | 检查工作流触发、Environment 标签规则和 Secret 使用范围；在 `master` 分支尝试手动运行发布路径 | 只有发布 tag 的校验通过后才能进入 `release` Environment 并取得私钥；`master`、普通分支、错误格式 tag 和 PR 不能签名或发布清单；工作流没有 `workflow_dispatch` 发布入口 |
| 手动更新 | 在测试 App 上安装 0.3.0，发布 0.3.1，点「检查更新…」并安装 | 出现 Sparkle 标准窗口；确认后下载、校验、替换并重新打开；版本显示为 0.3.1 |
| 自动检查 | 保持同一组版本，不点手动检查 | 应用按 Sparkle 调度在后台发现新版本并提示；应用空闲或工作时不阻塞核心与屏幕刷新 |
| 生命周期 | 更新时观察核心、屏幕和进程 | 旧 App 与核心正常退出、先关屏并释放 USB；替换后只有一个 App 和一个核心；屏幕恢复，用户配置、素材、登录项仍正常 |
| 宿主接入 | 更新后分别触发 DSH 和 Codex 的显示状态 | 原 hooks 和 DSH 安装配置未变；Codex hook 仍能发送事件；DSH 插件是否需要重装与本文 5.3 一致 |
| 失败路径 | 断开网络、改坏 DMG、使用未授权私钥、取消下载或管理员授权；补发旧版本 Release 时检查 latest | 应用不被替换，旧版本仍能启动；后台失败不弹提示、不影响桌宠；手动检查失败有可见反馈；用户数据不被清除；旧版本不会误成为更新源 |
| 原样发行环境 | 在普通网络下的干净测试用户或测试机，用未带开发者工具的账户操作 | 更新不依赖仓库、Python、Homebrew 或构建证书；GitHub 的 latest 地址和 DMG 在目标网络确实可访问；ad hoc 更新后无额外 Gatekeeper 阻止 |

测试新版本时使用独立的 macOS 测试用户或测试机，不覆盖当前正在使用的 App、核心和宿主配置。为验证实际更新而打 tag、创建或发布 Release、写入 GitHub Environment Secret，需要用户当次明确允许。

## 7. 实施顺序

每个阶段结束先汇报结果并停下确认，不自动进入下一阶段，不自动打 tag。

1. **签名与加载预演**：锁定 Sparkle 版本，完成最小嵌入和两个测试版本的替换验证，确定 ad hoc 是否需要上述最小 entitlement。若不可行，停下先决定 Developer ID 路线。
2. **应用与打包接入**：生成并备份密钥，配置 `release` Environment 的 Secret 和标签规则；修改 Info.plist、关于版本读取、菜单与「诊断与关于」页入口；更新签名、审计和许可证打包。完成本地构建和手动检查界面验证。
3. **自动化发布链路**：修改版本规则和发布工作流，推 tag 自动完成草稿 Release、上传 DMG 与清单、核对、正式发布为 latest；在目标网络验证 Sparkle 读取跳转后的清单。首个带 Sparkle 的版本由用户手动安装。
4. **完整更新验收**：从该版本升级到下一个版本，完成自动/手动检查、替换、重启、生命周期、数据保留、权限边界和失败场景验收。

### 7.1 本机实施记录（2026-12-24）

- **应用接入**：Xcode 工程通过 Swift Package 锁定 Sparkle `2.11.1`（`revision 7653e0fd5fedeac1951de8059ca891396f8b808c`），Release 构建嵌入完整 `Sparkle.framework`，开启 Hardened Runtime，并仅为当前 ad hoc 发行方式加入 `com.apple.security.cs.disable-library-validation`。`Updates.swift` 集中校验固定清单地址、32 字节 Ed25519 公钥、自动检查配置，再启动 `SPUStandardUpdaterController`；`TuringDeskPetApp.swift` 在启动时接入并连接菜单「检查更新…」，「诊断与关于」页面也增加同一入口，关于窗口和诊断中的版本改为读取 Bundle（当前 `0.3.0`），不再写死旧版本。
- **打包审计**：`packaging/build.py` 改为生成 Xcode Release App 并带走完整 Sparkle、内嵌核心与许可；`packaging/release.py` 递归签名 Sparkle 的 App/XPC/Updater 等嵌套组件、检查 Mach-O 架构与依赖、核对捆绑许可并生成 DMG。新增 `packaging/publish.py` 完成版本/tag 校验、Ed25519 清单生成与核对、草稿上传回读和正式发布；`.github/workflows/release.yml` 分为无密钥的构建 job 与受 `release` Environment 保护的发布 job。
- **生产密钥配置**：已生成独立 Ed25519 生产密钥对，公钥写入 `macos/TuringDeskPet/Info.plist` 的 `SUPublicEDKey`，私钥经标准输入写入 GitHub `release` Environment 的 `SPARKLE_ED_PRIVATE_KEY` Secret，并留有仅当前用户可读的离线备份；私钥不进入仓库、构建产物或日志，本记录不保存密钥内容。该 Environment 的部署策略限制为仅 `v*` 类型的标签；`packaging/publish.py appcast` 会在签名前校验私钥与仓库公钥匹配。已用官方 Sparkle `sign_update` 交叉验证公私钥匹配。
- **本机预演与测试**：`build/sparkle-preflight/` 使用独立测试密钥本地走通 0.3.0 → 0.3.1 的更新下载、Ed25519 验签、替换和重新打开；`build/publish-smoke/final-appcast.xml` 由最终发布脚本对隔离测试 App/测试密钥生成并通过核对。Python 全量 `463 passed`（含打包审计、发布脚本和权限/篡改拒绝用例）；`npm --prefix dsh-plugin test` 21 项通过；`macos/Tests/run.py` 全套通过。这些本机 ad hoc 与测试密钥的验证不代表完整更新验收已完成。
- **v0.3.0 正式发布与核对**：用户明确授权后，将 `v0.3.0` 打到 `f0b5ed8` 并推送 tag。发布工作流 `51497392215` 第一次因 GitHub 托管 macOS arm64 runner 容量不足，排队 15 分钟未分配到执行机而取消；重跑的第 2 次尝试中 `build` 成功，`publish` 上传 DMG 与 appcast 草稿后，旧脚本的 `_release_by_tag` 通过 `/releases/tags/{tag}` 查询草稿得到 404（该接口不返回草稿），检查因此失败。修复提交 `f173e92` 改为从分页 Release 列表定位草稿并补单测；随后用修复后脚本对同一草稿回读、核对并正式发布，沿用 CI 构建和签名好的资产。
- **正式产物核对（2026-12-24）**：Release `v0.3.0`（`https://github.com/zwh8800/turing-desk-pet/releases/tag/v0.3.0`）已公开并设为 latest，不是草稿或预发布；附件为 `TuringDeskPet-0.3.0-arm64.dmg`（23,880,183 字节，SHA-256 `240e30489198d79cbf89659b320ab8220f40ae461ca438c606ce7764febc013d`）与 `appcast.xml`（901 字节，SHA-256 `63de7eae3c1fbdb1e91c056394324c4dd5f15f02157e3cb482a9423f1a0698ed`）。固定地址 `https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml` 返回 200，清单只列 0.3.0 且 DMG URL、长度和 Ed25519 签名均通过正式公钥校验；从正式释放下载的 DMG 重新下载后哈希一致，挂载后的 App 版本与固定清单地址正确、自动检查开、自动安装关、内嵌 arm64 Sparkle 2.11.1 及所需 rpaths，`codesign --verify --deep --strict` 通过且为 ad hoc + Hardened Runtime（未做 Developer ID 签名或公证）。`v0.3.0` 标签本身仍指向修复前的 `f0b5ed8`，不移动已发布 tag；后续 tag 使用修复后的脚本。
- **v0.3.1 发布与核对（2026-12-25）**：用户要求发新版后，将图标提交 `0467297` 与版本号提交 `7986327` 推到 `master`，打附注标签 `v0.3.1` 并推送（指向 `7986327`；`CFBundleShortVersionString` 与 `CFBundleVersion` 均为 `0.3.1`）。工作流 `51622079573` 的前 5 次尝试（首次触发及 4 次重跑）都因 GitHub 托管 macOS 26 arm64 runner 未在 15 分钟内分配、任务被取消；第 6 次尝试分配到 runner，`build` 与 `publish` 均成功。Release `v0.3.1` 于 2026-12-24T17:42:26Z 正式公开并设为 latest，非草稿且非预发布；附件为 `TuringDeskPet-0.3.1-arm64.dmg`（25,031,499 字节，SHA-256 `68f86955411ce03abe44abc06915137c30bdfb88aca09ef9044e2c1e2f5008fe`）与 `appcast.xml`（901 字节，SHA-256 `1590ae89897dc24bc59a3d361cc10666c1447f8c4cc997ec42411265ed853bb2`）。下载的附件与 Release 摘要一致，固定 latest 地址返回的清单与 Release 附件逐字节一致，清单版本、DMG 地址、大小及 Ed25519 签名均通过生产公钥校验；只读挂载正式 DMG 后，App 的版本为 0.3.1、内嵌 icns 与仓库 C「版画橘猫」图标哈希一致、`codesign --verify --deep --strict` 通过且 flags 为 `adhoc,runtime`、仅 arm64，并带有 Sparkle 2.11.1、`pet-core`、`dsh-plugin`、`hook` 与许可清单。该标签未移动，正式资产未被改写。
- **v0.3.2 发布与核对（2026-12-25）**：用户要求为 DMG 安装界面增加底图并发布新版后，将 DMG 布局提交 `c0f82da` 与版本号提交 `5d4c79a` 推到 `master`，打附注标签 `v0.3.2` 并推送（指向 `5d4c79a`；`CFBundleShortVersionString` 与 `CFBundleVersion` 均为 `0.3.2`）。工作流 `51783037374` 的 `build` 与 `publish` 均成功。Release `v0.3.2` 于 2026-12-25T12:20:17Z 正式公开并设为 latest，非草稿且非预发布；附件为 `TuringDeskPet-0.3.2-arm64.dmg`（25,896,414 字节，SHA-256 `6faeb5b28187efcc4300ab5d104696939dc395f761b061d30709d654b5c97744`）与 `appcast.xml`（901 字节，SHA-256 `8e0bb8650d2169aace6a3e6cc24e18ff2af58e725b38b43cc01b1e995e5be32c`）。下载的附件与 Release 摘要一致，固定 latest 地址返回的清单与 Release 附件逐字节一致，清单版本、DMG 地址、大小及 Ed25519 签名均通过生产公钥校验；只读挂载正式 DMG 后，App 的版本为 0.3.2、内嵌 icns 与正式 0.3.1 的 C「版画橘猫」图标哈希一致（`597c98ff5170896b8e472ff96e28177a177fa7b476e18acde7671585eac61156`，不同于 0.3.0 的旧图标）、`codesign --verify --deep --strict` 通过且 flags 为 `adhoc,runtime`、仅 arm64。卷内 `.background.tiff` 与仓库文件逐字节一致（660×440 与 1320×880 两页），`.DS_Store` 的窗口 660×440、128 pt 图标、13 pt 标签、App `(180,214)` 与 Applications `(480,214)` 布局及背景别名均核对通过，Applications 链接指向 `/Applications`。该标签未移动，正式资产未被改写。
- **v0.3.3 发布与核对（2026-12-25）**：空闲画面显示最近完成的任务功能提交 `e1c9eaf` 与版本号提交 `ebdeb79` 已推至 `master`，附注标签 `v0.3.3` 指向 `ebdeb79`（`CFBundleShortVersionString` 与 `CFBundleVersion` 均为 `0.3.3`）。工作流 `51796183139` 的 `build` 与 `publish` 均成功。Release `v0.3.3` 于 2026-12-25T14:13:23Z 正式公开并设为 latest，非草稿且非预发布；附件为 `TuringDeskPet-0.3.3-arm64.dmg`（25,893,615 字节，SHA-256 `b4bb59769b6da9322019e34256a29bdf3c99853c5656e87c5dde40a2a6c2ae16`）与 `appcast.xml`（901 字节，SHA-256 `5f391757096bb8cdd4cc12865f304ec3181e525abc3af091bd2abb20c36ad79c`）。下载的附件与 Release 摘要一致，固定 latest 地址返回的清单与 Release 附件摘要一致，清单版本、DMG 地址、大小及 Ed25519 签名均通过生产公钥校验；只读挂载正式 DMG 后，App 的版本为 0.3.3、`SUFeedURL` 指向固定清单地址、自动检查开且自动安装关、内嵌 icns 与仓库一致（`597c98ff5170896b8e472ff96e28177a177fa7b476e18acde7671585eac61156`）、`codesign --verify --deep --strict` 通过且 flags 为 `adhoc,runtime`、仅 arm64，并带有 Sparkle 2.11.1、`pet-core`、`dsh-plugin`、`hook` 与许可清单；卷内 `.background.tiff` 与仓库文件一致（SHA-256 `550cdcf5d5f93bc01d5be3bd08e3e01d148d003b4a742b7ed91b01436bda1b70`），Applications 链接指向 `/Applications`。该标签未移动，正式资产未被改写。
- **v0.3.4 发布与核对（2027-01-02）**：Codex 审批缓冲功能提交 `a35de8d` 与版本号提交 `9f5ccfa` 已推至 `master`，附注标签 `v0.3.4` 指向 `9f5ccfa`（`CFBundleShortVersionString` 与 `CFBundleVersion` 均为 `0.3.4`）。工作流 `53161920171` 的 `build` 与 `publish` 均成功。Release `v0.3.4` 于 2027-01-01T16:02:57Z 正式公开并设为 latest，非草稿且非预发布；附件为 `TuringDeskPet-0.3.4-arm64.dmg`（25,893,265 字节，SHA-256 `bb2e6213ba9ad50bcd1aa2df3f0d4621c360efe3a6d6022faccde6f9d72918a0`）与 `appcast.xml`（901 字节，SHA-256 `ef9482b64bc074ae0372d7b3350ab060e5ac37513b3ff6442557bbcbd132911b`）。下载的附件与 Release 摘要一致，固定 latest 地址返回的清单与 Release 附件摘要一致，清单版本、DMG 地址、大小及 Ed25519 签名均通过生产公钥校验；只读挂载正式 DMG 后，App 的版本为 0.3.4、`SUFeedURL` 指向固定清单地址、自动检查开且自动安装关、内嵌 icns 与仓库一致（`597c98ff5170896b8e472ff96e28177a177fa7b476e18acde7671585eac61156`）、`codesign --verify --deep --strict` 通过且 flags 为 `adhoc,runtime`、仅 arm64，并带有 Sparkle 2.11.1、`pet-core`、`dsh-plugin`、`hook` 与许可清单；卷内 `.background.tiff` 与仓库文件一致（SHA-256 `550cdcf5d5f93bc01d5be3bd08e3e01d148d003b4a742b7ed91b01436bda1b70`），Applications 链接指向 `/Applications`。该标签未移动，正式资产未被改写。
- **待验收**：在正式 App 上人工点验菜单与「诊断与关于」页的手动检查入口、错误提示；从 v0.3.0 升级到下一个正式版，核对更新请求、下载验签、替换重启、核心关屏清理、用户数据和宿主接入保留，以及断网、损坏包、错私钥、取消等失败路径与权限边界。v0.2.1 及更早版本不含 Sparkle，首次安装 v0.3.0 仍需手动。

## 8. 参考

- [Sparkle 项目](https://github.com/sparkle-project/Sparkle)与[发布更新文档](https://sparkle-project.org/documentation/publishing/)
- [Sparkle 配置项](https://sparkle-project.org/documentation/customization/)
- [Sparkle 第 2.x 版许可证](https://github.com/sparkle-project/Sparkle/blob/2.x/LICENSE)
- [GitHub 最新 Release 固定链接](https://docs.github.com/en/repositories/releasing-projects-on-github/linking-to-releases)
- [GitHub Environment 的部署分支和标签限制](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [现有发布工作流](../.github/workflows/release.yml)、[现有打包脚本](../packaging/release.py)、[现有应用 Info.plist](../macos/TuringDeskPet/Info.plist)
