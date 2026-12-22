# 方案：接入 Qoder CLI（qodercli）状态与通知

> 状态：仅调研完成，未实施（2026-12-21）。
> 依据：本机 `qodercli 1.2.2`、Qoder 官方文档、qodercli 二进制内嵌脚本。
> 目标：把 qodercli 的会话状态和「需要用户处理 / 本轮结束」通知接到现有的 `petd` + 屏幕，不改宿主行为，不新造一套状态机。
> 现有事件协议与状态模型见 [technical-design.md](technical-design.md)。

## 1. 结论

能拿到，走 **Qoder hooks**，做法与现有的 `codex-hooks/` 一致：注册用户级 command hooks，由一个只做翻译的适配器把事件发给 `petd`。

- hooks 能覆盖：开始一轮、工具调用中、等待批准/回答、完成、失败、中断、会话结束。
- 另有一条 **OSC 7501**：qodercli 主动向终端输出状态。它不依赖安装 hook，但只在交互式 TUI 且终端支持该协议时输出；要拿到得自己用伪终端包住 qodercli。第一版不做，留作备选。
- 没有可查询任意 qodercli 会话当前状态的本地 API 或状态文件。`qodercli status` 只报告登录状态，会话 transcript 是内部格式、没有实时状态字段。

hooks 方案有一个已知缺口：**用户批准之后没有单独的事件**，屏幕上的「等你批准」要等到该工具第一次产生 `PostToolUse` / `PostToolUseFailure`（通常就是工具执行完）或下一轮事件才会消失。长时间运行的命令获批后，屏幕会一直停在「等你批准」直到命令结束。这一点需要在实际会话里确认，也是 OSC 7501 唯一的明显优势。

## 2. 调研依据

官方文档（英文站点，2026-12-21 可访问）：

