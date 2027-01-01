# 原生 macOS 应用收尾记录：已完成与待办

记录日期：2026-12-23。按用户要求停止继续开发和追加验收；本文供后续恢复工作使用。

## 1. 当前结论与范围

原生 `Turing 桌宠.app`、随包 Python 核心、配置窗口、素材管理、天气设置、宿主接入工具、登录项与迁移工具已有实现，本机开发包已构建并运行。**完整 A–F 目标尚未完成，不能视为正式发行版本。**

原目标保持不变：macOS 26 + Apple Silicon，SwiftUI/AppKit 原生菜单栏与系统材质，不采用 Electron/Tauri/WebView，不重写全部 Python 核心；安装后的运行不依赖仓库、用户 Python、Homebrew 或 Node。继续保持只观察宿主、唯一 USB 写者、本地隐私和可恢复迁移。

状态含义：

- **实现完成**：代码与页面已存在，不代表全部真实交互通过。
- **测试通过**：单测、打包黑盒或隔离 AppKit 专项已有证据，不能代替真实宿主或硬件。
- **人工验收通过**：用户在实际 App 或副屏上明确确认过对应操作；只覆盖所列场景。
- **待完成**：缺少实现收尾、真实验证、外部条件或授权，不能按通过处理。

完整设计和历史验收见 [macos-app-design.md](macos-app-design.md)，核心技术边界见 [technical-design.md](technical-design.md)，架构见 [macos-app-architecture.svg](macos-app-architecture.svg)。历史段落中的失败尝试和旧包信息保留；当前结论以本文和设计文档后续补充为准。

## 2. 已完成的工程与验证

| 范围 | 已完成内容 | 验证边界 |
| --- | --- | --- |
| A：原生应用与进程管理 | 原生菜单栏、无 Dock 图标、复用配置窗口、包内核心、私有 JSON Lines 管道、有限重启、正常退出及 EOF 收尾 | Xcode 构建、打包核心生命周期、独立实际 App 运行通过；多副本和跨版本冲突已用假屏验证 |
| 正常启动保护 | 检查旧 plist，异步只读查询旧 Label，仅明确缺失 113 才继续；取消、迟到结果、定义复核和一次性冲突窗口 | 隔离回归、真实只读查询、授权临时无冲突启动及用户实际冲突窗口操作通过 |
| B：核心控制与配置 | 配置校验、0600 原子保存、desired/active/displayed revision、亮度、素材、动画、暂停恢复、重连、天气刷新与独立预览 | 单测和打包核心控制通过；真实 USB 热更新、电源和拔插尚待 |
| 屏幕基础实机 | 新版正常启动、单核心、真实 USB 首帧、内置橘猫五态、退出关屏与旧服务恢复 | 用户确认空闲、工作、等待处理、完成、失败的方向与文案正常；并非全部硬件验收 |
| C：素材与天气 | 托管目录/JSON/ZIP 导入、官方 Petdex 客户端与下载、缩略图、五态预览、素材移除、自定义选城及缓存绑定 | 素材安全/网络客户端/控制专项通过；ZIP 导入和移除有实际人工确认；完整 Petdex 页面流程尚待 |
| HiDPI 预览 | Retina 请求真正 2× 的 960×640 场景 PNG，保持 480×320 逻辑点；USB 和假屏仍为 480×320 | 默认五态像素基准不变、倍率边界和原生预览按钮专项通过；用户尚未确认优化后的清晰度 |
| 天气页面专项 | 查询、在途取消、取消后重试、同名候选明确选择；短输入、参数失败、空结果和恢复；城市来源双向切换 | 使用生产视图和真实 AppKit 事件循环的隔离测试包通过；不是原样 Release 的人工或系统全局操作 |
| D：宿主工具 | 原生 PetHook、Codex 精确合并/移除、安装记录和备份、DSH 插件准备与官方安装引导、诚实的事件证据 | 隔离配置、六类合成 Codex 事件、模拟 DSH waterfall 通过；真实宿主安装/信任/回合尚待 |
| E：系统集成 | SMAppService.mainApp 登录项状态与用户动作、首次引导、旧服务备份/停用/释放等待/恢复 | 注入迁移与并发回归通过；尚未登记真实登录项，尚未验收原生迁移按钮 |
| F：开发交付 | 锁定构建依赖、随包许可、Release 工程、99 个 Mach-O 签名/依赖审计、开发 DMG、冻结天气 TLS 修复 | 本机离库副本启动和正常退出通过；非 Developer ID、公证、干净机器或发行合规验收 |

