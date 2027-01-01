# 技术方案：Turing 桌宠

> 状态：阶段一、阶段二与阶段四已确认；阶段三 Codex hooks 已实现、安装并完成单测，待在 Codex 信任后做真实会话验收；阶段五（现实日期时间与天气）已实现并启用，待确认；锁屏/主屏休眠自动开关副屏已实现，待真机验收确认（2026-12-21）
> 第一目标平台：macOS  
> 事件源：DSH（Host 插件）+ Codex（用户级 hooks）  
> 屏幕：Turing Smart Screen 3.5"（480×320，USB bulk，反向横屏）

下一版本的原生 macOS 菜单栏应用、配置界面与登录项迁移方案见 [macos-app-design.md](macos-app-design.md)；阶段 A 工程/离线 App 验证及菜单操作确认已完成，阶段 B 原生配置和状态通道已实现并通过专项测试，阶段 C 托管素材、Petdex 与自定义天气已实现，阶段 D 原生 hook/安全合并和 DSH 引导、阶段 E 登录项与需确认的迁移/恢复已接入，阶段 F 依赖许可、Release 构建与签名审计工具已实现，已补齐 OpenSSL/zstd/mpdecimal 随包动态库的许可收集与缺失/空文本检查，并完成本机六次启动、假屏幕资源基线和 30 分钟离线稳定性验证；开发 DMG 的离库复制和实际 App 离线验收通过；正常启动现会异步只读检查旧服务 Label，状态不明或仍加载时不启动核心，停止/退出使在途检查失效，相关原生专项与真实只读查询验证通过；原样 Release App 在系统 HOME 隔离、真实旧 Label 仍加载时也确认异步开窗、不创建核心并正常退出，真实冲突窗口也经用户操作确认提示正确、关闭后重试不弹窗、再次打开正常；另外，经用户明确授权临时切换，确认真实旧 Label 返回 113 后，原样 Release App 正常启动且不弹窗、唯一核心完成真实 USB 首帧，并正常关屏退出和恢复旧定义/服务。用户已确认本次物理五态、方向与文案正常，原桌宠画面已恢复；完整 USB/UI、真实宿主、系统登录/迁移、干净机器/长期稳定性和正式发行验收尚待完成，本文仍描述旧版实现。原生 App 的应用内自动更新（Sparkle 2、GitHub Releases 清单、打包签名/审计和发布工作流）已实现并通过本机预演与脚本测试，生产密钥、真实发布与完整更新验收见 [auto-update-plan.md](auto-update-plan.md)。

## 1. 目标与边界

### 1.1 要做什么

把一块 480×320 的 Turing 3.5" USB 小屏变成电脑上的 AI 桌宠。用户在本机运行 DSH 或 Codex，任务开始后屏幕显示宠物在工作；任务完成、出错时弹出提示；需要用户批准或回答时，屏幕停在该提示上，直到用户处理。顶栏同时显示本机日期、星期、时间和当前天气，让屏幕也是一个可日常瞥一眼的桌面时钟。

第一版只解决这一条链路：

```text
本机 DSH / Codex 的顶层会话
        ↓ 事件
        ↓ 状态
480×320 屏幕上的桌宠场景
```

不要求用户盯着终端，也不要求桌面宠物去操作 DSH / Codex。

### 1.2 第一版验收标准

1. DSH 或 Codex 的顶层会话开始一轮任务后，屏幕在几秒内显示「工作中」状态（目标 ≤ 10 秒，包含一次正在进行的刷屏）。
2. 任务结束显示完成提示；DSH 明确报错时显示失败提示；Codex 的 `Stop` 只显示「已结束」（它的 hook 不提供成功/失败）。
3. 需要用户处理时显示「等你处理」，包含来源（DSH/Codex）、会话标题（或工作目录名）和一句话说明，例如「需要你批准 · 运行 shell 命令」。等待状态不自动消失，处理完才消失。
4. 宿主的正常行为不因桌宠改变：审批结果不变、回答不变；daemon 没启动时，DSH / Codex 照常工作。
5. 所有 DSH / Codex 事件与元数据只在本机进程间传递，不联网、不向第三方发送。`petd` 唯一的网络访问来自其天气后台线程：向 `myip.ipip.net` 取公网归属城市，再向 Open-Meteo 请求城市坐标和当前天气；请求不包含任何 DSH / Codex 会话、任务或屏幕内容。原生 App 的应用内更新另会读取本仓库 GitHub Releases 的清单，并在用户确认安装后下载 DMG；同样不发送宿主数据。
6. 使用当前已经验证过的 USB bulk 驱动方式，真机能显示 480×320 的完整画面。
7. 顶栏日期/时间取自本机时钟，跨分钟自动整屏刷新；天气由同一 `petd` 的后台线程刷新本地缓存（两小时 TTL），更新失败或离线时显示「天气 --」，其余界面照常工作。

### 1.3 第一版不做

- Windows / Linux；其他型号或尺寸的屏幕；串口驱动。
- DSH / Codex 之外的 agent 或工具。
- 远程通知（手机推送、邮件、IM）、云端同步、远程查看。
- 从屏幕反向控制 DSH / Codex（这块屏只显示，不做输入设备）。
- 在屏幕上展示 token 流、消息正文、工具调用的完整参数。
- 图形配置界面、插件系统、主题系统；只保留 `petd` 启动参数和一处常量配置，不做在线素材市场或自动下载。
- 子代理（DSH subagent / Codex Subagent）单独弹通知。
- 除顶栏时钟与天气外的在线功能（云同步、远程控制、在线素材市场）；天气不做城市设置界面或单独服务，按公网出口城市自动更新。

先把「macOS + 这块屏 + DSH + Codex」做稳；以后要加东西，再在这个架构上加适配器，不提前抽象。

## 2. 关键事实与约束

下面的事实于 2026-12-20 在本机核实。实现时可以依赖它们；接口有变化时以运行中的实际接口为准。

| 约束 | 事实 | 对方案的影响 |
| --- | --- | --- |
| 屏幕 | Turing Smart Screen / UsbMonitor 3.5"，VID:PID `1a86:5722`，interface 1，bulk OUT `0x03`，像素包 64 字节 | 直接走 USB bulk；不用 macOS 串口路径 |
| 屏幕方向 | 需要 `ScreenOn`；方向命令 11 字节，`buf[6]=103` 为反向横屏（方向值 3） | 初始化必须包含 `ScreenOn` 并设置方向；像素格式和方向一起验证 |
| 刷新速度 | 整屏 480×320 RGB565 为 307,200 字节，本机实测约 1.9 秒；只发桌宠局部矩形后实测约 0.45 秒（内置橘猫约占 24% 像素，Petdex 约占 18%） | 不能按 token 刷新，也不能做高帧率动画；场景/文案变化才整屏重绘，同场景每秒只刷桌宠局部 |
| 屏幕 pitfalls | 横屏后调用 `Clear` 会把方向重置；发 `Reset` 可能被当作像素数据；每条命令要单独 USB transfer | 不调用 `Clear` / `Reset`；沿用已经跑通的驱动顺序与分块 |
| DSH 扩展 | Host 插件能拿到运行中的事件：`session/event`、`approval/request`、`user-questions/request` 等 | DSH 侧用 Host 插件，不解析日志文件 |
| DSH 结束事件 | `session/event` 的 `turn/end` 带 `TurnEndReason`：`completed` / `aborted` / `blocked` / `error` / `max-tokens` / `interrupted` / `forked` | 完成、失败、中断能区分；只处理顶层会话 |
| DSH 等待人工 | `approval/request`、`user-questions/request` 是 waterfall 事件，监听器必须委托 `next()` 并原样返回 outcome | 只能旁路观察，绝不能认领或修改批准/回答 |
| Codex 扩展 | `codex-cli 0.179.0-alpha.5.1`，`hooks` 特性为 stable 且开启；桌面版 26.1215.41732 与 CLI 共用用户级 Codex 配置 | Codex 侧用 `~/.codex/hooks.json` 的 command hooks |
| Codex hook 限制 | 有 `PermissionRequest`、`UserPromptSubmit`、`Stop`、`Interrupt` 等；**没有**「审批已被用户回答」事件，`Stop` 没有成功/失败字段 | 等用户处理的提示在 DSH 可以精确清除，在 Codex 只能靠后续事件（`PostToolUse` / 下一轮 / `Stop` / `Interrupt`）清除；文案不说「成功」 |
| Codex 已有配置 | `~/.codex/config.toml` 里的 `notify` 已被 Codex Computer Use 占用；`~/.codex/hooks.json` 目前不存在 | 不动 `notify`，只新增 hooks 配置；安装时如果已有 hooks 要合并，不能覆盖 |
| Codex hook 信任 | 用户级 hooks 修改后必须在 `/hooks` 或 Codex 桌面「设置 → Hooks」中审核信任；信任绑定定义，改动后要重审 | 安装说明必须包含「信任 hooks」这一步，否则 hook 不会运行 |
| 本机时钟与天气 | 本机时钟/系统时区可直接读取；`myip.ipip.net` 的纯文本响应可解析出公网归属城市（国内出口），Open-Meteo 提供免 key 的地理编码与当前天气 | 时钟只在本地计算；`petd` 的天气后台线程更新本地缓存，主循环只读缓存 |