- [Hooks 指南](https://docs.qoder.com/cli/hooks)
- [Hooks 参考](https://docs.qoder.com/cli/hooks-reference)
- [界面与状态协议](https://docs.qoder.com/cli/interface)
- [settings 参考](https://docs.qoder.com/cli/settings-reference)
- [脚本运行方式](https://docs.qoder.com/cli/run-in-scripts)、[ACP](https://docs.qoder.com/cli/acp)、[remote-control](https://docs.qoder.com/cli/remote-control)

本机核对：

- `~/.local/bin/qodercli`，`--version` 为 `1.2.2`。
- 二进制是 Bun 打包的单文件，内嵌 JS 可直接读到。文档没写清的部分（`AskUserQuestion` 走哪个事件、OSC 7501 的状态映射、`Notification` 的触发条件）是从内嵌脚本里核对的，文档与二进制不一致时以文档为准，下面会标出需要真会话确认的点。
- 本文不涉及实现，未修改 `~/.qoder/settings.json`，也未启动 qodercli 会话。

## 3. 首选方案：Qoder hooks 适配器

### 3.1 接入形式

新增 `qoder-hooks/`（`hook.py` 适配入口 + `install.py` 安装/卸载），沿用 `codex-hooks/` 的形态，不动 `dsh-plugin/` 和 `codex-hooks/`。

- 配置写在用户级 `~/.qoder/settings.json` 的 `hooks` 对象里（[文档](https://docs.qoder.com/cli/hooks-reference)明确列出该位置），对所有项目生效。
- 每个事件映射到一个 group，group 的 `hooks` 里放一条 `type: "command"` 的条目，命令用本仓库 `.venv/bin/python` 加 `qoder-hooks/hook.py` 的绝对路径，和 `codex-hooks` 一样。
- 条目默认 `"async": true`（文档：后台执行，用于记录/通知；`QueryEnd` 明确支持后台执行）。`SessionEnd` 用同步，避免 CLI 退出时不等待后台任务；如果实测某个结束类事件后台执行会被吞，同样去掉该事件的 `async`。
- 安装器只合并/替换命令里包含本项目 `qoder-hooks/hook.py` 路径的条目，保留同文件里的 `model`、`permissions.trustDirectories` 等其他设置以及其他 hooks；认不出的结构报错退出，不覆盖。卸载只删自己的条目。
- 不自动改 `hooksConfig` 或项目信任状态。`hooksConfig.enabled=false`、`hooksConfig.disableAllHooks=true` 或项目未被信任时 hooks 不会运行，安装器只提示，不替用户打开。
- 适配器只读 stdin JSON、发一条 Unix socket 消息，**stdout 必须为空、退出码 0**；不输出 decision、不写 stderr 日志，各项失败静默忽略。连接超时沿用 ≤100 ms。hook 默认 600 秒超时、`QueryEnd` 共享 5 秒等待、可延长到 15 秒（[文档](https://docs.qoder.com/cli/hooks-reference)），适配器不依赖这些等待，实际应在百毫秒内返回。

示意（实现时由安装器生成，不手改）：

```jsonc
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "async": true,
        "hooks": [
          {
            "type": "command",
            "command": "/Users/wastecat/code/py/turing-desk-pet/.venv/bin/python /Users/wastecat/code/py/turing-desk-pet/qoder-hooks/hook.py"
          }
        ]
      }
    ]
  }
}
```

### 3.2 注册的事件与翻译

`hook_event_name` 是 Qoder 事件名；其余字段按需读取，不认识的忽略。第一版只跟主会话，带 `agent_id` / `agent_type` 的子代理调用忽略。

| Qoder hook | 条件 | 发给 `petd` | 说明 |
| --- | --- | --- | --- |
| `UserPromptSubmit` | 主会话 | `turn.started`，`turn_id = request_set_id` | 文档给出 `request_set_id` 标识这次请求，以及 `prompt`、可选 `sessionTitle`；不读 `prompt` 内容，标题先用 `cwd` 末级目录名 |
| `PermissionRequest` | `tool_name` 是 `AskUserQuestion` / `AskUserQuestionAsync` | `input.waiting`，`request_kind=question`，`tool=AskUserQuestion` | 二进制里提问走确认流程；文档没有专门的提问 hook，需真会话确认是否确实触发该事件 |
| `PermissionRequest` | 其他工具 | `input.waiting`，`request_kind=approval`，`tool=tool_name`，`summary="需要你批准：" + tool_name` | 不返回任何权限决定，不影响审批结果 |
| `Notification` | `notification_type=permission_prompt`，且前面的 `PermissionRequest` 没覆盖到（例如提问） | 同上的 `input.waiting`，同一个 `request_id` 覆盖 | 只作为批准/提问的兜底；`idle_prompt`、`auth_success` 等一律忽略 |
| `PostToolUse`、`PostToolUseFailure` | 主会话 | `turn.progress` | 清掉会话的 pending，回到 working；`turn_id` 从适配器记录的当前轮取 |
| `QueryEnd` | `reason=end_turn` | `turn.finished`，`detail.result="completed"` | 主会话的权威结束信号；`/btw` 和子代理不触发 |
| `QueryEnd` | `reason=error` | `turn.failed` | 错误码取可用的错误分类字段，取不到就不带 `error_code` |
| `QueryEnd` | `reason=abort` | `turn.interrupted` | |
| `QueryEnd` | `reason=max_turns` / `repeated_tool_call_denied` / 其他未知值 | `turn.finished`，`detail.result="ended"`，`summary` 写通用短句 | 不当成成功，也不让会话一直卡在 working |
| `SessionEnd` | 主会话 | `session.ended` | 删除会话记录与 pending；已产生的完成/失败提醒保留 |

- `Stop` 不作为主要结束信号：它不区分成功、失败、中断；`QueryEnd` 的 `reason` 才能区分。`StopFailure` 同理只在实测 `QueryEnd` 不触发时作为后备（`Stop` → `turn.finished` 且 `detail.result="ended"`；`StopFailure` → `turn.failed`）。两者不同时注册，避免同一轮发出两个结束事件。
- `Stop` / `QueryEnd` 的常见字段里有 `last_assistant_message`，适配器不使用，`summary` 只用固定的界面短句，不把正文传给 daemon。
- `request_id`：优先用事件里的 `tool_use_id`（`Notification` 里二进制用的是 `toolUseId`，以真实 payload 为准），拼成 `qoder:<tool_use_id>`；取不到就用 `qoder:<session>:<turn>:<permission|question>` 派生。同一请求重发会覆盖同一条 pending。
- 提问的 `summary` 用固定短句（例如「需要你回答问题」），不从 `tool_input` 里取问题正文。
- `PostToolUse` / `PostToolUseFailure` 清理 pending 是现有 daemon 的既有机制（Codex 也是靠 `PostToolUse` → `turn.progress`），不新增事件类型。
- 中断不依赖不存在的 `Interrupt` hook；`QueryEnd(reason=abort)` 与 `SessionEnd` 足够。

### 3.3 `turn_id` 的来源

`petd` 要求 turn 级事件带同一个 `turn_id`，但 Qoder 的公共输入字段里没有 `turn_id`。Qoder 的 `UserPromptSubmit` 和 `QueryEnd` 带 `request_set_id`，后者用于「把提交和完成对应起来」，直接作为 `turn_id`。

`PermissionRequest`、`PostToolUse`、`PostToolUseFailure` 的文档字段里没有 `request_set_id`，只有 `tool_use_id`。因此适配器需要在每个会话记住当前轮的 `request_set_id`：

- 路径：`~/Library/Application Support/turing-desk-pet/qoder/<sha256(session_id)>.json`，权限 0600，原子替换。文件只保存 `turn_id` 和写入时间，不存 prompt、路径等正文。
- `UserPromptSubmit` 写入；之后工具/批准事件读取它，给事件带上 `turn_id`。读不到就跳过该事件（不让一个缺 turn 的事件影响已有状态），本轮结束仍由 `QueryEnd` 收尾。
- `QueryEnd`、`SessionEnd` 删除该文件；卸载时清掉整个目录；目录写入失败只影响进度/批准事件，不影响结束事件。
- 如果真会话 payload 里工具事件也带 `request_set_id`（或换了别的轮次字段），直接使用它，不用状态文件。实现前先抓一次真实 hook 输入确认字段名。

### 3.4 不做什么

- 不接子代理、teammate、后台任务，也不为它们单独弹通知。
- 不读 transcript 文件、不解析 `state.json`，不把 prompt、工具参数、模型输出传给 daemon 或写日志。
- 不处理 `SessionStart`、`PreCompact`、`ConfigChange` 等与状态展示无关的事件。
- 不改 `hooksConfig` / 权限设置，不做配置界面，不做多来源开关。
- 第一版不实现 OSC 7501 捕获（见第 4 节）。

### 3.5 对现有代码的影响

- `pet/protocol.py` 的 `SOURCES` 目前只有 `dsh`、`codex`，要加 `qoder`。按仓库约定这属于事件协议改动：`v` 升到 `2`，同步更新 [technical-design.md](technical-design.md) 的 source 列表与第 5 节的宿主映射表。daemon 同时接受 `v=1` 和 `v=2`，或把 `dsh-plugin/`、`codex-hooks/` 的 `PROTOCOL_VERSION` 一起改到 2；前者不要求已安装的插件和 Codex hooks 立刻更新，推荐前者。
- `pet/render.py` 的 `_BADGES` 增加 `"qoder": ("Qoder", ...)` 的名称与配色；`mixed` 场景不变。
- `pet/fake_events.py` 的 `SOURCES` 同步增加 `qoder`，供测试/假事件使用。
- 测试：沿用现有 `tests/` 的单测方式，覆盖翻译、`turn_id` 状态文件、request_id 去重、socket 超时/不存在时退出 0 且 stdout 为空。再加真实会话验收。

## 4. 备选：OSC 7501

### 4.1 它是什么

Qoder 在[界面文档](https://docs.qoder.com/cli/interface)里公开的终端状态协议，格式来自社区提案 [OSC 7501 Program Status](https://control-codes.page/proposals/osc-7501/)：

```text
ESC ] 7501 ; state=working : app=qoder : msg=<base64> ST
ESC ] 7501 ; state=blocked : kind=permission : ...
ESC ] 7501 ; state=clear : id=<子记录 id>
```

- 状态：`idle` / `working` / `blocked` / `done` / `error` / `clear`；`blocked` 带 `kind=permission | question | auth`。
- 一个会话一条主记录，子代理/工作流/teammate 用单独的 `id` 记录；子记录结束时发 `state=clear:id=...` 删除。协议说明终端的支持情况：kitty、iTerm2 3.7.5+ 等少数终端；不支持的终端会忽略。

qodercli 1.2.2 内嵌脚本的状态映射（二进制核对）：

- 有 blocker 先报 `blocked`：登录/授权同意 → `auth`；工具调用在等确认 → `permission`，`AskUserQuestion` 类工具 → `question`。
- 流式输出中或队列里还有内容 → `working`。
- 上一轮 `completed` → `done`；没有上一轮或 `cancelled` → `idle`；其他按错误信息首行 → `error`。
- 子记录只覆盖 `local_agent`、`in_process_teammate`、`local_workflow` 三类，最多 32 条。

### 4.2 为什么第一版不用

- 只在交互式 TUI 且终端先应答探测时输出；`-p` 不输出。普通终端（包括 macOS 自带的）不会输出任何记录。
- 要拿它必须自己用伪终端包住 qodercli，在 pty 里应答 qodercli 的探测查询、解析输出，同时还要把用户输入输出原样转发。这是另一套进程管理，不适合第一版的 hooks 适配器。
- 环境变量 `QODER_PROGRAM_STATUS=1` 可强制开启、`=0` 关闭，不经过探测。即使强制开启，也只能拿到我们包住的 qodercli 进程的流，用户自己在终端里开的不算。
- 好处是状态最贴近界面：批准后从 `blocked` 直接回到 `working`，能覆盖第 1 节说的 hooks 缺口，还带子代理进度。以后如果决定在所有 qodercli 外面套一层，这是现成的数据源。

## 5. 已排除的路径

| 路径 | 为什么不行 |
| --- | --- |
| `qodercli status -o json` | 只返回登录状态、版本、是否允许 BYOK（`{logged_in, version, allow_byok}`），不是会话状态 |
| `~/.qoder/projects/.../*.jsonl` 和 `<session>/state.json` | 内部存储格式，没有文档化的实时状态字段；转录包含完整对话，读它等于把 prompt/输出带进桌宠，违背本地隐私约束，也随版本变 |
| `statusLine` | 把会话元数据（cwd、模型、上下文用量等）交给自定义命令并在输入框下渲染，不是事件流，也不在请求审批/结束时推送状态 |
| `general.enableNotifications` | 默认关闭；只在「需要处理 / 会话完成」时发终端 OSC 9 通知，没有可读取的本地接口 |
| `remote-control` / SDK / ACP / `--output-format stream-json` | 只覆盖由它启动或连接的会话，无法观察用户已经开着的交互式会话；`-p` 还会自动拒绝需要确认的操作 |

## 6. 实施前需要真会话确认的点

文档能确认的已经写在上文；以下几点只靠文档和二进制定不下来，实施第一步应先抓真实 hook 输入验证：

1. **实际 payload 字段**：`UserPromptSubmit` 与 `QueryEnd` 的 `request_set_id` 是否一致；工具/批准事件有没有轮次 id；`Notification.permission_prompt` 的字段名（`toolUseId` 等）。这决定 3.3 的状态文件是否必要。
2. **提问事件**：`AskUserQuestion` 时到底触发 `PermissionRequest` 还是只有 `Notification`，或者两者都触发；确认 `tool_name` 与 `request_id` 能对上，避免重复 pending。
3. **批准后的清理**：批准一个耗时工具时，`PostToolUse` 是否要等工具结束才触发（按文档与代码结构看是）；用户拒绝时是否触发 `PostToolUseFailure`，还是完全不触发、要等下一个事件。若是后者，「等你批准」可能一直留到下一轮。
4. **`QueryEnd` 在 CLI 交互式会话里的行为**：每个用户请求触发一次且只触发一次，`request_set_id` 与提交对得上，`reason` 取值与文档一致；与 `Stop` 的先后顺序不影响选择（第一版只注册 `QueryEnd`）。
5. **`async` 行为**：各事件后台执行是否正常，`SessionEnd` 是否要像 Codex 那样同步才能送达。
6. **信任与开关**：用户级 hooks 是否同样要求项目被信任；`hooksConfig` 默认值；`/hooks` 页面能否看到我们注册的条目。
7. **一次真实回合的状态链路**：启动 → working → 审批/提问 → 工具结束清 pending → `QueryEnd` 完成/失败/中断；daemon 无异常，屏幕与现有 DSH/Codex 一致。

## 7. 实施顺序

1. 用一次性脚本注册最小 hooks，抓真实 payload，回答第 6 节的 1–3 点。
2. 按确认结果写 `qoder-hooks/hook.py` + 单测；给 `pet/protocol.py` 加 `qoder` source 并按约定升协议版本、改 `pet/render.py` 徽标、`pet/fake_events.py`。
3. `qoder-hooks/install.py` 合并/卸载 `~/.qoder/settings.json` 的 hooks（只动自己的条目）。
4. 在真实 qodercli 交互会话中验收：普通回合、批准、拒绝、提问、长时间工具、失败、中断、退出；同时确认 DSH/Codex 未受影响。