最近全量 Python 回归为 425 项通过，全量原生专项通过；DSH 的 20 项测试已在前序回归通过。不能将不同时点的测试数量合并为一次最新全量执行。

## 3. 已实现页面逐页总结

当前配置窗口有九页，支持 ⌘1–⌘9。九页切换、两种窗口尺寸及深浅色内容视图生成已有专项证据，但不等于九页的全部操作通过。

| 页面 | 已实现 | 已有验证或人工确认 | 尚未完成 |
| --- | --- | --- | --- |
| 开始使用（⌘1） | 首次引导，连接/素材/天气/宿主/登录与旧服务说明，完成或稍后配置入口 | 引导状态与窗口生命周期已有代码/专项验证；页面内容视图已生成 | 全新 HOME 的实际首次启动、完成/稍后配置、重新进入引导全流程 |
| 概览（⌘2） | 核心/屏幕/场景状态、暂停恢复、本次 Agent 事件、冲突说明和缺失素材恢复 | 用户确认真实旧服务冲突提示、关闭后重试不再弹窗、重新打开详细配置；缺失素材恢复专项通过 | 真屏暂停恢复、重试上限提示及恢复按钮的完整实际操作 |
| 屏幕（⌘3） | 0–100% 亮度、休眠跟随、动画、任务标题、提醒时长、重连 | 自身事件队列操作真实滑块和开关；连续亮度合并、revision 和坏配置禁用通过 | 真 USB 亮度/重连/动画/标题/提醒时长；实际鼠标拖动、Tab 与读屏 |
| 桌宠（⌘4） | 托管素材库、导入/使用/移除、卡片式形象与详情（显示名/简介/作者/许可/关键词）、目录可见项自动加载缩略图、五态与 HiDPI 预览 | 用户确认系统选择器 ZIP 导入和移除切回内置；官方客户端下载/取消及真实预览按钮专项通过；原生配置窗口已实际渲染内置橘猫卡片与形象（锁屏下只做渲染/OCR 检查） | 目录与 pet.json 的选择器确认、完整 Petdex 页面交互、卡片切换与 ABG 卡片的解锁后人工验收、优化后清晰度人工确认 |
| 天气（⌘5） | 天气开关、自动/自定义来源、候选查询/取消/明确选择、缓存状态与刷新 | 开关及核心 revision；查询/取消/重试/同名选择、输入与空结果边界、来源双向切换专项通过 | 原样 Release 人工全流程、真正网络失败/超时的 UI 恢复、天气在真屏的切城/刷新 |
| Agent 接入（⌘6） | DSH/Codex 检测、插件准备、hooks 安装/精确移除和手动审核说明、本次事件证据 | 本机 DSH 正确识别、配置状态内容视图、隔离安装/移除和合成事件通过 | 固定安装位置的真实宿主操作、Codex 信任、DSH 官方安装和真实审批/提问 |
| 通用（⌘7） | 系统登录项实际状态、用户登记/移除入口、跟随系统/浅色/深色、重新打开引导 | 深浅色内容视图、配置窗口复用通过；未登记真实登录项 | 实际安装后登录项开关、外部禁用、注销/登录、完整外观与引导操作 |
| 旧版迁移（⌘8） | 识别旧服务、确认迁移、私有备份、精确停用、释放等待、恢复和并发保护 | 临时定义/假 launchctl 回归；另外一次用户授权的验收工具实机切换已恢复 | 真实原生按钮迁移/恢复、失败重试、实际改动定义和备份恢复边界 |
| 诊断与关于（⌘9） | 版本、状态、数据/日志位置、白名单脱敏导出、依赖许可入口 | 诊断脱敏与许可收集专项通过；用户确认菜单“关于”可用 | 页面各按钮和实际导出文件的完整人工检查、正式发行归属与许可收尾 |

菜单栏图标源码已按用户选择换成 **B 款猫耳终端（+16% 放大）**，替换原先的 D 款像素猫脸（见第 7 节 2026-12-23 记录）；已安装并运行的 App 在下次安装前仍显示旧图标。用户确认过“重启桌宠服务”“关于 Turing 桌宠”“退出 Turing 桌宠”，并在真实冲突窗口验收中操作过“详细配置…”。亮度预设、素材切换、暂停恢复、休眠与天气刷新等菜单仍需完整实际点击验收。

### 3.1 天气来源切换的最新结论

此前反向切换失败属于测试驱动时序：看到配置变化后过早发送第二次点击，第一张原生菜单尚未结束跟踪/动作，第二次点击被旧菜单消耗。驱动增加真实 NSMenu 开始/结束/动作完成的有界等待后，自定义 → 自动 → 自定义通过，生产代码没有修改。