还有一个待验证点：DSH 的 `approval/request` 是 waterfall 调用，即使策略自动允许/拒绝，也可能先经过该事件。方案用 500 ms 的 grace（见 5.1）过滤掉「立即自动解决」的请求；真实使用中需要拿实际会话确认不会把自动审批误报成「等你处理」。如果 grace 不可靠，再去找 DSH 真正的用户应答入口，不凭猜测下结论。

## 3. 总体架构

![架构图](architecture.svg)

### 3.1 组件

| 组件 | 语言 | 运行位置 | 职责 |
| --- | --- | --- | --- |
| `petd` | Python | 独立常驻进程，由 LaunchAgent 管理 | 接收事件、维护会话状态、决定显示内容、渲染 480×320 图像、独占 USB 屏 |
| DSH Host 插件（`dsh-plugin/`） | JS/TS（运行在 DSH Host 内） | DSH 进程 | 监听 DSH 事件，翻译成统一事件，发到 Unix socket；只做观察 |
| Codex hook 适配（`codex-hooks/`） | Python，仅标准库足够 | 每个 hook 一个短命进程 | 读 stdin 的 hook JSON，翻译成统一事件，发到 Unix socket，exit 0 |
| 天气刷新（`pet/weather.py`） | Python，`petd` 的后台线程 | 与 `petd` 同进程 | 每 10 分钟查询公网归属城市 → Open-Meteo 当前天气，原子写入 `weather.json`（0600），更新后唤醒主循环；不写屏、不接收宿主事件 |
| 锁屏状态读取（`pet/screen_state.py`） | Python，`petd` 主循环 | 与 `petd` 同进程 | 每轮读取当前图形会话的 `CGSSessionScreenIsLocked` 与主屏 `CGDisplayIsAsleep`；只读、不联网 |
| LaunchAgent | plist | 用户登录会话 | `com.turing-desk-pet.daemon` 拉起并守护 `petd`；日志写到 `~/Library/Logs/turing-desk-pet/` |

目录：

```text
turing-desk-pet/
├── pet/                  # petd：协议、状态模型、展示策略、渲染、USB 驱动、Petdex 素材加载
├── dsh-plugin/           # DSH Host 插件包（独立 package）
├── codex-hooks/          # Codex hook 适配入口
├── launchd/              # LaunchAgent 安装器与最小 .app 包装器
├── assets/               # 内置桌宠场景素材、字体选择
├── docs/                 # 本方案与 SVG 图
├── previews/             # 五个状态的离线 PNG 预览
├── tests/                # 状态机/渲染单测与事件 fixtures
├── pyproject.toml
└── README.md
```

### 3.2 为什么是一个独立的 daemon

- USB 屏只能有一个写者：DSH 和 Codex 是不同进程，状态必须汇总到同一处才不会抢屏。
- 写一整屏要 2–3 秒。不能在 DSH 插件或 Codex hook 里直接写屏，否则会拖住宿主的 UI/回合。
- 优先级、合并、TTL、去重属于同一套展示策略，只放在 `petd`；适配器只做「宿主事件 → 统一事件」的翻译。

### 3.3 数据流

1. DSH Host 发生事件 → 插件翻译成统一事件 → 写到 Unix socket。
2. Codex 触发 hook → 短命适配进程翻译成统一事件 → 写到同一个 Unix socket → exit 0。
3. `petd` 从 socket 读取事件，校验后交给状态模型。
4. 状态模型生成「每会话状态」和「待展示提醒队列」。
5. `petd` 的后台线程每 10 分钟把城市、天气短文案、温度与更新时间写入本地 `weather.json`，更新后唤醒主循环；主循环只读这份缓存，并读取本机时钟生成顶栏的日期、时间、天气。
6. 展示策略选出当前画面；场景/文案/顶栏变化才整屏渲染并写屏，同场景桌宠每秒只刷局部矩形。
7. `petd` 唯一地驱动 USB 屏。

所有进程都是当前用户权限，运行在本机。

## 4. 事件协议

### 4.1 传输

- 地址：`~/Library/Application Support/turing-desk-pet/petd.sock`（目录 0700，socket 0600）。
- 形式：`AF_UNIX` + `SOCK_STREAM`，UTF-8 JSON Lines：一行一个事件，`\n` 结尾。
- 每条消息单独建立连接：连接 → 写一行 → 关闭。daemon 不回复；适配器不等待。
- 单行最大 16 KiB；超长、非 JSON、缺字段、未知 `event` 一律安静忽略（调试日志里记一条）。
- 适配器连接超时不超过 100 ms；连不上或写失败就丢掉这一条，缓存/重试不做，绝不拖住宿主。
- 只有本机进程能连：不监听 TCP，不提供 HTTP 接口。

### 4.2 信封

```json
{
  "v": 2,
  "source": "dsh",
  "event": "input.waiting",
  "session_id": "abc123",
  "turn_id": "12",
  "request_id": "call_xyz",
  "at": 1766230000123,
  "cwd": "/Users/wastecat/code/py/foo",
  "title": "修复登录失败",
  "summary": "需要你批准运行 shell 命令",
  "detail": { "request_kind": "approval", "tool": "shell" }
}
```

| 字段 | 必须 | 说明 |
| --- | --- | --- |
| `v` | 是 | 协议版本，当前 `2`。daemon 安静忽略不认识的版本 |
| `source` | 是 | `dsh` 或 `codex`；daemon 用 `(source, session_id)` 作为会话键 |
| `event` | 是 | 见 4.3 |
| `session_id` | 是 | 宿主的会话 id（字符串） |
| `turn_id` | turn 级事件必须 | 字符串；DSH 数字 turn 转成字符串，Codex 用 hook 输入里的 `turn_id` |
| `request_id` | `input.*` 必须 | 同一会话内唯一；DSH 用 `callId` 或适配器生成的 id，Codex 由 `turn_id + hook_event_name` 派生 |
| `at` | 是 | 适配器发事件时的 epoch 毫秒；只用于日志/展示。状态顺序以 daemon 接收顺序为准 |
| `cwd` | 否 | 会话工作目录，用于标题兜底 |
| `title` | 否；`session.updated` 必须 | 人类可读的会话标题。DSH 取 `sessionTitle.get(session)?.title`，并在收到 `session/title` 时用 `data.title` 发标题更新；Codex 按 hook 的 `session_id` 取 `session_index.jsonl` 的 `thread_name`；没有就取 `cwd` 的最后一级目录名；再没有就用 session id 前缀 |
| `summary` | 否 | 一句短文案，适配器已压掉换行并截断到约 80 个字符。屏幕还有自己的截断 |
| `detail` | 否 | 小型对象；source 相关的字段：`request_kind`（`approval` / `question` / `plan_review`）、`tool`、`result`（`completed` / `ended` / `blocked` / `max_tokens`）、`error_code`。daemon 忽略不认识的键 |

