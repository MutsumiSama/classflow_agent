# 使用说明

`classflow_agent` 是给编程猫老师日常使用的本地执行工具。

当前最常用的能力有 4 个：

- 读取 CRM 登录态
- 生成 `realtime` 实时跟进名单
- 生成 `now` 课后跟进名单
- 到点自动定时执行

## 一次性准备

1. 安装 Python 3.11 和依赖

```powershell
conda activate classflow_agent
pip install -r requirements.txt
```

2. 检查这些文件和目录是否存在

- `config.yaml`
- `secrets.yaml`
- `data/raw`
- `data/output`
- `logs`

## 日常使用

### 方式一：打开 UI

```powershell
python -m src.main ui
```

UI 里的核心区域：

- `登录态与班级页`
- `快速执行`
- `自动定时`
- `运行日志`

### 方式二：命令行

实时跟进：

```powershell
python -m src.main realtime 19:05
python -m src.main realtime 19:20
python -m src.main realtime 19:40
```

课后 Now 跟进：

```powershell
python -m src.main now
```

仅下载 CRM：

```powershell
python -m src.main --download-only realtime 19:05
```

## `realtime` 和 `now` 的区别

### `realtime`

用于课中执行。

你会在上课过程中跑它，拿到：

- 未到课名单
- 已到课未完课名单
- 电话跟进名单

### `now`

用于下课后再拉一次当前数据，看看现在还有谁没把课上完，需要继续打电话催促。

你会在课后跑它，拿到：

- 本周未完成目标名单
- 连续未完课名单
- 电话优先级名单

## 输出文件位置

- 原始 Excel：`data/raw`
- 结果 Excel：`data/output`
- TXT 面板：
  - `data/output/execution_panel_19_05.txt`
  - `data/output/execution_panel_19_20.txt`
  - `data/output/execution_panel_19_40.txt`
  - `data/output/execution_panel_now.txt`
- 日志：`logs/app.log`

## 登录态怎么处理

推荐两种方式：

1. 手动在 `secrets.yaml` 更新 `crm.cookie`
2. 在 UI 里点击“读取并保存登录态”

如果 Chrome 本地 Cookie 读取失败：

1. 关闭所有 Chrome
2. 在 UI 里点“启动调试浏览器”
3. 在新 Chrome 里登录 CRM
4. 再点“读取并保存登录态”

## 课次怎么控制

现在支持按模式分别配置：

- `realtime` 用一套 payload
- `now` 用另一套 payload

配置位置：

- `secrets.yaml -> crm.mode_payload_overrides.realtime`
- `secrets.yaml -> crm.mode_payload_overrides.now`

## 自动定时怎么用

在 UI 里填好三个时间：

- 第一轮
- 第二轮
- 电话跟进

然后点击“启动定时”。

程序会在本机到点后自动执行 `realtime`，结果仍然输出到 `data/output`。

## 常见问题

### 导出来还是旧课次

先检查 `secrets.yaml` 里的：

- `term_id`
- `class_id`
- `course_ids`

### `now` 为什么只有一节课

检查：

- `crm.mode_payload_overrides.now.course_ids`

### 自动读取登录态失败

优先尝试：

1. 管理员身份运行 VSCode 或终端
2. 用“启动调试浏览器”方式获取登录态

### 程序运行了但没有结果

看：

- `logs/app.log`

## 打包

```powershell
pip install pyinstaller
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```

打包结果在：

- `dist/classflow_agent`
