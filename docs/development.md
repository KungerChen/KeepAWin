# 开发与测试

[首页](../README.md) · [使用手册](guide.md)

## 本机环境

在 Windows x64 上安装 Python 3.13 和 Node.js 24 LTS，执行 `.\Setup.cmd`。它会建立 `.venv`、按锁定版本安装依赖，再把桌面网页构建到 `web/dist`。模型由本地引擎按需加载，网页构建和普通测试都可以在没有模型的机器上完成。

喜欢逐步操作的话，在项目根目录打开 PowerShell。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
npm.cmd --prefix web ci --ignore-scripts --no-audit --no-fund
npm.cmd --prefix web run build
.\KeepAWin-Tour.cmd
```

改了 Vue 代码，重新运行构建命令并刷新页面。改了 Python 代码，退出对应服务后再启动。运行时的档案都在 `.local/`，测试请使用临时目录。

## 代码从哪里看

| 路径 | 主要职责 |
| --- | --- |
| `keepawin/app.py`、`service.py` | 桌面服务、会话和任务调度 |
| `keepawin/archive.py`、`db.py`、`backups.py` | 原文版本、草稿、加密存储和备份 |
| `keepawin/analysis.py`、`llm.py`、`projects.py` | 本地整理、用户规则和项目关联 |
| `keepawin/weekly.py`、`periods.py`、`growth.py` | 每周复核、报告快照和年轮数据 |
| `keepawin/mobile.py`、`web/mobile/` | 手机独立入口、设备授权、离线补传 |
| `web/src/`、`web/public/` | Vue 主界面和独立速记窗口 |
| `web/copy.json`、`web/mobile/copy.json` | 桌面与手机界面用语 |
| `tests/`、`checks/browser/` | Python 用例、合成样本与浏览器交互 |

保存记录与清理对应草稿共用一次数据库事务。窗口只能提交它见过的草稿版本。相同请求重试时先查已保存的原文，避免重复创建或误删下一条草稿。修改原文也要携带开始编辑时的修订号。

## 验证改动

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\web\node_modules\.bin\tsc.cmd --project web --noEmit
```

浏览器用例调用本机安装的 Chrome 或 Edge。自定义路径可设置环境变量 `KEEP_BROWSER`。下列命令在项目根目录运行，依次执行，测试服务会自己启动和退出。

```powershell
Push-Location checks\browser
npm.cmd ci --ignore-scripts --no-audit --no-fund
.\node_modules\.bin\playwright.cmd test --config playwright.config.js journal.spec.js
.\node_modules\.bin\playwright.cmd test --config playwright.next.config.js
.\node_modules\.bin\playwright.cmd test --config playwright.motion.config.js
.\node_modules\.bin\playwright.cmd test --config playwright.usability.config.js
Pop-Location
```

`usability.flow.js` 覆盖多窗口冲突、快速切页、跨月检索、月底翻页、补录日期和小窗独立记录。`motion.flow.js` 读取多帧绘制结果，分别检查空白个人档案和演示档案。

需要实际验证本机推理时，先按[模型配置](guide.md#models)准备文件，再在 `checks/browser` 下运行 `.\node_modules\.bin\playwright.cmd test --config playwright.live.config.js`。该流程使用合成原文和独立档案，会占用本机 GPU。

## 复算样例

- `.\.venv\Scripts\python.exe -m checks.phase9` 复算已保存的参数对照结果。仓库中的 `tests/fixtures/phase9.json` 保留合成样例、指标和校验所需的字段。加 `--run` 才会发起新一轮本机实验，需要完整模型和引擎文件。
- `.\.venv\Scripts\python.exe -m checks.long_archive` 在临时目录建立十年合成档案，检查补报、重开、备份和恢复。汇总结果写入 `docs/evidence/`，保留在本机。