### 4.3 事件类型

| `event` | 什么时候发 | 必带 | daemon 语义 |
| --- | --- | --- | --- |
| `turn.started` | 新一轮开始（DSH `turn/start`；Codex `UserPromptSubmit`） | `turn_id` | 建/更新会话；进入 working；清掉该会话旧的 pending 和旧 turn 已完成提醒 |
| `turn.progress` | 还在这一轮里，之前的等待已经被处理（Codex `PostToolUse`） | `turn_id` | 清掉该会话的 pending，保持 working；不产生提醒 |
| `input.waiting` | 需要用户批准 / 回答 | `request_id`，`detail.request_kind` | 给会话加一条 pending；不改变 working 状态；展示优先级最高 |
| `input.resolved` | 该请求已经回答/取消/超时（DSH 的 waterfall 结束） | `request_id` | 删除对应 pending；仍在 working 就回到工作中 |
| `turn.finished` | 本轮正常结束或非错误终止 | `turn_id`；`detail.result` | 删除 pending、结束 working；产生一次完成提醒（结果含义见下） |
| `turn.failed` | 本轮以错误结束 | `turn_id`；`detail.error_code` 可选 | 删除 pending、结束 working；产生一次失败提醒 |
| `turn.interrupted` | 用户/宿主中断本轮 | `turn_id` | 删除 pending、结束 working；不产生提醒 |
| `session.updated` | 已跟踪的 DSH 顶层会话写入或更换标题（`session/event` 的 `session/title`） | `title` | 只更新已有会话的标题，并同步同会话全部完成/失败提醒的标题；不创建会话、不改 working / pending、不产生新提醒 |
| `session.ended` | 会话关闭（Codex `SessionEnd`；DSH `agent/disposed` 且是跟踪过的顶层会话） | — | 删除会话记录和它的 pending；**已产生的完成/失败提醒保留**（否则 Codex 的 `Stop` 后紧接 `SessionEnd` 会把完成提示吞掉） |

`detail.result` 的取值：

- `completed`：DSH `turn/end` 的 `completed`，明确完成。
- `ended`：Codex `Stop`，只知道这一轮停了，不知道成功还是失败。界面文案用「已结束」，不用「已完成」。
- `blocked`：DSH `blocked`；`max_tokens`：DSH 达到长度上限。两者都算 round finished，展示中性提示。

### 4.4 去重、乱序和过期

- 同一会话、同一 `turn_id` 的 `turn.finished` / `turn.failed` / `turn.interrupted` 只认第一次，避免重复提醒。
- 会话有 `current_turn`。收到 `turn.started` 时换成新 turn；带 `turn_id` 的旧 turn 完成/失败/进度事件在 turn 不匹配时忽略。这样即使 Codex 的异步 hooks 偶尔乱序，上一轮的 `Stop` 也不会把新一轮标成结束。
- 同一 `request_id` 的 `input.waiting` 重发只是覆盖同一条 pending；`input.resolved` 只能删除匹配的 pending。
- `session.updated` 只更新已经存在的会话（含其已显示或在排队的完成/失败提醒）；对未知会话安静忽略。
- Codex 的 `input.resolved` 没有来源事件：靠同一会话的下一个 `turn.progress` / `turn.started` / `turn.finished` / `turn.failed` / `turn.interrupted` / `session.ended` 清 pending（见 5.2）。
- `petd` 只在内存里保存状态；重启后从空闲画面开始，不补发停机期间错过的事件。这是第一版有意接受的限制。
- 未识别的 `detail` 键、未知参数忽略；不因为某个字段缺失而崩溃。

## 5. 宿主接入

### 5.1 DSH Host 插件

插件是一个只运行在 Host 端的 DSH bundle 包（没有前端 UI），装进当前 profile；安装通过 DSH 的插件安装入口完成，不修改 DSH 安装目录，不手改 profile 文件。

#### 监听与翻译

| DSH 来源 | 条件 | 发什么 |
| --- | --- | --- |
| `session/event` 的 `turn/start` | 顶层会话 | `turn.started`，`turn_id = String(data.turn)` |
| `session/event` 的 `turn/end` | 顶层会话 | `reason.kind == completed` → `turn.finished` (`completed`)；`blocked` / `max-tokens` → `turn.finished` 对应 result；`error` → `turn.failed`（`error_code = reason.error.code`，`summary` 可用 `reason.error.message` 截断）；`aborted` / `interrupted` → `turn.interrupted`；`forked` 忽略 |
| `session/event` 的 `session/title` | 已跟踪的顶层会话，且 `data.title` 非空 | `session.updated`（只带 `session_id`、`title`、`cwd`，不带 `turn_id`） |
| `approval/request` | waterfall | 等 500 ms 还没解决 → `input.waiting`（`request_kind=approval`，`summary` 用工具名/displayReason）；解决后 → `input.resolved` |
| `user-questions/request` | waterfall | 同上（`request_kind` 取 `intent`，没有就是 `question`；`summary` 取首个问题的 `question`）；解决后 → `input.resolved` |
| `agent/disposed` | 是已跟踪的顶层会话 | `session.ended` |

`agent/status`（idle/running）和 `agent/error` 不作为完成/失败依据：`turn/end` 已经是最终事实。否则一个错误会先被 `agent/error` 弹一次、又被 `turn/end` 弹一次。

#### 只跟顶层会话

插件忽略带 `header.parentSession` 的会话，以及 `header.origin` 为 `subagent` / `side` 的会话，避免子代理每次结束都弹一张卡。顶层会话才会进入后续的翻译和发送。

#### 标题与元数据

- 插件在收到某个会话的 `session/event` 时缓存 `session_id / title / cwd`。
- 标题优先用 `sessionTitle.get(session)?.title`（可选服务，不存在就用目录名兜底）。新会话第一轮开始时可能还没有标题，此时先显示 `cwd` 目录名；标题生成后 DSH 会写一个持久日志事件 `session/title`，插件收到后立刻发一条 `session.updated` 更新屏幕，不延迟 `turn.started`，也不阻塞宿主。
- 标题事件会同时更新已排队和已显示的完成/失败提醒；同一轮里的后续事件仍从 `sessionTitle` 快照读取最新标题。
- 标题只在内存缓存，不落盘。
- `approval/request` 的 payload 只有 `agent.id` 和 `toolName` / `reason` / `displayReason` / `callId`，没有 turn；发 `input.waiting` 时 `turn_id` 可以省略，daemon 对它按会话处理。

#### waterfall 的旁路写法

两个 waterfall 监听器都只观察，不改变结果：

```js
function observe(requestId, waiting, next) {
  let notified = false;
  const pending = next();                       // 恰好调用一次
  const timer = setTimeout(() => {
    notified = true;
    send("input.waiting", waiting);
  }, 500);

  pending.then(
    value => {
      clearTimeout(timer);
      if (notified) send("input.resolved", { request_id: requestId });
      return value;                             // 原样返回 outcome
    },
    error => {
      clearTimeout(timer);
      if (notified) send("input.resolved", { request_id: requestId });
      throw error;                              // 原样抛出
    },
  );
  return pending;
}
```

- 500 ms grace 的目的：DSH 的 policy / 自动化 answerer 可能在毫秒级解决请求。只对「超过 500 ms 还没被回答」的请求发 `input.waiting`；期间就返回的，只会清理状态，屏幕不闪。
- `next()` 同步抛错也直接抛出，不影响宿主。
- 发送用非阻塞的 `node:net` socket，连接超时 ≤ 100 ms；失败静默丢弃，不能 `await` 在事件回调里，也不能让异常冒泡到 DSH。
- 插件卸载时清掉挂起的 timer 和 socket，用 `ctx.effect` 管理；加载时创建的连接不要阻止进程退出。
- 请求 id：优先用 `callId` / `wait.callId`；没有就用插件内单调计数器生成 `dsh:<session>:approval:<n>`，并保证同一会话内唯一。

