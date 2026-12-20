# DSH Turing 桌宠

这是一个只观察 DSH 会话状态的 Host 插件。它把顶层会话的开始、进行、完成、失败、中断，以及等待用户处理审批或问题的状态，发到本机 `petd` 的 Unix socket。

## 行为

- 只在轮次和请求状态变化时发送短事件，不发送 prompt、工具参数或模型正文。
- 不改变会话：审批和提问的 waterfall 监听器只调用一次 `next()` 并原样返回结果。
- `petd` 不在线或响应慢时直接丢弃事件，不重试、不阻塞宿主。
- 不监听子会话，不提供客户端界面。

## 安装

在 DSH 中通过插件安装流程安装本目录，或在插件管理器中安装本包。安装后由 Host 加载，无需打开页面。运行前需先启动项目根目录的 `petd`，默认 socket 路径为 `~/Library/Application Support/turing-desk-pet/petd.sock`。

## 开发

```sh
cd dsh-plugin
npm test
```

无第三方运行依赖，只使用 Node.js 内置模块。
