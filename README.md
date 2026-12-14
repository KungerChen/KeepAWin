<h1 align="center"><img src="web/public/favicon.svg" width="38" alt=""> KeepAWin · 拾成</h1>

<p align="center">用一句话记下今天做成的小事。过一阵子，从年轮里翻回那一天。</p>

<p align="center"><a href="https://github.com/KungerChen/KeepAWin/archive/refs/heads/main.zip">下载源码</a>　·　<a href="#start">在 Windows 上试用</a>　·　<a href="docs/guide.md">使用手册</a>　·　<a href="docs/development.md">开发与测试</a></p>

![拾成的年度记事页，选中 5 月 25 日，右侧显示当天的记录和所属项目](docs/images/year.png)

> 剪下第一茬生菜和小葱，洗净拌了碗面，盆边还留着两棵没动。
>
> 5 月 25 日，来自演示档案「阳台菜园」

这碗面是从哪天开始种的？

打开[「阳台菜园」的时间线](docs/images/project.png)，能翻到 3 月 2 日撒种、4 月 1 日移苗的两条记录。中间好几个星期没写，连起来看，还是能看清这件事是怎么做成的。

拾成是一个在 Windows 上运行的私人记录本。原文加密保存在自己的电脑里。写记录、搜索、整理项目和看年轮，装好应用就能用。想让电脑在后台归类、摘选周报，再接入[本地模型](docs/guide.md#models)。

<a id="start"></a>
## 先翻翻演示档案

准备好 64 位 Windows、[Python 3.13 x64](https://www.python.org/downloads/windows/) 和 [Node.js 22.12 以上的 LTS 版本](https://nodejs.org/zh-cn/download)。

1. [下载 ZIP](https://github.com/KungerChen/KeepAWin/archive/refs/heads/main.zip)，解压到一个打算长期保留的文件夹。
2. 双击 **`Setup.cmd`**。首次安装会下载 Python 和网页依赖，模型单独选装。
3. 安装完成后，双击 **`KeepAWin-Tour.cmd`**。浏览器会打开 52 条跨三年的示例记录。

试着点一下「年轮」里的红点，翻翻当天选出的「今日最佳」。也可以打开「年度回放」，从一条记录回看整年的变化。

想记自己的事时，双击 **`KeepAWin.cmd`**。个人档案从空白开始，和演示分开保存。

## 平时怎么用

| 随手写一句 | 看看这一年 |
| --- | --- |
| [![当天的两条记录，修好纱窗的一条被选为今日最佳](docs/images/today.png)](docs/images/today.png) | [![成长树按累计记录天数生长，点击枝叶能回到原文](docs/images/tree.png)](docs/images/tree.png) |
| 按 **Ctrl + Enter** 记下，按 **Ctrl + Shift + Enter** 选为今日最佳。昨天忘了写，点日期旁的「昨天」。 | 同一天写三条，树长一天。想找那次跑完五公里的记录，可以从分类、日历或项目里找。 |

- **写到一半**，草稿会自动暂存。在两个窗口里改了同一份草稿，拾成会让你选一份保留。
- **周末翻看**，从周报中的摘录点回原文。分类和状态可以手动改，也可以锁定。
- **月底或年底**，打开「回顾 → 更多回顾」，按月份、年份、项目或自选日期整理，导出 PDF、Markdown 或 SVG。
- **在外面记**，配置好私网后，手机可以离线暂存。重新连上电脑，打开页面就能补传。[手机设置](docs/guide.md#phone)

## 把记录带走

第一次写完，去「设置 → 备份」创建一份加密备份。把 `.kaw` 文件另存一处，恢复口令分开保管。换电脑时用这两样[恢复档案](docs/guide.md#backup)。

关掉浏览器后，本机服务还在运行。要完全退出，在启动窗口按 **Ctrl + C**。

[启动与常见问题](docs/guide.md#startup)　·　[本地数据和导出](docs/guide.md#data)　·　[代码结构与测试](docs/development.md)