#### 安装与验证

- 包目录为 `dsh-plugin/`（包名 `dsh-turing-desk-pet`），Host 入口 `index.js`，包含 `package.json`、`cordis.patch.yml`、中英文 `locale/`、`icon.svg` 和 README；通过 DSH 插件管理器的安装入口以本地目录装入当前 `web` profile。插件只依赖 Node 内置模块（`node:net` 等），不在 DSH profile 里装 npm 依赖。
- 已用 `node --test` 覆盖 21 个用例：事件翻译、顶层会话过滤、标题兜底与 `session/title` 延迟更新、500 ms grace、waterfall 原样返回/抛出、断开与超时、timer 与 socket 清理、真实 Unix socket 传输。运行方式：`cd dsh-plugin && npm test`。
- 2026-12-20 已装入当前 `web` profile；插件管理器返回 `application=applied`，实时加载条目 `include:turing-desk-pet` 为 `active`，daemon 保持运行。
- 同日以真实适配器直连运行中的 `petd`，走通 `turn.started` → `input.waiting` → `input.resolved` → `turn.finished` → `session.ended`，daemon 日志无异常；这验证了传输链路。
- 2026-12-20 用户已确认真实会话交互验收通过（普通回合、人工审批、`ask_user_question` 和自动审批防误报）。

### 5.2 Codex 用户级 hooks

通过 `~/.codex/hooks.json` 注册用户级 command hooks，覆盖这台 Mac 上的 Codex CLI 和 Codex 桌面版（它们共用 `~/.codex`）。不修改 `config.toml` 的 `notify`。

#### 注册的事件

| Codex hook | 发什么 | 说明 |
| --- | --- | --- |
| `UserPromptSubmit` | `turn.started` | 带 `turn_id`、`session_id`、`cwd` |
| `PermissionRequest` | `input.waiting` | `request_kind=approval`，`summary="需要你批准：" + tool_name`；`request_id` 用 `codex:<session>:<turn>:permission`。**不输出 decision，不写 stdout** |
| `PostToolUse` | `turn.progress` | 清掉该会话的 pending，回到 working |
| `Stop` | `turn.finished`，`detail.result="ended"` | 不宣称成功；`summary` 用通用的「本轮结束」，不把 `last_assistant_message` 当正文传 |
| `Interrupt` | `turn.interrupted` | 用户中断 |
| `SessionEnd` | `session.ended` | 清会话状态；不删除已产生的提醒 |

不注册 `SubagentStart` / `SubagentStop`，也不注册所有 tool 的 `PreToolUse`，减少对 Codex 的 hook 开销。`SessionStart` 第一版也不依赖：`UserPromptSubmit` 带 `cwd` 和 `session_id`，第一个事件会自动建会话。

#### 配置形式（实现时生成，不手改）

除 `SessionEnd` 外均配置为 `async: true`，让 Codex 不等待我们的适配脚本；command 使用本仓库 venv 解释器和适配入口的绝对路径。Codex 对 `SessionEnd` 固定同步执行，写 `async: true` 会报 hook 加载警告，所以该项省略 `async`（默认同步）。示意：

```jsonc
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [
        { "type": "command",
          "command": "/Users/wastecat/code/py/turing-desk-pet/.venv/bin/python /Users/wastecat/code/py/turing-desk-pet/codex-hooks/hook.py",
          "async": true }
      ] }
    ]
  }
}
```

实际文件结构以 Codex hooks 文档/安装时的 `codex` 版本为准；上面的形状用于说明「只新增事件、保留已有 hooks」。

- 安装时如果 `~/.codex/hooks.json` 已存在，合并 hooks；绝不整体覆盖。
- 修改后由用户去 Codex 的「设置 → Hooks」（或 CLI `/hooks`）审核信任。信任绑定定义；以后改命令/脚本路径需要重新信任。
- hook 进程只读 stdin JSON，转发后 `sys.exit(0)`，stdout 必须为空。所有异常在一个最外层 try/except 里吞掉。不允许 `print`、不要调用 Codex `notify`。
- 任何发送都使用不超过 100 ms 的连接超时；daemon 不在也不报错、不写日志到 stdout/stderr，避免 Codex 把 hook 失败显示给用户。

#### 实现与验证

- 入口 `codex-hooks/hook.py` 只用 Python 标准库：读 stdin JSON、取六个事件所需的白名单字段、连 Unix socket 发一行后立即退出；最外层捕获所有异常并返回 0，不打印 stdout/stderr。标题按 `session_id` 从 `$CODEX_HOME/session_index.jsonl`（默认 `~/.codex/session_index.jsonl`）读取 `thread_name`，同一 id 以最后一条为准；索引缺失、损坏或标题为空时回退 `cwd` 最后一级目录名。索引只读，不读会话正文；Codex 的自动名称可能晚于首轮开始，后续事件会带来新标题。`tool_name` 截到 128 字符，其余字段按协议上限截断；超长的审批 `request_id` 用稳定 SHA-256 摘要缩短，常规情况仍是 `codex:<session>:<turn>:permission`。不转发 `prompt`、`tool_input`、`last_assistant_message`、`tool_response` 等正文。
- 安装器 `codex-hooks/install.py` 提供 `install` / `uninstall`，默认读写 `~/.codex/hooks.json`：替换本项目旧条目（按本仓库 `hook.py` 绝对路径识别）、保留其它 hooks 与顶层说明；只在成功解析并合并后原子写回，文件权限 0600；不碰 `config.toml` 的 `notify`。
- `tests/test_codex_hooks.py` 共 24 个测试，覆盖六个事件翻译、敏感字段不泄漏、异常输入静默、长度截断、会话名称索引读取及回退、真实子进程发送一行与 daemon 缺席静默，以及合并安装/幂等/保留已有 hooks/卸载/损坏文件不覆盖；阶段五完成后全量 Python 测试共 254 个通过。
- 2026-12-20 已写入本机 `~/.codex/hooks.json`（`SessionEnd` 同步，其余五类事件 `async: true`），`config.toml` 校验未变；**等待用户在 Codex 设置 → Hooks 或 CLI `/hooks` 审核信任**。此前六类全写 `async: true` 时，Codex 提示 `running async SessionEnd hook synchronously`；改为省略 `SessionEnd` 的 `async` 后警告消失。
- 用临时 `CODEX_HOME` 和 `--dangerously-bypass-hook-trust` 运行内置 `codex-cli 0.179.0-alpha.5.1` 的 `codex exec`，探针确认实际输入里 `UserPromptSubmit`、`PostToolUse`、`Stop`、`SessionEnd` 必备字段与上表一致（`SessionEnd` 无 `turn_id`）。一次性的 `codex exec` 退出时会取消尚未完成的异步 `Stop` hook（`SessionEnd` 始终同步）；同步模式探针可收到 `Stop`。除 `SessionEnd` 外保持 `async: true`，交互式 CLI 与桌面端的结束提醒待信任后验收。非交互自动拒绝未触发 `PermissionRequest`，人工审批同样待交互式验收。

#### 限制与补偿

- Codex「帮我批准」也会触发 PermissionRequest。petd 对 Codex 审批缓冲 10 秒，期间不参与等待排序或计数，收到同轮进度或结束即清除。超时只显示「审批待确认 / 请查看 Codex」，因为自动审核后长命令仍可能尚未返回 PostToolUse。人工审批也会延迟提醒。

