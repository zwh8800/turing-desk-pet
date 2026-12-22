# 原生 UI 专项

隔离的天气设置页与 HiDPI 预览验收脚本。源码随仓库交付；产物和结果写到被忽略的 `build/`。

先跑一次 `macos/Tests/run.py` 生成 `build/core/pet-core/pet-core`。首次运行本目录脚本会自动编译 LaunchServices 启动驱动到 `build/ui-tests/startup-window`。

需要在这台 Mac 的图形会话里运行，且桌面未锁屏、主屏未休眠；脚本会启动一个只使用假屏和临时 HOME 的独立 App，不改真实服务与宿主配置。

```sh
# 天气页：查询、在途取消、取消后重试、同名候选明确选择
.venv/bin/python macos/Tests/ui/weather_ui.py

# 天气页边界：短输入、129 字符参数失败、Open-Meteo 空结果、失败后重试北京
.venv/bin/python macos/Tests/ui/weather_ui.py edges

# 天气页城市来源：自定义 → 自动 → 自定义，双向切换
.venv/bin/python macos/Tests/ui/weather_ui.py source
```

天气三套用例用生产 Swift 源码加一个 AppKit 测试入口启动，自己向本进程事件队列发鼠标 / 键盘事件，再对内容视图做 OCR 断言；不覆盖系统全局操作。`edges` 会请求真实 Open-Meteo，一次临时失败可重跑。

HiDPI 验收用原样 Release App（默认 `build/DerivedData/Build/Products/Release/Turing 桌宠.app`，可用 `TURING_APP` 指向其他 `.app`）：

```sh
.venv/bin/python macos/Tests/ui/hidpi_app.py launch   # 打开隔离的离线预览，等待人工目检
.venv/bin/python macos/Tests/ui/hidpi_app.py finish   # 正常退出并核对残留
```

`launch` 只隔离实例，不出 USB；`finish` 核对核心退出、假屏关闭、socket 清理和真实服务 / 受保护文件身份不变。运行期间不要再次 `launch`，先 `finish` 上一次。
