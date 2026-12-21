# Turing 桌宠

把一块 Turing Smart Screen 3.5"（480×320）USB 小屏变成电脑上的 AI 桌宠：DSH 和 Codex 在做什么、什么时候需要你处理、什么时候结束，都显示在桌面上。

**阶段一：`petd` + 屏幕**、**阶段二：DSH Host 插件**与**阶段四：LaunchAgent** 已确认（真实会话交互与安装验收通过）。**阶段三：Codex hooks** 已实现并写入 `~/.codex/hooks.json`，待在 Codex 审核信任后完成真实交互验收。**阶段五：现实日期时间与天气**已实现，顶栏按方案 A 显示日期、星期、本地时间与天气，由 `petd` 的后台线程随登录刷新缓存。主屏锁屏或显示休眠时副屏自动关闭，解锁/亮屏后恢复当前画面。

## 要解决的问题

AI 任务常常跑很久，人离开窗口就不知道进展。这个桌宠：

- 通过 DSH 的 Host 插件、Codex 的用户级 hooks 获取执行情况；
- 平时显示是否有任务在运行；
- 任务结束、出错时弹提示；
- 需要你批准工具调用或回答问题时一直提示，直到处理完。

## 范围

- 先支持 macOS；
- 只支持当前这块 480×320 的 Turing 3.5" 屏（USB bulk，反向横屏）；
- 只显示，不反向控制 DSH / Codex；
- DSH / Codex 事件与屏幕内容只留在本机，不经网络；唯一联网的是 `petd` 的后台天气线程（向 ipip.net 取公网归属城市、向 Open-Meteo 查天气），不发送任何任务、会话或屏幕数据。

## 文档

- [技术方案](docs/technical-design.md)
- [架构图](docs/architecture.svg)
- [界面草图](docs/ui-layout.svg)

## 目录

```text
pet/          Python 常驻服务：协议、状态机、渲染、屏幕驱动、假事件 CLI
dsh-plugin/   DSH Host 插件
codex-hooks/  Codex hook 适配入口与 hooks.json 合并安装
launchd/      LaunchAgent 安装、卸载脚本与 Turing 桌宠.app 后台包装器
assets/       桌宠素材
docs/         方案与图
tests/        单测与集成测试
previews/     五种状态的离线 PNG 预览
```

## 本地运行（阶段一）

需要 Python 3.12+、`libusb`，并插好 Turing 3.5" 屏。

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# 终端 A：启动 daemon（唯一打开屏幕的进程）
.venv/bin/python -m pet.daemon

# 终端 B：用假事件翻页（默认来源 dsh，可用 --source codex）
.venv/bin/python -m pet.fake_events working
.venv/bin/python -m pet.fake_events waiting
.venv/bin/python -m pet.fake_events done
.venv/bin/python -m pet.fake_events failed
```

- `working` / `waiting` / `done` / `failed` 都是自包含的演示场景；`done` 会先清掉同来源的演示等待请求。
- 等待状态不会自动消失；`done` / `failed` 提醒按 TTL（20 s / 30 s）回到空闲。`idle` 只清理演示会话与等待，不强制清掉已完成的提醒。
- 屏幕不可用时 daemon 仍会接收事件并在 5 s 后重试；事件与协议定义见[技术方案](docs/technical-design.md)。

### 亮度与桌宠素材

```bash
# 亮度 0–100，默认 100%
.venv/bin/python -m pet.daemon --brightness 60

# 换成本地 Petdex 素材（v1/v2 网格图、v3 atlas，目录或 zip 压缩包）
.venv/bin/python -m pet.daemon --pet ~/.codex/pets/boba
.venv/bin/python -m pet.daemon --pet ~/Downloads/abg.zip