- **没有 approval-resolved 事件**：用户批准后到工具结束（`PostToolUse`）之间没有 hook；提示会多留一会儿，直到 `PostToolUse` / 下一轮 `UserPromptSubmit` / `Stop` / `Interrupt` / `SessionEnd` 到达。用户拒绝后同理，后续事件会清掉。这是 Codex hooks 的接口限制，第一版接受。
- 因此 Codex 的等待提示不保证在「点击批准」瞬间消失；但不会漏掉「需要人工处理」。
- `Stop` 没有成功/失败字段，统一显示「已结束」。
- `PermissionRequest` 的 hook 输入不传 `tool_input` 正文，只传 `tool_name`；`summary` 不用 `last_assistant_message`，减少敏感内容进入显示层。
- 异步 hook 不保证严格投递顺序；daemon 用 `turn_id` 做新旧轮防护（4.4）。真实使用中如果发现同一轮的 `PostToolUse` 早于 `PermissionRequest` 到达这类竞态影响显示，再在协议里加适配器的单调序号，不提前加。

## 6. `petd` 状态模型与屏幕策略

### 6.1 会话状态

`petd` 为每个 `(source, session_id)` 保存：

- `source`、`session_id`、`title`、`cwd_short`（仅用于显示）；
- `turn_id`：当前轮；
- `working`：这一轮是否还在进行；
- `pending`：`Map<request_id, { kind, summary, since }>`；
- 最近一次 terminal 结果（如果还没被提醒队列接管）。

另外有一个**提醒队列**，元素是已经确定要显示的「已完成 / 失败」提醒（带 source、title、summary、result、创建时间、已展示时长）。提醒一旦创建就独立于会话记录存在，所以 `session.ended` 不会吞掉完成提示。

### 6.2 状态变化

| 收到 | 对会话的改变 |
| --- | --- |
| `turn.started` | `turn_id` 换成新值；`working=true`；清空 `pending`；丢弃该会话旧的 terminal 提醒（上一轮）；创建 `working` 状态 |
| `turn.progress` | 清空 `pending`；保持 `working=true`（如果收到的是当前 turn） |
| `input.waiting` | 在 `pending` 里加/替换该 `request_id`；`working` 不变；不产生独立提醒（pending 本身会被展示策略选中） |
| `input.resolved` | 删除匹配的 `pending` |
| `turn.finished` / `turn.failed` | 删掉该会话的 `pending`；`working=false`；创建种类为 done / failed 的提醒；记录 terminal 结果 |
| `turn.interrupted` | 删掉 pending；`working=false`；不创建提醒 |
| `session.ended` | 删除会话记录与 pending；不删除已创建的提醒 |

未知或迟到的事件：按 4.4 丢弃；不影响其它会话。每个状态的 `working=false` 或 pending 的会话都应该在 `session.ended` 后消失，只剩独立的提醒在队列里。

### 6.3 展示优先级

从高到低：

1. **等你处理**：只要任何一个会话的 `pending` 非空。显示最早的一条（按 since），带来源、标题、`summary`；如果同一会话或其它会话还有别的 pending，在角落显示「还有 N 个」。**不自动过期**。
2. **失败提醒**：提醒队列里 kind=failed 的项。
3. **完成提醒**：提醒队列里 kind=done 的项。
4. **工作中**：没有等待/提醒时，如果至少一个会话 `working=true`，显示工作画面：一个会话时显示它的标题；2–3 个会话时按首次出现顺序逐行显示每个会话的标题；超过 3 个才显示「N 个任务进行中」摘要。
5. **空闲**：以上都没有。仅在内存中保留最近 3 个正常结束的任务（`completed`、`ended`），按收到结束事件的顺序倒序显示。按来源和会话 ID 去重，新一轮开始时移除该会话旧记录，标题更新时同步。提醒过期或会话关闭不清除列表，重启清空。

同一优先级内按创建时间 FIFO；新的等待请求不会把正在展示的完成卡片「闪断」成旧卡后再回来——等待直接抢占，完成卡片保留在队列。

### 6.4 提醒的停留与过期

- 等待（pending）：一直显示到对应 `input.resolved`、session 结束、新的一轮开始或该会话的 terminal 事件。没有超时自动消失。
- 完成提醒：在屏幕上累计展示约 20 秒后出队（只在被展示时计时；被更高优先级的等待挤下去的时间不计）。
- 失败提醒：累计展示约 30 秒后出队。
- 排队超过 10 分钟还没轮到的提醒丢弃，避免很久以前的结果突然弹出来。
- 同一会话同一轮只生成一个提醒；重复的 terminal 事件不会再生成第二个。
- TTL 等数值先集中放在 `pet` 的一个常量/配置对象里，不做配置界面。用下来不合适只改这一处。

### 6.5 什么时候渲染

- `petd` 进程只有一个写屏者。它把 USB 初始化/写帧放在主循环的「需要时」路径上：先把 socket 里已有的事件全部读完、合并成最新状态；场景（状态、文案、素材等）变化时生成整帧并发送，随后从当前动画组第 0 帧开始计时。
- 写屏期间新到的事件留在 Unix socket 的内核缓冲里，写完下一轮一起处理；不会出现两个帧交错写屏。事件量很小（每个 turn 几次到几十次），不需要持久队列。
- 同场景不整屏重发。当前宠物在该状态有多帧时，按 `PET_ANIMATION_INTERVAL_MS = 1000` 每秒推进一步，只发送桌宠矩形：内置橘猫 4 帧、177×211 像素；Petdex 按声明或网格帧数循环、矩形 160×176 像素（含阴影和缩小边距）。单帧素材不轮播。1 fps 是节奏上限，不按 token 刷新，也不做更高频动画。
- 场景变化优先于动画：等待下一帧期间新标题/状态到达就立即整屏重绘，并从新场景第 0 帧重新计时；整屏写完后按完成时间重新起算 1 秒，不追赶错过的帧。局部写入失败按屏幕异常处理：关闭、按间隔重试，重连后先整屏恢复。
- 顶栏与场景一起决定是否需要整屏：`HeaderInfo` 只包含日期、星期、`HH:MM`、天气图标类别与文案，不包含秒。`petd` 每轮和每次 `select` 返回后都用注入的 `wall_clock`（默认本机本地时间）计算当前顶栏；与上次整屏的顶栏不同才整屏重绘，并在同分钟剩余时间内等待，因此空闲时也会在整分钟醒来更新时钟，但不会按秒重绘。注入时钟也让测试可控制跨分钟与天气缓存。
- 天气缓存由主循环按轮读取：超过 `WEATHER_MAX_AGE_SECONDS = 7200`、损坏或不存在时按无天气渲染。后台线程写缓存后通过进程内唤醒让主循环立即计算顶栏（与事件写入 socket 使用同一唤醒路径），无论当时是空闲还是工作；没有缓存变化时按整分钟触发。天气更新不会中断当前动画节奏或增加写屏频率。
- 启动：打开屏幕并初始化后，先发当前画面（无会话时是空闲场景）；屏幕没插或打开失败时 daemon 不退出，按固定间隔重试，期间状态照常更新，屏幕恢复后发送最新画面。
- 副屏跟随主屏的锁屏/亮屏状态：主屏锁屏或主屏显示休眠时，`petd` 发送 `ScreenOff`（108）并关闭 USB 句柄，不再写屏；解锁且主屏唤醒后重新打开、初始化并整屏显示当前最新画面。锁屏期间仍接收事件、更新状态和天气，只是不显示。状态在每轮 `select` 前后检查，超时最多 1 秒，不依赖系统通知，漏通知也能恢复；检查失败按锁屏处理，只记一条去重日志，不退出 daemon。启动时已锁屏或休眠则不打开副屏，等状态恢复后再显示。

## 7. 屏幕驱动与渲染

### 7.1 USB 驱动

沿用本机 `simple-turing-3.5/main.py` 已验证过的最小驱动，不在本仓库里 `import` 那个项目（它保持独立）：

