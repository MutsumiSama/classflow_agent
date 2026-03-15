# Classflow Agent

`classflow_agent` 是给编程猫老师使用的本地执行工具。

这份 README 只讲怎么用。更细的日常操作说明见 [USER_GUIDE.md](/e:/Codemao/classflow_agent/USER_GUIDE.md)。

## 1. 环境准备

- Python `3.11`
- Windows
- 建议使用 conda 环境

安装依赖：

```powershell
conda activate classflow_agent
pip install -r requirements.txt
```

## 2. 先准备哪些文件

项目根目录下最重要的是这几个文件：

- [config.yaml](/e:/Codemao/classflow_agent/config.yaml)
- [secrets.yaml](/e:/Codemao/classflow_agent/secrets.yaml)
- [USER_GUIDE.md](/e:/Codemao/classflow_agent/USER_GUIDE.md)

敏感信息和经常变化的内容建议写在 `secrets.yaml`。

最常见的写法：

```yaml
crm:
  cookie: "你的最新Cookie"
  mode_payload_overrides:
    realtime:
      term_id: 17077
      class_id: 122508
      course_ids:
        - 9337
    now:
      term_id: 17077
      class_id: 122508
      course_ids:
        - 9337
        - 9338
```

如果你是通过 UI 抓取当前页面导出参数，程序会自动把对应内容写回 `secrets.yaml`。

## 3. 日常怎么运行

### 方式一：直接开 UI

```powershell
python -m src.main ui
```

这是最推荐的方式。

### 方式二：命令行

课中实时跟进：

```powershell
python -m src.main realtime 15:05
python -m src.main realtime 15:20
python -m src.main realtime 15:40
python -m src.main realtime 19:05
python -m src.main realtime 19:20
python -m src.main realtime 19:40
```

查看完课情况：

```powershell
python -m src.main now
```

只下载 CRM 原始 Excel：

```powershell
python -m src.main --download-only realtime 19:05
```

如果你已经有本地 Excel，也可以直接指定文件：

```powershell
python -m src.main realtime 19:05 --input-file "E:\你的文件.xlsx"
python -m src.main now --input-file "E:\你的文件.xlsx"
```

## 4. 输出在哪里

原始下载文件：

- [data/raw](/e:/Codemao/classflow_agent/data/raw)

结果文件：

- [data/output](/e:/Codemao/classflow_agent/data/output)

日志：

- [logs](/e:/Codemao/classflow_agent/logs)

常见输出包括：

- `system_execution_list_*.xlsx`
- `execution_panel_19_05.txt`
- `execution_panel_19_20.txt`
- `execution_panel_19_40.txt`
- `execution_panel_now.txt`

## 5. 如果要用浏览器登录态

推荐流程：

1. 打开 UI
2. 启动调试浏览器
3. 在调试浏览器里登录 CRM
4. 读取并保存登录态
5. 如有需要，再抓取当前页面导出参数

注意：

- “读取并保存登录态”只更新登录态
- 班级和课次由 `secrets.yaml` 里的参数决定

## 6. 自动定时

可以在 UI 里设置：

- 第一轮
- 第二轮
- 电话跟进

也可以命令行运行：

```powershell
python -m src.main schedule
```

## 7. 打包

打包命令：

```powershell
conda activate classflow_agent
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```

打包产物目录：

- [dist/classflow_agent](/e:/Codemao/classflow_agent/dist/classflow_agent)

打包后直接运行：

- [classflow_agent.exe](/e:/Codemao/classflow_agent/dist/classflow_agent/classflow_agent.exe)

发给别人时，请把整个目录一起给，不要只发 exe。

## 8. 有问题先看哪里

先看这几个地方：

- [logs](/e:/Codemao/classflow_agent/logs)
- [secrets.yaml](/e:/Codemao/classflow_agent/secrets.yaml)
- [USER_GUIDE.md](/e:/Codemao/classflow_agent/USER_GUIDE.md)

如果 UI 能打开但数据不对，优先检查：

- 当前登录态是否失效
- `secrets.yaml` 里的 `realtime` / `now` 参数是不是当前班级和课次