# 查看参数说明
.venv/bin/python -m pet.daemon --help
```

- 不传 `--pet` 时使用内置橘猫。
- 支持 Petdex 旧版 8×9 / 8×11 网格和 v3 `atlas`；同场景按 1 fps 播放当前状态的帧序列（缺失状态回退 `idle` 的帧序列），单帧状态保持静止。
- 刷新策略：状态或文案变化时整屏重绘（本机实测约 1.9 秒），之后每秒只发送桌宠局部矩形（约占屏幕 18–24% 像素，实测约 0.45 秒）；不按 token 刷新，不做更高频动画。
- 工作中有 2–3 个任务同时进行时，卡片逐行显示各自的任务标题；超过 3 个才汇总显示「N 个任务进行中」。
- `--pet` 指向含 `pet.json` 和精灵图的本地目录、`pet.json` 文件或 zip 压缩包（压缩包内可直接放这两个文件，也可只套一层目录）；zip 支持 v1/v2/v3 图集，只在临时目录解压读取，拒绝绝对路径、上跳路径和网络 URL，`petd` 不下载素材。可用 [Petdex CLI](https://github.com/crafter-station/petdex) 自行安装，例如 `npx petdex install boba` 后传入 `~/.codex/pets/boba`。第三方素材不随本仓库分发，请自行确认授权。
- 素材校验失败时 `petd` 会给出中文原因并退出（返回码 1），不会带着坏素材启动。
- 弹窗/提醒 TTL 等内部常量集中在 `pet/config.py`，不做图形配置。

离线预览与测试：

```bash
.venv/bin/pytest
ls previews/   # idle / working / waiting / done / failed
```

## DSH Host 插件（阶段二）

插件把 DSH 顶层会话的轮次状态和请求等待状态发到 `petd` 的 Unix socket；不读取消息正文，不改变审批或回答结果。它只运行在 Host 端，没有前端页面。

```bash
cd dsh-plugin
npm test       # Node 内置测试运行器，无第三方依赖
```

- 包名 `dsh-turing-desk-pet`，已通过 DSH 插件安装流程以本地目录链接到 `web` profile；安装状态为 active。
- 真实会话验收已通过：普通回合、人工审批、`ask_user_question`，以及自动允许/拒绝不亮等待提示。实现细节见[技术方案](docs/technical-design.md#51-dsh-host-插件)。

## Codex hooks（阶段三）

适配器把 Codex 顶层会话的轮次状态、审批等待状态发到 `petd`；只读 stdin JSON 的白名单字段（`session_id`、`turn_id`、`cwd`、`tool_name`），不转发 prompt、工具参数、回复正文或工具输出，不改审批结果。会话标题从 `$CODEX_HOME/session_index.jsonl`（默认 `~/.codex/session_index.jsonl`）按 `session_id` 取 `thread_name`，取不到时回退工作目录名。

```bash
# 合并安装到 ~/.codex/hooks.json（保留已有 hooks）
.venv/bin/python codex-hooks/install.py install

# 移除本项目条目
.venv/bin/python codex-hooks/install.py uninstall

# 单独运行适配与安装测试；全量 254 个测试也可用 .venv/bin/pytest
.venv/bin/pytest tests/test_codex_hooks.py
```

- 2026-12-20 已安装六类事件：`UserPromptSubmit`、`PermissionRequest`、`PostToolUse`、`Stop`、`Interrupt`、`SessionEnd`；`SessionEnd` 同步（不写 `async`），其余五个 `async: true`。命令使用本仓库 `.venv/bin/python` 与 `codex-hooks/hook.py` 的绝对路径。安装器原子写回 0600 文件，不改 `~/.codex/config.toml` 的 `notify`。
- **下一步由用户在 Codex 的「设置 → Hooks」或 CLI `/hooks` 中审核并信任**；未信任时 Codex 不会运行 hooks，这是预期行为。
- 已用内置 Codex CLI 在临时 `CODEX_HOME` 做真实输入探针：`UserPromptSubmit`、`PostToolUse`、`Stop`（同步探针）、`SessionEnd` 的字段与适配器一致。注意一次性 `codex exec` 退出时会取消尚未完成的异步 `Stop`，所以按原方案除 `SessionEnd` 外保持异步时，`codex exec` 的「本轮结束」提醒可能被 `SessionEnd` 清场替代；交互式 CLI 与桌面端的结束提醒待信任后验收。还需在交互式会话验收人工审批 `PermissionRequest`、`Interrupt` 和等待提示清除时机。
- 实现与验证细节见[技术方案](docs/technical-design.md#52-codex-用户级-hooks)。

## LaunchAgent（阶段四）

```bash
# 生成/更新 plist、设置登录启动并立即加载（省略 --pet 时使用内置橘猫）
.venv/bin/python launchd/install.py install
.venv/bin/python launchd/install.py install --pet ~/Downloads/abg.zip

# 停止、取消登录启动并删除 plist（保留日志和状态目录）
.venv/bin/python launchd/install.py uninstall