- 依赖：`pyusb` + `libusb`（`brew install libusb`）、`Pillow`、`numpy`。
- 设备：`usb.core.find(idVendor=0x1A86, idProduct=0x5722)`；`claim_interface(1)`；macOS 上不做需要 root 的 `detach_kernel_driver`。
- 初始化：`HELLO`（6 字节，读 6 字节响应，超时 200 ms；官方屏通常不响应）→ `ScreenOn`（6 字节命令包，`[0,0,0,0,0,109]`）→ `SetBrightness`（6 字节命令包，亮度值放在首字节的 x 坐标字段：`[value>>2, (value&3)<<6, 0, 0, 0, 110]`；默认 100%，`value = 255 - percent × 2.55` 向下取整，即 0 最亮、255 最暗）→ 等 0.1 s → 11 字节方向包（`buf[5]=CMD_SET_ORIENTATION`，`buf[6]=103`，宽高 480×320）→ 等 0.1 s。
- 亮度默认由 `pet/config.py` 的 `BRIGHTNESS_PERCENT = 100` 决定，可用 `-b/--brightness 0-100` 覆盖。参数只接受 0–100 的整数；越界或非整数在启动时拒绝。驱动层同样把传入值限制在 0–100。
- 整屏与局部刷新共用 `CMD_DISPLAY_BITMAP`：6 字节命令包写矩形坐标（整帧 x=0,y=0,ex=479,ey=319；局部为桌宠矩形的左上/右下，单独一次 USB transfer）→ 等 10 ms → RGB565 小端像素数据按 4096 字节分块写（每块一次 transfer）。局部像素只含该矩形，不含屏幕其余部分。参考完整项目 `library/lcd/lcd_comm_rev_a.py:178-219` 的 `DisplayPILImage` 矩形坐标用法；480 像素宽整帧的每行是 64 字节 USB 包的整数倍，不会出现跨包半像素。
- 不调用 `Clear`、不发 `Reset`。这两个在 480×320 横屏的调试中会造成清屏/方向重置/把命令误当像素数据的问题（详细来由见 simple-turing-3.5 的实验记录）。
- 每个命令单独一次 `write`；`write` 超时先设 10 秒。错误处理：`USBError` / 设备消失时释放接口、关闭设备，回到「屏幕不可用」状态并间隔重试，不崩溃。
- 关屏命令 `ScreenOff` 是 6 字节命令包 `[0,0,0,0,0,108]`。锁屏或主屏休眠时 `petd` 先发该命令，再释放接口并关闭设备；解锁/亮屏后按上面的初始化顺序重新打开并整屏恢复。`UsbScreen.off()` 要求句柄已打开，只发命令，不自行关闭句柄。
- 屏幕仅由 `petd` 打开；开发时手动跑 `simple-turing-3.5/main.py` 要在 `petd` 停止时进行。
- 旧的自用 LaunchAgent `com.turing.screen.off` 与本项目无关，不复用也不修改。

`pet` 内部把屏幕封装成一个很小的驱动对象（连接/初始化/整屏显示/局部矩形显示/释放）；无硬件测试使用假驱动输出 PNG。

### 7.2 渲染与界面

![界面草图](ui-layout.svg)

> 界面草图是布局示意，不是最终美术。

- 画布固定 480×320；渲染在 Python 里用 Pillow 合成：背景、宠物图层、文字气泡、来源/状态标记、等待计数。文字使用 macOS 自带的中文字体（如 PingFang SC / Hiragino Sans GB；实现时选一个存在且覆盖中文的，带 fallback）。不打包来源不明的字体。
- 顶栏布局（自上而下约 48 px）：左侧品牌圆点 +「Turing 桌宠」，中间自左向右为日期与星期（如「12月21日 周一」）、时间（`HH:MM`，深青粗体）、短竖分隔线、天气线性图标与「晴 -7°」；右侧是来源 badge（DSH / Codex）。中段放不下时按同一比例缩小字距/字号/图标（最多 8 次，仍最小可读），不改变右 badge 与下方卡片位置。无有效天气缓存显示「天气 --」和中性图标。图标按 clear / partly / cloudy / rain / snow / fog / thunder / unknown 八类用 Pillow 绘制，不增加网络图片或第三方图标依赖。
- 场景与展示策略一一对应：
  - **空闲**：睡着的宠物与「休息中」。有记录且允许显示标题时，列出「最近完成」，每行前绘制绿色勾。含 Codex 等仅能确认结束的 `ended` 时，标题改为「最近结束」，勾只表示本轮结束。
  - **工作中**：宠物在工作；一个会话时显示会话标题，2–3 个会话时卡片逐行列出各自标题，4 个及以上显示「N 个任务进行中」。
  - **等你处理**：琥珀色强调；来源 badge（DSH / Codex）、会话标题、短说明（例如「需要你批准：shell」「需要你回答」）；有更多等待时角落「还有 N 个」。
  - **完成**：绿色勾；来源、会话标题、「已完成」（DSH completed）或「已结束」（Codex / 中性 result）。
  - **失败**：红色「出错了」；来源、标题、简短 error code/摘要（不超过一行，超出省略）。
- 文本截断：单行标题最多约 18 个全角字符，多任务逐行标题每行约 13–14 个全角字符，摘要最多约 22 个，超出用省略号；去掉换行；不因为标题过长改变布局。渲染结果纯文本绘制，不解析 HTML/Markdown。
- 配色与角色造型做成可替换素材（`assets/`）。默认是内置橘猫；也可以启动时用 `--pet PATH` 指定一份本地 Petdex 素材（目录或 zip 压缩包），不改代码即可换宠物。动画统一为 1 fps 且只更新桌宠矩形，不做按 token 或更高频的动画。
- Petdex 素材加载规则（`pet/pets.py`）：
  - 支持旧版 `pet.json`（无 `schemaVersion`；`spriteVersionNumber` 省略按 1）：8 列网格，v1 为 8×9 行、v2 为 8×11 行，单帧 192×208，整张图等比缩放。`spritesheetPath` 缺省时在 `spritesheet.webp` / `spritesheet.png` 中查找。
  - 支持 `schemaVersion: 3` 的 `atlas`：校验声明尺寸、单帧尺寸、行列整除、状态名、`row`、`frames` 和可选 `frameDurationMs`；必须声明 `idle`，状态可以只声明一部分。其它 v3 扩展字段忽略。
  - `frame_for(kind)` 不传索引时仍返回静态代表帧（空闲→`idle` 第 1 帧，工作中→`running` 第 2 帧，等你处理→`waiting` 第 1 帧，完成→`jumping` 第 3 帧，失败→`failed` 第 1 帧），供单帧预览。daemon 动画从每组第 0 帧开始按 1 fps 循环：空闲→`idle`、工作中→`running`、等你处理→`waiting`、完成→`jumping`、失败→`failed`；帧索引按该组帧数取模，`frameDurationMs` 目前只校验不使用，单帧组不轮播。缺失状态时整组回退到 `idle` 帧序列。
  - 素材可来自本地目录、`pet.json` 或 zip 压缩包（压缩包根目录直接放清单和精灵图，或只套一层目录）。目录/清单内的精灵路径必须是素材内的相对路径，拒绝网络 URL、绝对路径和目录逃逸；zip 会先逐项校验成员路径，拒绝绝对路径与上跳路径，再解压到临时目录读取，读取完即清理，不执行其中任何内容。校验失败时 `petd` 打印中文原因并返回 1，不启动 daemon。`petd` 本身不下载素材；需要 Petdex 素材时由用户自行用官方 CLI 安装到本地（例如 `~/.codex/pets/<slug>/`）或准备 zip 后再传给 `--pet`。第三方素材不随本仓库分发，使用前确认授权。
- 场景对象（纯数据）→ 渲染器 → 480×320 PIL Image → RGB565 小端 → 屏幕。纯数据场景可被测试直接断言；渲染器可在无硬件时把图存成 PNG 做快照测试。

