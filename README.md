# Turing 桌宠

把一块 Turing Smart Screen 3.5"（480×320）USB 小屏变成电脑上的 AI 桌宠：DSH 和 Codex 在做什么、什么时候需要你处理、什么时候结束，都显示在桌面上。

当前处于**技术方案阶段**，还没有实现代码。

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
- 所有数据留在本机，不经网络。

## 文档

- [技术方案](docs/technical-design.md)
- [架构图](docs/architecture.svg)
- [界面草图](docs/ui-layout.svg)

## 计划中的目录

```text
pet/          Python 常驻服务：事件接收、状态机、渲染、屏幕驱动
dsh-plugin/   DSH Host 插件
codex-hooks/  Codex hook 适配入口
assets/       桌宠素材
docs/         方案与图
tests/        单测与事件 fixtures
```

## 状态

- [x] 技术方案
- [ ] 第一版实现