# 查看状态与日志
launchctl print gui/$(id -u)/com.turing-desk-pet.daemon
tail -f ~/Library/Logs/turing-desk-pet/petd.err.log
```

- 安装器只写 `~/Library/LaunchAgents/com.turing-desk-pet.daemon.plist`，设置 `RunAtLoad` / `KeepAlive`，工作目录为本仓库，日志写到 `~/Library/Logs/turing-desk-pet/`（`petd.log` / `petd.err.log`）；不会改旧的 `com.turing.screen.off`。安装时先 `bootout` 再 `bootstrap`（旧作业释放前 `bootstrap` 可能返回 EIO，最多重试 40 次、每次间隔 0.25 秒），重复执行即可升级参数；安装前会校验素材，并拒绝覆盖 Label 不同的 plist。
- `ProgramArguments` 指向 `launchd/Turing 桌宠.app/Contents/MacOS/TuringDeskPet`：无 Dock 图标的最小后台 `.app` 包装器（`LSUIElement`，带图标与直观中文名），启动脚本 `exec` 项目 `.venv/bin/python -m pet.daemon`（带安装时的 `--pet` 参数）。系统「登录项与扩展」里显示的是 `Turing 桌宠` 和图标，而不是 `python`。
- 本机当前已安装并运行，启动参数为 `--pet ~/Downloads/abg.zip`（ABG 素材，第三方文件不入库）。LaunchAgent 运行时不要再手动启动第二个 `pet.daemon`：屏幕只有一个写者；需要手动调试时先 `uninstall` 或 `launchctl bootout`。
- 安装/卸载逻辑有临时目录和假 `launchctl` 单测；本机用 `launchctl print`、日志「屏幕已连接」、0600 socket 与 `sfltool dumpbtm` 确认运行。

## 日期时间与天气（阶段五）

顶栏自左向右是品牌、`12月21日 周一`、`01:25`（深青粗体）、细分隔线、天气线性图标与「晴 -7°」、右下来源 badge；布局为确认过的方案 A。时间取本机本地时区，跨整分钟自动整屏刷新一次（不按秒刷新）。

```bash
# 运行日期时间/天气、渲染与守护流程测试
.venv/bin/pytest tests/test_weather.py tests/test_header.py tests/test_daemon.py tests/test_render.py
```

- 天气由 `petd` 的后台线程刷新：随服务启动立即获取一次，之后每 10 分钟向 `myip.ipip.net` 取归属城市，再通过 Open-Meteo 查城市坐标与当前天气，单次请求超时 5 秒；请求不携带任何 DSH / Codex 数据。不会等待网络返回才服务事件或刷屏；失败只记去重日志、保留旧缓存，不影响桌宠。
- 缓存为 `~/Library/Application Support/turing-desk-pet/weather.json`（0600，原子写入），只含城市、天气短文案、类别、温度与获取时间，不保存公网 IP 或坐标；TTL 2 小时，缺失/过期/损坏显示 `unknown` 图标与「天气 --」。
- `petd` 主循环只读本机时钟与天气缓存；后台线程更新缓存或跨整分钟时立即唤醒一次整屏，不增加或打断 1 fps 局部动画。天气刷新只在 `petd` 内，不需要也不应再运行第二个服务。

## 锁屏与主屏休眠

- `petd` 每轮读取当前图形会话的 `CGSSessionScreenIsLocked` 和主屏 `CGDisplayIsAsleep`（最多 1 秒检查一次，不依赖系统通知）。主屏锁屏或显示休眠时发送 `ScreenOff`（108）并关闭 USB 句柄；解锁且主屏亮屏后重新打开、初始化并整屏显示最新状态。
- 锁屏期间仍接收 DSH / Codex 事件、更新状态和天气缓存，只是不写屏；启动时已锁屏或休眠不会打开副屏。状态读取失败按锁屏处理，只记去重日志，不退出 daemon。

```bash
# 运行锁屏状态、屏幕驱动与守护流程测试
.venv/bin/pytest tests/test_screen_state.py tests/test_display.py tests/test_daemon.py
```

## 状态

- [x] 技术方案
- [x] 阶段一：`petd` + 屏幕（协议、状态机、渲染、驱动、假事件 CLI、测试）
- [x] 阶段二：DSH 插件（真实会话交互验收通过）
- [ ] 阶段三：Codex hooks（已实现并安装，待信任后做交互式 CLI/桌面验收）
- [x] 阶段四：LaunchAgent 与安装（真实安装与后台显示名确认）
- [ ] 阶段五：现实日期时间与天气（已实现、测试与安装，待确认）
- [ ] 锁屏/主屏休眠自动开关副屏（已实现、单测通过，待真机验收确认）
