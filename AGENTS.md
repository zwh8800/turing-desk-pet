# AGENTS.md

## 项目是什么

- macOS 上的 AI 桌宠：把 DSH / Codex 的任务状态显示到一块 480×320 的 Turing 3.5" USB 屏上。
- 事件通过各宿主自己的扩展点接入：DSH Host 插件 + Codex 用户级 hooks。
- 这是独立仓库。只参考 `turing-smart-screen-python/simple-turing-3.5/main.py` 的驱动经验，不把它作为运行依赖（那是本机自用的极简脚本，保持不动）。

## 先读文档

- `docs/technical-design.md`：目标、范围、事件协议、状态机、屏幕策略、限制、实施顺序。动代码前先读。
- `docs/architecture.svg`：组件与数据流；`docs/ui-layout.svg`：屏幕布局草图。

## 当前阶段（2026-12-24）

阶段一（`petd` + 屏幕）、阶段二（DSH Host 插件）与阶段四（LaunchAgent）已确认。阶段三（Codex hooks）已实现、单测通过并合并写入 `~/.codex/hooks.json`，待用户在 Codex 审核信任后做交互式 CLI/桌面验收。阶段五（现实日期时间与天气）已实现：顶栏为确认过的方案 A，`petd` 的后台线程刷新天气缓存，主循环读本机时钟与缓存；`launchd/` 用一个无 Dock 图标的 `.app` 包装器（`Turing 桌宠.app`）让登录项显示直观中文名，本机使用用户提供的 `~/Downloads/abg.zip`（第三方素材不入库），待用户确认。阶段六（锁屏与主屏休眠自动开关副屏）已实现：`petd` 每秒检查当前图形会话是否锁屏及主屏是否休眠，锁屏或休眠时发送 `ScreenOff` 并释放 USB，解锁且亮屏后重新初始化并整屏恢复；单测与注入状态的真实 USB 测试通过，待真实锁屏/解锁验收。

自动更新（原生 App 内 Sparkle 2，详见 `docs/auto-update-plan.md`）已实现：Info.plist 配置固定 GitHub Release 清单与生产 Ed25519 公钥，`Updates.swift` 按 24 小时周期与手动入口检查，更新安装必须由用户确认；关于/诊断页版本从 Bundle 读取。打包脚本签名并嵌入 Sparkle、生成并校验 appcast，tag workflow 构建草稿 Release 后核对再发布。生产密钥已生成并离线备份，私钥保存在仅允许 `v*` tag 部署的 GitHub `release` Environment Secret。本机已用测试密钥跑通 ad hoc + Hardened Runtime 的 Sparkle 替换和发布脚本单测；v0.3.0、v0.3.1、v0.3.2、v0.3.3 与 v0.3.4 已正式发布并核对 live 清单、Ed25519 签名与 DMG。首个版本仍需手动安装，后续版本的完整应用内更新验收记录见方案文档。

## 不变量

- **只观察，不改变宿主行为**：
  - DSH 的 waterfall 监听器必须调用且只调用一次 `next()`，按原样返回 outcome、按原样抛出错误；不能认领或修改审批结果。
  - Codex hook 一律 exit 0 且 stdout 为空（`Stop` / `Interrupt` / `SubagentStop` 的 exit 0 输出必须是 JSON，只有空输出才算不干扰）；不输出 decision。
  - 所有 adapter 的序列化、连接、超时失败都只能影响自己，不能影响宿主。