- 自定义 → 自动：清除旧城市，持久配置与 displayed revision 一致。
- 自动 → 自定义：实际输入控件重新出现；未选择候选前不写城市配置。
- 两次菜单各有独立的开始/结束/动作完成证据，不能只用配置变化推断点击成功。
- 本项已通过，不再列为未完成。真正网络故障/超时实验没有执行，仍待验证。

## 4. 未完成的具体工作与通过标准

以下是后续任务清单，不是在本次收尾中继续执行的授权。

### 4.1 B：真实硬件、控制与电源

需要用户再次明确授权独占副屏并临时切换旧服务；上次授权不自动延续。

- [ ] 真屏验证亮度 0/100、连续调整和重连后最新亮度；不与像素 transfer 交错，不重启核心。
- [ ] 真屏热切素材、切回内置、动画开关和缺状态回退；保留当前任务，只刷新最新画面，动画不超过 1 fps。
- [ ] 暂停期间继续收事件，恢复只显示最新状态；解锁或唤醒不能解除手动暂停。
- [ ] USB 拔出/重新插入、无屏启动、手动重连；唯一写者自动恢复，不删除活跃 socket，不产生额外核心。
- [ ] 真锁屏/解锁、主屏休眠/亮起、系统睡眠/唤醒；关屏并释放 USB，恢复时重新初始化和整屏恢复。
- [ ] 关闭休眠跟随后仍然锁屏关屏；检查手动暂停与系统电源状态组合。
- [ ] 用真实屏核对场景/文案变化整屏、同场景局部动画上限、分钟/缓存触发顶栏，以及写屏期间事件合并。
- [ ] 在真 USB 上检查异常退出、长期运行的 CPU/RSS 和电池消耗；不能沿用假屏 PNG 的资源数据。

### 4.2 C：原生界面、素材、天气与可访问性

- [ ] 用户在 Retina 屏人工比较新 2× 预览的文字和桌宠清晰度；确认五态比例与滚动显示。没有收到此次优化后的确认。
- [ ] 通过原样 App 的系统选择器分别导入目录、pet.json；取消、非法素材失败后原素材/配置不变，成功后删除原路径仍可使用托管副本。
- [ ] 完整 Petdex 页面实际浏览、搜索、可见项缩略图自动加载（3 并发、内存上限 48 张）、下载并使用、取消、错误与重试；暂存和 PNG 清理，失败不改当前桌宠。
- [ ] 用原样 Release 实际操作天气开关、来源、输入、查询、取消、候选选择和刷新；核对保存/生效/显示状态。隔离视图专项已通过，不必重复作为唯一证据。
- [ ] 制造真正网络失败和超时，检查失败提示、查询按钮恢复、再次查询可用、未明确选择不改城市；129 字符参数失败不能代替网络失败。
- [ ] 在非离线核心/真屏核对自动定位、自定义绕过 IP 查询、切城在途旧结果丢弃、关闭后不再请求、缓存过期与损坏降级。
- [ ] 全部页面与菜单实际鼠标/键盘操作：窗口关闭/重开、最小尺寸、Tab 导航、焦点和快捷键、失败/重试路径。
- [ ] 深浅色、增强对比度、减少透明度/动态、VoiceOver 读屏，尤其亮度百分比、候选城市和素材对象名称。
- [ ] 首次启动引导的完成/稍后配置/重新打开全过程，以及诊断导出、日志/数据/许可入口的实际操作。
- [x] 将需要长期保留的天气/HiDPI UI 验证方法整理为可重复的测试入口：已移入 `macos/Tests/ui/`（`weather_ui.py [edges|source]`、`hidpi_app.py launch|finish`、启动驱动与 README），2026-12-23 重跑三套天气专项通过。

本机未开启录屏与辅助功能权限。自身 AppKit 事件与内容视图 PNG 不能称为系统全局操作、完整窗口截图或 VoiceOver 通过；如需新增权限，先由用户决定。

### 4.3 D：真实 DSH/Codex 接入

前置条件：用户同意安装到稳定路径，并分别确认宿主配置操作；信任审核由用户在宿主内完成。

