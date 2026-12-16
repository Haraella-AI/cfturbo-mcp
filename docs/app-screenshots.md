# 只读应用截图：`app_list_windows` 与 `app_screenshot`

日期：2026-12-16

A3 为辅助设计增加只读 GUI 观察能力：当用户手工操作 CFturbo/Simerics GUI 后，模型可以读取当前窗口画面核对软件状态并给出建议。工具只截图，不控制软件。

## 1. 工具契约

### `app_list_windows()`

只读枚举当前 Windows 桌面中 `IsWindowVisible` 且标题非空的顶层窗口，按 Windows `EnumWindows` 的 top-to-bottom 顺序返回：

- `window_id`（HWND 整数，用作 `app_screenshot.window_id`）和 `hwnd_hex`；
- `title`、`class_name`；
- `process_name`、`pid`；
- `bounds`: left/top/right/bottom/width/height；
- `minimized`、`foreground`。

返回 `listed_at`、`count`、`windows`。不激活/恢复/移动/关闭窗口，也不读取窗口内容文本。

### `app_screenshot(window_id, include_image=true)`

- 只对用户显式指定的 `window_id` 操作；
- 检查句柄、可见性、最小化、窗口面积；不调用激活/显示/移动 APIs；
- 优先用 Win32 `PrintWindow`（先 `PW_RENDERFULLCONTENT`，再 legacy flag）读取窗口自身画面。若返回零、抛错或无可用位图，回退到该窗口矩形对应的当前可见屏幕区域；
- 回退时 `capture_method="visible_screen_region"`，`notes` 明确说明重叠窗口可能出现在截图中、被遮住的像素无法恢复；不回退为失败伪装；
- 不可见或最小化时返回 `captured=false`、`reason` 和 `manual_guidance`，不生成截图工件、不恢复窗口；
- 句柄无效返回 `WINDOW_CAPTURE_FAILED`；屏幕回退也全为单色空白时返回失败，提示确认桌面解锁/窗口可见；
- 保存 PNG 到内容寻址不可变工件库（角色 `screenshot.window.png`），返回尺寸、SHA-256、大小、相对工件路径、绝对路径、格式；
- `include_image=true` 时工具返回两个 MCP content blocks：JSON 元数据文本 + `image/png` 图片内容；`include_image=false` 只返回文本元数据；
- 使用 Pillow 进行 PNG 编码和可见桌面回退捕获，已加入正式依赖。

## 2. 严格边界

- 不发送键鼠输入，不点击、不粘贴、不切换前台、不恢复最小化、不调整窗口大小/位置；
- 不连续轮询、不后台录屏、不自动在每次其他工具调用后截图；只在显式调用时生成一张；
- 不自动 OCR。图像理解由模型的视觉读取完成，不表示软件已执行图像中的操作；
- 截图可能包含窗口中用户的敏感信息。只在明确的 `app_screenshot` 调用时保存到本机状态目录，无引用工件按现有留存/GC策略处理；
- 返回窗口/屏幕原始画面和采集方式，不判断界面中性能或替模型修改设置。

## 3. 真实验证（2026-12-16）

- `app_list_windows` 真实枚举到 CFturbo、DSH、Windows Terminal 等可见窗口；字段包含进程名/pid/边界/最小化/前台状态。
- 真实 CFturbo 主窗口：
  - `window_id=264020`，`CFturbo.exe`，标题 `cp31-source.cft ▪ PUMP - CFturbo 2026 R2.2`；
  - 截图 3864×2112，非空白；
  - 该机器上 `PrintWindow` 未生成可用非单色位图，`capture_method=visible_screen_region`，notes 明确注明可能被遮挡；截图内容目视确认是完整 CFturbo 项目界面。
- 真实 CFturbo `Batch mode / optimization` 对话框：
  - `window_id=198976`，2325×1307，非空白；
  - 调用前/后 `GetForegroundWindow()` 都是 198976，未被切换焦点。
- MCP stdio 真实调用 `app_screenshot` 返回 `content types=['text','image']`，图片 `mimeType=image/png`；工具总数 22。
- 单元测试覆盖：合法/无效句柄、不可见/最小化不恢复、PrintWindow 成功优先、回退方式与说明、PNG 字节和 Sha256、工件读写、禁止前台/显示调用的断言。

## 4. 已知限制

- 对于 Electron/OpenGL/合成窗口，PrintWindow 可能只返回空白；回退截图只有在目标窗口实际可见且未被遮挡时才是正确画面。工具会在 notes 和 `capture_method` 里说明，不验证是否被遮挡。
- 多显示器的负坐标和 DPI 缩放由 Win32/DPI awareness 和 Pillow `all_screens=True` 处理；窗口阴影边缘可能包含少量桌面背景。
- 不可见窗口、锁屏桌面或捕获被系统阻止时无法保证画面，工具返回失败/说明，不绕过权限。