## 8. 进程、安装与运行

第一版只有以下安装内容；以后写成安装脚本/子命令也行，但不要变成图形界面或大配置系统。

### 8.1 Python 环境与常驻进程

- Python 3.12+（本机当前 3.14.6），项目内 `.venv`；`pip install pyusb Pillow numpy`。libusb 用 Homebrew 安装。
- `petd` 模块入口：`.venv/bin/python -m pet.daemon [--brightness 0-100] [--pet PATH]`。不带参数时使用内置橘猫和 100% 亮度；`--pet` 指向本地素材目录、`pet.json` 或 zip 压缩包。
- LaunchAgent：`~/Library/LaunchAgents/com.turing-desk-pet.daemon.plist`，`Label=com.turing-desk-pet.daemon`，`ProgramArguments` 指向仓库内最小后台应用包装器 `launchd/Turing 桌宠.app/Contents/MacOS/TuringDeskPet`（可带安装时指定的 `--pet` 参数），`RunAtLoad=true`、`KeepAlive=true`；工作目录为仓库路径；stdout/stderr 写 `~/Library/Logs/turing-desk-pet/petd.log` 与 `petd.err.log`。`.app` 带 `LSUIElement=true`、`CFBundleDisplayName=CFBundleName=Turing 桌宠` 和自定义橘猫 `AppIcon.icns`，启动脚本 `exec` 项目 `.venv/bin/python -m pet.daemon`，因此系统后台项目列表显示 `Turing 桌宠`，而不是 `python`。plist 由 `launchd/install.py` 生成。
- 天气刷新不单独建进程或 LaunchAgent：`petd` 启动时起一个后台线程，立即更新一次，之后每 `WEATHER_REFRESH_SECONDS = 600` 秒刷新；单次网络请求超时 `WEATHER_FETCH_TIMEOUT_SECONDS = 5` 秒。线程的异常只写去重日志并保留旧缓存，不终止主循环；服务停止时结束线程。
- 天气缓存 `~/Library/Application Support/turing-desk-pet/weather.json`（原子写入，0600）：只含 `version`、`city`、`condition`、`kind`、`temperature_c`、`fetched_at`；不保存公网 IP、经纬度或原始响应。城市由 `myip.ipip.net` 的公网出口归属解析，再用 Open-Meteo 地理编码（只取第一项）和当前天气；查询失败保留旧缓存，超过两小时不再展示，日志只写去重后的失败原因和「城市 天气 温度」，不写 IP。主循环只读取缓存和本机时钟。
- 不要用 `KeepAlive` 配合会立刻退出的旧式脚本（旧的 `com.turing.screen.off` 循环熄屏就是这种模式），这里的 `petd` 是长期驻留进程。
- 安装/升级：`.venv/bin/python launchd/install.py install [--pet PATH]`。脚本先校验素材，再原子写入 `~/Library/LaunchAgents/com.turing-desk-pet.daemon.plist`，随后 `launchctl bootout`（未加载时忽略）与 `launchctl bootstrap gui/$UID <plist>`；`bootout` 后 launchd 释放旧作业可能需要数秒，立即 `bootstrap` 可能返回 EIO，因此最多重试 40 次、每次间隔 0.25 秒（最长约 10 秒），加载失败返回 1。重复执行即可替换素材或升级。停用/卸载：`.venv/bin/python launchd/install.py uninstall`，`bootout` 该 Label 并删除 plist，保留日志、状态目录与天气缓存。脚本只操作本项目的 Label，拒绝覆盖 Label 不同的已有 plist，不触碰其他 LaunchAgent（含旧的 `com.turing.screen.off`）。
- 状态目录：`~/Library/Application Support/turing-desk-pet/`（0700，放 socket 与 `weather.json`）；不需要数据库，不持久化会话状态。

### 8.2 DSH 插件安装

- 通过 DSH 插件安装入口把 `dsh-plugin/` 作为本地 bundle 安装到当前 profile；安装结果检查 `nextStep`，需要重载就按提示重载。
- 只做 Host 插件，注册事件监听并发送；不注册命令、不提供前端面板。
- 卸载：从 DSH 插件管理移除该 bundle。

### 8.3 Codex hooks 安装

- 在 `~/.codex/hooks.json` 中合并本项目的六个事件（UserPromptSubmit、PermissionRequest、PostToolUse、Stop、Interrupt、SessionEnd）；`SessionEnd` 同步，其余五个 `async: true`；命令用本仓库 `.venv/bin/python` 和 `codex-hooks/hook.py` 的绝对路径。
- 安装：`.venv/bin/python codex-hooks/install.py install`；卸载：`.venv/bin/python codex-hooks/install.py uninstall`。可用 `--hooks-file PATH` 指向其它位置。
- 安装后用户需在 Codex 的 Hooks 设置或 `/hooks` 里审核信任。未信任时 Codex 不会运行它们；这是预期行为，不能绕过。
- 保留已有的 hooks 和 config.toml 的 notify；只新增/更新本项目的条目。
- 卸载：删除本项目对应的 hook 条目，删掉 hooks.json（如果为空）。

### 8.4 首次启动顺序

1. 屏幕接好，确认没有其它程序占用；安装依赖、运行 `petd`，应显示空闲桌宠。
2. 安装 DSH 插件并重载，让 DSH 跑一个回合 + 一个人工审批/提问，观察屏幕。
3. 安装 Codex hooks 并信任，让 Codex CLI 和桌面版各跑一个回合 + 一个需要审批的命令。
4. 最后装 LaunchAgent，让 `petd` 随登录启动。

## 9. 失败处理、安全与隐私

### 9.1 对宿主的保证

- DSH 插件：只读事件；waterfall 监听器恰好调用一次 `next()`、不修改 resolve/reject；所有发送错误吞掉；不在 DSH 主路径上 await socket。
- Codex hook：`SessionEnd` 固定同步，其余五个 `async: true`；stdout/stderr 为空，exit 0；所有错误吞掉；socket 连接超时 ≤ 100 ms；daemon 不在时静默丢弃。
- `petd` 崩溃、屏幕拔掉、libusb 缺失都不会导致 DSH/Codex 失败。

### 9.2 本地数据

- `petd` 只通过当前用户可读的 Unix socket 收事件，主循环不监听网络端口、不发起外连；`petd` 的对外网络请求只来自同一进程里的天气后台线程：向 `myip.ipip.net` 发送普通 HTTPS 请求获取归属城市（站点能看到请求来源公网 IP，但我们不保存 IP），向 Open-Meteo 发送城市名、坐标与天气查询；不携带 DSH / Codex 的任务、会话或屏幕数据。原生 macOS 应用内的 Sparkle 更新器只读取本仓库 GitHub Releases 的固定更新清单，用户确认安装后才下载对应 DMG；GitHub 可见常规请求信息，更新请求不包含任务、会话或屏幕数据。DSH 插件与 Codex hooks 不联网；天气数据不用于追踪或通知，项目没有遥测。素材目录与缩略图下载是用户主动浏览时的独立请求，适用 README 的隐私说明。
- 只保存展示所需的元数据：来源、会话 id、标题（`sessionTitle` 生成的短标题）、cwd 末级目录名、工具名、短摘要、时间；不保存完整消息、prompt、工具输入参数、transcript。
- daemon 日志只写状态转换和错误（session id 前缀、event 类型、error code 等），不写 `summary`/标题正文；日志在 `~/Library/Logs/turing-desk-pet/`，限制大小。
- 屏幕内容本身可见；主屏锁屏或主屏显示休眠时 `petd` 发送 `ScreenOff` 并释放副屏，解锁/亮屏后恢复当前画面。副屏只在 `petd` 判断主屏未锁屏且未休眠时点亮。

### 9.3 输入校验