- [ ] DSH 通过官方插件管理器安装、重载和卸载包内插件；不手改 profile 或安装目录。
- [ ] 真实 DSH 工作/完成/失败/会话结束，以及自动审批、人工审批和提问；检查 grace 只滤掉立即解决的请求，等待状态清除及时。
- [ ] 真实 waterfall 验证 next() 恰好一次，结果/异常原样，插件失败不改变宿主审批和执行。
- [ ] 在固定 App 路径安装/升级/精确移除 Codex hooks，检查其他条目与用户后续修改保留，config.toml 的 notify 不变。
- [ ] 用户在 Codex CLI/桌面审核信任；真实任务、审批/提问、答复后继续、完成、中断和 SessionEnd 验证。
- [ ] 确认各 hook exit 0、stdout 为空、不输出 decision；Stop/等待消除语义与宿主行为无干扰。
- [ ] 检查自定义 CODEX_HOME、中文/空格路径、宿主缺失/无法读取/配置不匹配和“无事件不等于离线”的实际显示。

已有合成 hook 和模拟 DSH 事件仅证明适配链路，不证明宿主已安装、已信任或真实回合通过。

### 4.4 E：安装、登录、迁移和回滚

- [ ] 经授权安装到 /Applications/Turing 桌宠.app，检查首次启动、已有运行副本、升级、稳定宿主命令路径和用户数据保留。
- [ ] 实际打开/关闭 SMAppService.mainApp 登录项，核对系统状态；系统外部禁用后正确显示，不自动重登记。
- [ ] 真实注销/登录及系统重启启动；只有一个主 App/核心，不出现 Dock 图标或重复服务。
- [ ] 通过原生“旧版迁移”确认按钮迁移：先验证新配置/素材、备份、精确停用旧 Label，等待 socket/USB 释放，再启动新版。
- [ ] 通过原生恢复操作恢复旧定义和服务；拒绝覆盖用户后来改过的定义，保留可重试的备份与失败信息。
- [ ] 真实停用失败、释放超时、定义变化、恢复失败和重试；不能启动两个 USB 写者，不能删除他人 socket。
- [ ] 明确卸载/回滚流程：登录项由用户关闭，hooks 只移除自身，素材/用户配置是否保留由用户决定。

之前一次授权切换由验收工具执行并成功恢复，不是原生迁移按钮验收。不得操作 com.turing.screen.off 或其他 LaunchAgent。

### 4.5 F：独立运行、性能、合规与正式分发

- [ ] 干净 macOS 26 arm64 机器无仓库、Python/Homebrew/Node/开发工具时安装运行，验证核心、字体/数据、libusb、TLS 和系统 API；静态依赖审计不能代替。
- [ ] 真冷启动时间与多日真屏稳定性，记录同一核心是否重启、CPU/RSS/电池、断屏恢复与退出清理。已有 30 分钟假屏验证不代表多日通过。
- [ ] 完整依赖版本/许可/归属核对，随包显示和分发方式一致；第三方 Petdex 美术不加入代码仓库或默认再分发。
- [ ] libusb LGPL 对应源码、获取方式、用户替换/重链接权利及签名限制的交付方案；本机源码重建/替换实验不等于合规完成。
- [ ] 决定 Open-Meteo 非商业免费接口/商业使用方式、限流和数据旁归属；明确副屏不可点击时的展示方案。
- [ ] 明确 myip.ipip.net 无密钥端点的第三方分发条款和配额；接口可访问不代表有分发许可。
- [ ] 若公开分发：准备 Apple Developer/Developer ID 身份，对全部组件使用同一身份和 Hardened Runtime，公证、装订、Gatekeeper 与下载隔离验证。
- [ ] 若仅本机使用：明确仍是 ad hoc 开发包，不对外宣称已公证或可公开分发；用户确认后另行安装。
- [ ] 最终按主题审阅源码变更、测试与文档，用户要求时才提交；发布/上传/推送各自需要明确授权。

## 5. 当前开发包与证据索引

### 5.1 最新本机开发包

- 版本：0.2.0，arm64，ad hoc 开发签名。
- 路径：`build/release/turing-aigh43ed/Turing桌宠-0.2.0-arm64-开发验收.dmg`。
- 大小：21,885,120 字节。
- SHA-256：`cfb9ec419067d6da88a6e12b765aff3fca9003bf9f6cdff930b2b94b258efccc`。
- 收尾时已重新核对实际文件大小和摘要；已有 99 个 Mach-O 审计、离库实际 App 单核心/五态/正常退出证据。
- 未安装到 /Applications，未正式签名、公证或发布。

### 5.2 关键本机证据