- **屏幕只有一个写者**：只有 `petd` 打开 USB 屏。整屏刷新约 2–3 秒；只有场景不变时才按 1 fps 刷桌宠局部矩形，场景或文案变化必须整屏重绘。顶栏日期时间/天气变化只按整分钟或缓存变化触发整屏，禁止按秒、按 token 更新或更高频动画。写屏期间把新事件攒起来，下一帧只发最新画面。主屏锁屏或休眠时副屏关闭，解锁且亮屏后才重新打开。
- **屏幕 quirks**（来自 simple-turing-3.5 实机验证，不要「顺手修正」）：VID:PID `1a86:5722`，interface 1，bulk OUT `0x03`，IN `0x82`；初始化顺序为 HELLO → ScreenOn → 亮度 → 11 字节方向命令（`buf[6] = 103`，反向横屏）；不要在横屏后 Clear，不要发 Reset；每条命令独立 USB transfer，命令与像素数据间隔 10 ms，像素按 4096 字节分块。
- **亮度与素材**：默认亮度 100%，`-b/--brightness 0-100` 可配；`--pet PATH` 只读本地 Petdex v1/v2 网格或 v3 atlas（目录、`pet.json` 或 zip）。zip 先校验成员路径再解压到临时目录读取并清理；素材路径不得出目录、不联网下载，第三方美术不提交仓库。有动画时只在桌宠矩形内按 1 fps 循环各状态的帧序列，单帧素材保持静止，缺失状态整组回退 `idle`。
- **本地隐私**：`petd` 只监听 Unix socket（权限 0600）；DSH/Codex 事件、任务/会话/屏幕内容不发网络。`petd` 唯一联网的是后台天气线程：向 `myip.ipip.net` 取公网归属城市、向 Open-Meteo 查城市坐标和当前天气（超时 5 秒，不发送宿主数据），原子写 0600 `weather.json`（TTL 2 小时，只含展示字段，不存 IP/坐标）；主循环只读缓存，缺失/过期/损坏显示 `unknown` 图标与「天气 --」，天气失败不影响桌宠。原生 App 另会通过 Sparkle 读取本仓库 GitHub Release 的更新清单，仅在用户确认安装后下载 DMG；不发送宿主数据。不把 prompt、工具参数、模型输出写日志，只保留显示状态所需的短文本。
- **更新边界**：更新清单固定为 `https://github.com/zwh8800/turing-desk-pet/releases/latest/download/appcast.xml`，自动检查开启但 `SUAutomaticallyUpdate=false`，安装必须经用户确认；不增加独立更新服务器、更新设置页或静默安装。生产 Ed25519 私钥只存 GitHub `release` Environment Secret 并离线备份，不进仓库、草稿资产、构建日志或命令行；正式 Release 的资产一经发布不改写，补发版本不得把旧版本误设为 latest。真实打 tag、写 Secret、创建或发布 Release 必须取得用户当次明确授权。
- **不碰已有配置**：不能覆盖 `~/.codex/config.toml` 的 `notify`（被 Computer Use 占用）；不能改 DSH 安装目录或手改 DSH profile；DSH 插件通过官方插件安装流程；Codex hooks 写 `~/.codex/hooks.json`，且需要用户在 Codex 里审核信任；LaunchAgent 安装器只操作 `com.turing-desk-pet.daemon` 和对应 plist，不改旧的 `com.turing.screen.off` 或其他 LaunchAgent。
- **不做过度抽象**：没有配置界面、插件系统、多屏幕/多平台支持；先跑通「macOS + DSH + Codex + 这块屏」。

## 目录

- `pet/`：daemon（socket、状态机、调度、渲染）、屏幕驱动、Petdex 素材加载（`pets.py`）
- `dsh-plugin/`：DSH Host 插件包
- `codex-hooks/`：Codex hook 适配入口
- `macos/`：原生菜单栏应用、Sparkle 自动更新、原生测试与 Codex hook 适配器
- `packaging/`：核心打包、App/DMG 签名审计、更新清单生成校验与发布脚本
- `launchd/`：LaunchAgent 安装、卸载脚本与 `Turing 桌宠.app` 后台包装器
- `assets/`：桌宠素材
- `docs/`：方案与图（架构变化时同步改文档和 SVG）
- `previews/`：内置橘猫的五态离线预览
- `tests/`：单测和事件 fixtures

## 约定

- 文档、注释、界面文案用中文；代码标识符用英文。
- 事件协议改动必须升 `v` 并更新 `docs/technical-design.md`；daemon 安静忽略未知版本/事件。
- 状态与优先级只在一处实现（`pet` 的状态模型和展示策略）；adapter 只做翻译。
- 时间相关逻辑注入 clock（含顶栏墙上时钟与天气缓存 TTL），方便测试跨分钟、TTL 与合并渲染。
- 提交按主题拆小；不提交 `.venv`、`node_modules`、日志、本地状态。
- 实现顺序按方案：daemon + 屏幕 → DSH 插件 → Codex hooks → LaunchAgent / 安装 → 日期时间与天气 → 锁屏与主屏休眠。每完成一个阶段先停下汇报，等用户确认。

## 验证

- 无硬件时用假屏幕后端输出 PNG，跑 reducer 单测。
- 有硬件时至少手工验证：启动、空闲、工作中、等你处理（审批/提问）、完成、失败、空闲回退、断屏重连。
- DSH 的 `approval/request` 是否只在真正要问用户时出现，需要用真实会话确认（grace 只过滤「立即自动解决」的请求）。