- daemon 限制每行 ≤ 16 KiB，JSON 字段类型/长度检查，不认识的版本/事件忽略；异常不能终止进程。
- 只把字符串当普通文字绘制，不评估/渲染任何宿主内容。
- Codex hook 不把 `tool_input`、`last_assistant_message` 传给 daemon；DSH 插件只取显示用短字段并截断。

## 10. 测试与验证计划

| 层次 | 方法 | 通过标准 |
| --- | --- | --- |
| 状态机单测 | 纯函数 reducer + 注入 clock；用合成事件 | 优先级、去重、乱序 old-turn 忽略、TTL、排队、Codex pending 清理都有测试 |
| 渲染快照 | 无硬件驱动保存 480×320 PNG | 五个场景（空闲/工作中/等你/完成/失败）和长标题截断符合布局；没有文字溢出 |
| 素材加载 | 合成 Petdex v1/v2/v3 图集与错误清单，真实样例五态目检 | 尺寸、版本、状态、路径校验正确；缺失状态整组回退 idle 帧序列；按声明/网格帧数循环 |
| 素材压缩包 | 合成 zip 直接打包与单层目录打包；错误归档 | 与目录素材加载结果一致；拒绝绝对/上跳路径、损坏归档和缺 `pet.json`，不向目录外解压 |
| 动画与局部刷新 | reducer/渲染/driver 单测；真实 USB 屏逐秒发送内置橘猫局部帧 | 内置橘猫与 Petdex 的逐帧差分只在桌宠矩形内；场景变化整屏并从第 0 帧重计；单帧素材不刷新；局部约 0.45 秒、整屏约 1.9 秒；局部失败重连后整屏恢复 |
| 协议测试 | 用本机假客户端往 socket 写 JSON Lines | 畸形/超长/未知事件被忽略；事件按预期驱动状态 |
| 驱动冒烟 | 真机跑测试图 + 屏幕能显示 | 方向、颜色、分块正确；无花屏 |
| DSH 集成 | 真实 DSH 会话：普通回合、失败、审批、提问 | 屏幕状态正确；审批/回答结果不被插件改变；等待在回答后清除；自动审批不弹等待（或确认 grace 需调整） |
| Codex 集成 | CLI + 桌面版各跑一轮、一次需要审批的命令、用户中断 | hook 被触发且不阻塞回合；屏幕按 5.2 更新；Stop 后显示「已结束」；审批后提示在 PostToolUse/Stop 清除 |
| 故障 | daemon 未启动时跑 DSH/Codex；拔掉屏幕；重启 `petd` | 宿主正常；daemon 无崩溃；屏幕重连后恢复最新画面；重启后从空闲开始 |
| 安装 | 按 8 节步骤从干净环境安装、卸载 | DSH 插件、hooks、LaunchAgent 都可逆，已有配置不受影响 |
| LaunchAgent | 安装器单测；本机 `launchctl` 真实加载并查看进程与日志 | plist 的 `RunAtLoad` / `KeepAlive` / 应用包装器参数 / 日志路径正确；`bootout`→`bootstrap` （含瞬时失败重试）成功且不覆盖无关 plist；`launchctl print` 为 running、`petd.err.log` 出现「屏幕已连接」、socket 为 0600；`sfltool dumpbtm` 中后台项目名称为 `Turing 桌宠`；`--pet ~/Downloads/abg.zip` 的 ABG 图集离线渲染核对通过 |
| 日期时间与天气 | 注入时钟/缓存的渲染与 daemon 单测；真实缓存生成与顶栏预览 | 顶栏日期/星期、时间、八个图标类别、天气文案与温度布局稳定，超长自适应不压 badge；无缓存/过期/损坏缓存显示「天气 --」；空闲 daemon 跨分钟自动整屏一次、后台线程更新缓存后立即整屏，不按秒刷新；`weather.json` 为 0600 且只含展示字段；`petd` 启动即刷新、每 10 分钟再次刷新，网络失败不影响桌宠 |
| 锁屏与主屏休眠 | 假状态源 + daemon 单测；真机锁屏/亮屏 | 启动已锁屏时不打开副屏；锁屏或主屏休眠时发送 `ScreenOff` 并关闭句柄，期间事件照常更新；解锁/亮屏后重开并整屏显示最新状态；状态读取失败按锁屏处理且不退出 |

真机验收必须包括 DSH 的自动审批和人工审批两种情况，以及 Codex 的等待提示清除时机；这是当前方案里仅有的两个依赖运行时验证的假设。

## 11. 实施顺序

只立方案阶段，以下按顺序逐阶段做，每阶段结束先报告并等确认再进入下一阶段：

1. **`petd` + 屏幕**：协议/状态 reducer/展示策略/渲染器/驱动 + 假事件 CLI 与测试；真机显示五个场景，追加支持亮度、Petdex 素材与 1 fps 桌宠局部刷新。
2. **DSH 插件**：监听、翻译、标题、waterfall 旁路；真实会话验收。
3. **Codex hooks**：适配脚本、`hooks.json` 合并与信任说明；CLI/桌面验收。
4. **常驻与安装**：LaunchAgent、安装/卸载文档；从干净环境走一遍安装流程。
5. **日期时间与天气**：顶栏布局与图标、`petd` 后台天气线程、两小时 TTL 与本地刷新调度；无网络时降级占位。
6. **锁屏/主屏休眠自动开关副屏**：`petd` 轮询图形会话锁屏与主屏休眠状态，关闭/恢复副屏，补单测与真机验收。

## 12. 当前默认值

第一版按下面的默认值实现，之后仍可按需要调整：

- 宠物形象/画风：默认使用内置橘猫；可用 `--pet PATH` 加载本地 Petdex v1/v2/v3 图集（目录或 zip 压缩包）。桌宠动画每秒 1 帧，场景变化立即整屏重绘，其余时间只刷新桌宠矩形；单帧素材保持静止。
- 完成提醒展示 20 秒，失败提醒 30 秒；等待不会自动消失。
- 只显示顶层会话，子代理不单独提醒；多个并行任务显示数量，不轮流翻页。
- 只做这块 480×320 横屏；亮度默认 100%，可用 `-b/--brightness 0-100` 配置。
- 顶栏时钟使用本机本地时区，格式「12月21日 周一」「01:25」，跨整分钟更新；不显示秒。天气由 `petd` 的后台线程按 `myip.ipip.net` 的公网出口自动选城市，每 10 分钟刷新、网络超时 5 秒、缓存最多 2 小时；缺失显示「天气 --」和 `unknown` 图标。
- 副屏跟随主屏：主屏锁屏或主屏显示休眠时关闭副屏；解锁且主屏亮屏后重新打开并恢复当前画面。状态每 1 秒检查一次，不依赖系统通知；锁屏期间仍接收事件和刷新天气。

## 13. 参考

- Codex Hooks 文档：<https://learn.chatgpt.com/docs/hooks>
- Codex hooks 输入/输出 schema：<https://raw.githubusercontent.com/openai/codex/main/codex-rs/hooks/src/schema.rs>
- DSH 0.3.0-rc.2 运行中实例的 Host 事件契约（本机 2026-12-20 用 `cordis_inspect` 核对）
- 屏幕驱动来源：本机 `turing-smart-screen-python/simple-turing-3.5/main.py`（基于上游 PR #1138 的 USB bulk 思路，<https://github.com/mathoudebine/turing-smart-screen-python/pull/1138>；原 issue：<https://github.com/mathoudebine/turing-smart-screen-python/issues/7#issuecomment-7003732361>）
- 局部刷新参考：本机 `turing-smart-screen-python/library/lcd/lcd_comm_rev_a.py:178-219` 的 `DisplayPILImage`（同一 `DISPLAY_BITMAP` 命令的子矩形坐标）。
- Petdex 格式与样例：<https://github.com/crafter-station/petdex>（本机参考 commit `917ede6`；项目站点 <https://petdex.dev/>）
- 天气数据源：<https://myip.ipip.net/>、<https://open-meteo.com/>（地理编码与当前天气，WMO 天气码）