| 事项 | 位置 | 能证明什么 |
| --- | --- | --- |
| 核心/控制/素材/天气回归 | `tests/`、`macos/Tests/`、`dsh-plugin/` | 持久测试源码；最近执行结果与边界见设计文档第 11 节 |
| 授权临时 USB 切换 | `build/live-usb-startup-result.json`、`build/live-usb-startup.log` | 真启动、单写者、退出与旧服务恢复；五态目检来自用户确认 |
| 实际冲突窗口 | `build/startup-manual-ui-result.json` | 用户实际提示/关闭后重试/恢复窗口确认 |
| ZIP 导入与移除 | `build/material-manual-ui-result.json`、`build/material-imported-screen.png`、`build/material-removed-screen.png` | 人工导入/移除与实存配置/画面；不是目录/JSON 验收 |
| HiDPI 原生按钮 | `build/native-hidpi-preview-ui.png`、`macos/Tests/SupervisorTests.swift` | 实际生产预览链路与 2×；不是用户清晰度确认 |
| 最新 DMG 实际运行 | `build/hidpi-dmg-tests.log` | 离库副本五态、480×320 假屏、退出清理 |
| 天气查询/取消/选城 | `build/weather-ui-result.json`、`build/weather-ui-artifacts/` | 隔离生产视图专项通过 |
| 天气输入/空结果/恢复 | `build/weather-edge-ui-result.json`、`build/weather-edge-ui-artifacts/` | 参数与真实空响应边界；不是网络故障 |
| 天气来源双向切换 | `build/weather-source-ui-result.json`、`build/weather-source-ui-artifacts/ui.log` | 两个独立原生菜单动作完成、配置语义和退出清理 |
| 收尾预览退出 | `build/hidpi-app-result.json` | 本次预览 App/核心正常退出、假屏关闭、socket 清理、旧 PID/受保护文件不变 |

`build/` 被 git 忽略，是本机证据，不会随提交自动交付；清理或重建前按需保留脱敏结果。不得提交第三方美术、真实配置/偏好快照或带用户路径的原始运行记录。

## 6. 收尾后的本机状态与注意事项

- 新版 HiDPI 人工检查副本已正常关闭，测试 App/核心无残留，隔离临时目录已清理。关闭不代表用户已经确认清晰度。
- 真实旧桌宠服务继续运行，收尾检查时 PID 为 58744；PID 只是当时快照，后续操作须重新查询身份。
- 收尾工具核对旧 plist、Codex hooks/config、新版核心配置、主 App 偏好及原 ZIP 的身份与启动前一致；没有切换真实 USB 或修改宿主。
- 前序系统文件选择器曾在真实 App 偏好保存面板尺寸/最近目录字段，这项已知副作用保留，不宣称整个开发期间所有文件完全不变。
- 天气专项实例已退出；失败尝试的部分临时目录保留作诊断，本次没有批量删除未知目录。
- 源码仍有未提交修改与新增文件，本次没有提交、推送、安装、登录项登记、宿主配置写入、Apple 上传或公开发布。
- 不修改 AGENTS.md、历史阶段 A 计划或无关的 qodercli 集成文档。

后续建议顺序：人工确认 HiDPI与完整 UI → 再授权真屏电源/拔插/热更新 → 固定安装路径及原生迁移 → 真实 DSH/Codex 信任与回合 → 登录/升级/干净机器 → 根据本机自用或公开分发决定签名与合规收尾。每项以实际证据为准，不因工程大部分实现而提前宣告 A–F 全部完成。

## 7. 2026-12-23 续接记录

- 交接项 4.2 最后一项已完成：被忽略 `build/` 中的天气 UI 测试入口（`run-weather-ui.py`、`weather-city-ui.swift`）与 HiDPI 预览收尾入口（`verify-hidpi-app.py`、`startup-window.swift`）移入 `macos/Tests/ui/`，改名 `weather_ui.py`、`WeatherCityUI.swift`、`hidpi_app.py`、`StartupWindow.swift`，新增共用的 `driver.py` 与 `README.md`。
- 路径改为从仓库根解析；启动驱动自动编译到 `build/ui-tests/startup-window`，结果仍写 `build/`；`hidpi_app.py` 可用 `TURING_APP` 指定其他 App。生产代码未改。
- 重跑 `weather_ui.py` 默认、`source` 通过；`edges` 首次因真实 Open-Meteo 查询临时失败（页面显示「查询失败…」，等待空候选文案失败）未通过，重跑一次通过，未改断言。
- 仍未做：人工目检 HiDPI、网络失败/超时注入、原样 Release 天气页、真 USB / 宿主 / 登录迁移 / 干净机器等其余交接项。
- 2026-12-23 补上应用图标（用户反馈 `Turing 桌宠.app` 无图标）：`macos/AppIcon/render.swift` 用 CoreGraphics 绘制 1024×1024 源图，`macos/AppIcon/build.sh` 经 sips/iconutil 生成 `macos/TuringDeskPet/AppIcon.icns`；`Info.plist` 增加 `CFBundleIconFile=AppIcon`，Xcode 工程资源 phase 登记 `AppIcon.icns`，`packaging/build.py` 的 CLT 构建同步复制 icns。
- 图标为薰衣草渐变底 + 橘猫脸（与内置橘猫同色系），不透明满幅方块：macOS 26/27 对带透明边或自绘阴影的图标会缩小并套灰色底板，`LSMinimumSystemVersion` 已是 26.0，故圆角与投影交给系统裁切。此版图标已于 2026-12-24 被 C「版画橘猫」取代，见第 8 节。
- 图标已嵌入并重建两种构建：`build/DerivedData/Build/Products/Release/Turing 桌宠.app` 与 `build/native-clt/Turing 桌宠.app` 均 `codesign --verify --strict` 通过，`Info.plist` 与 icns 在位，`NSWorkspace` 取到的图标正确。新开发包为 `build/release/turing-b9nqnxf0/Turing桌宠-0.2.0-arm64-开发验收.dmg`（23,052,206 字节，SHA-256 `a1c703d09a4bd04a7c614635e499d34b796bcaced4f777ef3aa2d4d934d8e843`），`build/verify-dmg.py` 通过；第 5 节旧包与摘要已过期，无图标的旧 DMG 目录已删除。
- 加图标后回归：`pytest` 425 passed；`dsh-plugin` 20 pass；`macos/Tests/run.py` 全套通过（exit 0）。中途两次失败发生在系统会话锁屏时（`CGSSessionScreenIsLocked=true`）：`SupervisorTests.swift:129` 等待「生成预览」点击后的「休息中」超时，但同一轮核心侧 960×640 预览生成已通过；解锁后原样重跑全部通过，未改测试与生产逻辑。
- 2026-12-23 修复旧版迁移点击「验证并迁移」无反应：离线预览核心的临时目录原为 `<系统临时目录>/turing-migration-<UUID>`，拼上 `/petd.sock` 后 112 字节，超过 macOS `sun_path` 的 104 字节上限，核心立即以 `startup_failed` 退出；界面错误文案又被放在页面底部。新增 `LegacyMigration.previewDirectory()` 用短目录 `tm-<8 位 UUID>`（超长时回退 `/tmp`），`MigrationTests` 增加路径长度断言；迁移失败时按钮下方显示失败步骤并写 `~/Library/Logs/turing-desk-pet/migration.log`。`macos/Tests/run.py` 全套通过（中途一次仍因锁屏超时，解锁后重跑通过），Release 已重装到 `/Applications`；真实旧服务的迁移结果待用户在界面确认。
- 2026-12-23 菜单栏图标改版：用户从 A–F 六款候选中选了 B「猫耳终端」，看过放大档位后确定采用 **+16% 版**（18 pt 槽位不变，图形 16.50×17.20 pt，左右留白 0.75 pt、上下 0.40 pt）。`macos/TuringDeskPet/TuringDeskPetApp.swift` 的 `PixelCatIcon` 18×13 像素猫已替换为 `TerminalCatIcon`：圆角方屏 + 猫耳造型，镂空 `>_` 提示符，`isTemplate` 模板图标随系统深浅色着色。离线预览和细节放大图在 `build/menubar-icon-proposals/`（`build/` 被忽略，不入库）；实际 App 的 `TerminalCatIcon.image` 以 360 px 渲染后与预览掩膜逐像素一致（alpha>128 差异 0）。Debug 构建通过（`-derivedDataPath build/DerivedData-iconcheck`，因当前沙箱禁止 `swift-plugin-server` 的 `sandbox-exec`，命令行附加 `OTHER_SWIFT_FLAGS='$(inherited) -disable-sandbox'`）；尚未安装或重启，运行中 App 仍显示旧图标。真实菜单栏目检、Release 重建与 `/Applications` 替换均未做。
- 2026-12-23 修复配置窗口每次启动都叠到其他应用之上：旧逻辑只在首次引导点「完成」或「稍后配置」时写 `onboardingFinished`，从引导页「选择桌宠」或直接关窗后，之后每次启动仍会被 `AppDelegate` 自动打开并 `NSApp.activate(ignoringOtherApps: true)`。现在非离线预览的设置窗口一打开即记为已展示；升级前已有应用数据目录也视为已展示，不再补弹欢迎页。`StartupTests` 增加回归（打开设置写入标记、窗口层级为普通窗口），`docs/macos-app-design.md` 同步；因本机 SwiftUIMacros 沙箱报错，`macos/Tests/run.py` 的 swiftc 增加 `-disable-sandbox`，全套测试通过（exit 0）。Release 已重建并重装到 `/Applications`，真实 App + 核心运行中，连续启动两次窗口探测均为 `windows: []`，`onboardingFinished` 为 true；真实菜单栏路径未做自动化点击验证。
- 2026-12-23 为 Petdex 目录缩略图增加磁盘缓存（用户反馈每次打开都重新请求公共服务，既慢又耗带宽）：`PetdexCatalog.loadThumbnails` 先读内存，再读 `~/Library/Caches/turing-desk-pet/petdex/thumbnails/`；未命中才走原有的临时下载 + 核心渲染。缓存键是图集 URL、`pet.json` URL 与显示倍率（1×/2×）的 SHA256，URL 自带内容版本，更新后自动失效；PNG 原子写入、目录 0700、文件 0600，失败静默回退。`PetSettingsView` 两处加载都传入 `thumbnailScale`。`MaterialTests.testCatalogThumbnailCache` 验证首次渲染一次、磁盘权限与重启后新实例直接复用且不再渲染；`python3 macos/Tests/run.py` 全套通过（exit 0）。Release 已重建并重装到 `/Applications`，真实 App + 核心运行中，启动后普通窗口探测 `normal_windows=0`；真实图形页面手动首次/二次加载未点击验收，未额外请求线上 Petdex 压测。

## 8. 2026-12-24–25 应用图标改回 C「版画橘猫」并发布 0.3.1

- 用户否掉 B 方屏及后续优化稿，决定改回第一轮候选 C 的孔版画橘猫。正式源图放在 `macos/AppIcon/riso-cat-1024.png`（1024×1024、不透明 RGB PNG，与提案原图 `build/app-icon-options/raw/C-riso-print.png` 同 SHA-256 `e7f61f30…608384b0`），奶油纸纹底、橘猫带虎斑从底边探出头；不预烘焙圆角或投影，继续交给 macOS 裁切。
- `macos/AppIcon/build.sh` 改为直接以该源图生成 `build/AppIcon-1024.png` 与 10 个 iconset 档位，再由 `iconutil` 输出 `macos/TuringDeskPet/AppIcon.icns`；`macos/AppIcon/render.swift` 已删除。新 icns 2,332,725 字节，SHA-256 `597c98ff…ac61156`；解包出的 1024 档与源图逐像素一致，最低档为 16×16。
- 用 Xcode 重建了本机 Release（`build/DerivedData/Build/Products/Release/Turing 桌宠.app`），`** BUILD SUCCEEDED **`，`codesign --verify --strict` 通过，包内 `Contents/Resources/AppIcon.icns` 与仓库新 icns 哈希一致。用 `NSWorkspace.shared.icon(forFile:)` 取重建 App 的真实系统图标渲染 512/384/256/128/64/48/32/16 px，并在深浅底核对：系统圆角、投影和奶油纸纹正常，不再出现灰色底板；预览见被忽略的 `build/icon-preview/C-icon-final-sheet.png`。
- 用户随后要求发新版：`Info.plist` 的 `CFBundleShortVersionString` / `CFBundleVersion` 与 README 当前版本升至 `0.3.1`（提交 `7986327`，在图标提交 `0467297` 之后），`master` 与附注标签 `v0.3.1` 已推送。发布工作流 `51622079573` 前 5 次尝试因 GitHub 托管 macOS 26 arm64 runner 排队超时被取消，第 6 次分配成功，`build` 与 `publish` 均通过，正式 Release `v0.3.1` 已于 2026-12-25 01:42（CST）发布并设为 latest，附件与签名核对详见 [自动更新方案](auto-update-plan.md) 第 7.1 节；tag 未移动、正式资产未改写。
- 本机未替换 `/Applications/Turing 桌宠.app`（其中仍是运行中的 0.3.0 旧图标与旧构建），未做真实应用内更新验收；工作区原有的 `launchd/Turing 桌宠.app` 删除状态保持不变。

## 9. 2026-12-25 DMG 安装界面底图并发布 0.3.2

- 用户要求像其他 App 的 DMG 一样有漂亮底图，并让 App 与 Applications 图标位置和底图呼应。新增 `packaging/dmg/make_background.py` 生成 660×440 的 1×/2× 底图（奶油纸纹、橘猫、版画墨色标题、从 App 指向 Applications 的虚线箭头与安装提示），`packaging/dmg/build_background.py` 用 `tiffutil` 合成两页 TIFF；仓库保存 `background.png`、`background.tiff` 与模拟 Finder 预览 `preview.png`。`packaging/release.py` 在可写 UDRW 镜像中写入 `.background.tiff`、`.DS_Store` 和 Applications 链接，再压缩为 UDZO 并核对；背景别名放在卷根以避开 `mac_alias` 对嵌套 APFS 目录的 32 位 CNID 限制。`ds_store` 与 `mac_alias` 固定版本并加入构建依赖，打包测试覆盖布局、别名、失败清理与产物。
- 本机用已挂载的正式 v0.3.0 App 生成临时布局验证包并在 Finder 实际打开，底图、图标与 Applications 位置显示正确；该临时包沿用 v0.3.0 App，所以图标仍是旧版，不是正式 0.3.2 的图标。用户确认无需重做 0.3.1 验证包，要求提交并发布新版。
- 提交 `c0f82da`（DMG 底图与布局）与 `5d4c79a`（版本升至 0.3.2）已推送，附注标签 `v0.3.2` 指向 `5d4c79a`。工作流 `51783037374` 的 `build` 与 `publish` 均成功，正式 Release `v0.3.2` 已发布并设为 latest；附件大小、SHA-256、Ed25519 签名、App 版本、新图标、签名与卷内布局核对见 [自动更新方案](auto-update-plan.md) 第 7.1 节。本次未替换本机 `/Applications` 中的 App，未做真实应用内更新验收；工作区原有的 `launchd/Turing 桌宠.app` 删除状态保持不变。

## 10. 2026-12-25 空闲画面显示最近完成任务并发布 0.3.3

- 用户要求提交并发布一个新版本。本次功能为 `petd` 空闲画面在桌宠右侧显示最近 3 个正常结束的任务（`completed` / `ended`）及绿色勾，含 `ended` 时标题改「最近结束」；仅内存保留，按来源和会话 ID 去重，新轮开始清除该会话旧记录，标题更新同步，提醒过期或会话关闭不清除，重启清空；`show_titles=false` 时同样隐藏。已更新 `pet/model.py`、`pet/render.py`、`pet/daemon.py` 与相关单测，以及 `README.md`、`docs/technical-design.md`、`docs/ui-layout.svg`、`previews/idle.png`。
- 功能提交 `e1c9eaf` 与版本号提交 `ebdeb79`（`Info.plist` 与 README 升至 `0.3.3`）已推送 `master`，附注标签 `v0.3.3` 指向 `ebdeb79` 并推送。本地 pytest 468 项通过；原有 `launchd/Turing 桌宠.app` 删除导致的 1 项包装器测试失败保持未提交状态。
- 发布工作流 `51796183139` 的 `build` 与 `publish` 均成功，正式 Release `v0.3.3` 已发布并设为 latest；附件大小、SHA-256、Ed25519 签名、App 版本、图标、签名与包内核对见 [自动更新方案](auto-update-plan.md) 第 7.1 节。本次未替换本机 `/Applications` 中的 App，未做真实应用内更新验收；工作区原有的 `launchd/Turing 桌宠.app` 删除状态保持不变。

## 11. 2027-01-02 Codex 审批先缓冲 10 秒并发布 0.3.4

- 用户要求再次提交并发布一个新版本。本次改动为 Codex 的 `approval` PermissionRequest 在 `pet/model.py` 中先缓冲 10 秒（`CODEX_APPROVAL_GRACE_MS = 10_000`）：缓冲期间不参与等待排序或计数，收到同轮 `turn.progress` 或轮次结束/中断即清除；到期仍存在才显示等待，标题为「审批待确认」，摘要为「请查看 Codex：<工具名>」。DSH 审批不受影响，立即显示。`next_deadline_ms` 把缓冲到期时间也作为刷新期限。已更新 `pet/model.py`、`pet/render.py`、`docs/technical-design.md` 与单测。
- 功能提交 `a35de8d` 与版本号提交 `9f5ccfa`（`Info.plist` 与 README 升至 `0.3.4`）已推送 `master`，附注标签 `v0.3.4` 指向 `9f5ccfa` 并推送。本地 pytest 470 项通过；原有 `launchd/Turing 桌宠.app` 删除导致的 1 项包装器测试失败保持未提交状态。
- 发布工作流 `53161920171` 的 `build` 与 `publish` 均成功，正式 Release `v0.3.4` 于 2027-01-01T16:02:57Z（本机 2027-01-02 00:02）发布并设为 latest；附件大小、SHA-256、Ed25519 签名、App 版本、图标、签名与包内核对见 [自动更新方案](auto-update-plan.md) 第 7.1 节。本次未替换本机 `/Applications` 中的 App，未做真实应用内更新验收；工作区原有的 `launchd/Turing 桌宠.app` 删除状态保持不变。
