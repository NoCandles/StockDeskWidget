# 浮盈 StockDeskWidget

[![Release](https://img.shields.io/github/v/release/NoCandles/StockDeskWidget?display_name=tag)](https://github.com/NoCandles/StockDeskWidget/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4.svg)](#运行环境)

「浮盈」是一款轻量、低干扰的 Windows 股票桌面小组件。它可以在桌面或任务栏显示自选持仓的当前价格、涨跌幅、单只收益和总收益，并提供收益日历、实时分时、日 K、周 K 与隐私模式。

> 本工具仅用于持仓信息展示和个人记录，不构成任何投资建议。公开行情可能存在延迟、临时不可用或数据差异，请以交易所及券商数据为准。

![浮盈桌面组件](docs/images/00-cover-900x383.png)

## 下载

前往 [GitHub Releases](https://github.com/NoCandles/StockDeskWidget/releases/latest) 下载最新版：

- `StockDeskWidget-vX.Y.Z.exe`：Windows 10/11 64 位可执行文件
- EXE 已包含 Python 运行环境，普通用户不需要另外安装 Python

如果 Windows 首次运行时显示 SmartScreen 提示，请先确认文件来自本仓库，再选择“更多信息”并决定是否继续运行。当前个人发布版本可能没有商业代码签名。

## 主要功能

- 添加、编辑和删除 A 股、港股、美股持仓
- 显示现价、日涨跌幅、单只收益、总市值、总成本和总收益率
- 金额/比例以及总收益/单只持仓切换
- 完整模式、紧凑模式和可横向调整宽度的任务栏模式
- 根据股票所属市场判断开盘、午休、收盘、周末和休市日
- 交易时段每 3 秒刷新，闭市后停止周期请求
- 失败指数退避、备用行情源、断网恢复后立即刷新
- 收益日历，可按金额或比例查看每日收益
- 实时分时、日 K、周 K；分时图支持开盘中轴、对称涨跌坐标和鼠标悬停
- 半透明主题、桌面自动取色、自定义主题颜色与透明度
- 隐私模式、快捷隐藏、鼠标真正移入后显示金额
- 单实例运行、系统托盘、开机启动、本地备份和多屏 DPI 适配

## 界面预览

| 桌面组件 | 任务栏模式 |
| --- | --- |
| ![桌面组件](docs/images/01-desktop-widget.png) | ![任务栏模式](docs/images/02-taskbar-mode.png) |

| 实时分时 | 收益日历 |
| --- | --- |
| ![实时分时](docs/images/03-realtime-chart.png) | ![收益日历](docs/images/04-profit-calendar.png) |

![组件设置](docs/images/05-settings.png)

截图中的持仓和收益均为演示数据。

## 运行环境

- Windows 10 或 Windows 11
- 64 位系统
- 可访问所用公开行情源的网络环境

## 使用方法

1. 从 [Releases](https://github.com/NoCandles/StockDeskWidget/releases/latest) 下载 EXE。
2. 运行程序，点击“+ 添加”。
3. 输入股票代码、持股数量和成本价；名称可以留空自动识别。
4. 根据需要开启置顶、任务栏模式、隐私模式或开机启动。

常见代码示例：

- 沪市：`512680.SS`、`600519.SS`
- 深市：`159168.SZ`、`000001.SZ`
- 港股：`0700.HK`
- 美股：`AAPL`

## 数据与隐私

- 持仓、成本价、设置和收益日历保存在当前 Windows 用户的本地目录。
- 程序不会要求券商账号或交易密码，也不具备下单能力。
- 本地数据会定期保留有限数量的备份。
- 行情来自公开网络接口，可能存在延迟、限流或短时不可用。

## 从源码运行

需要 Windows 和 Python 3.10+：

```powershell
git clone https://github.com/NoCandles/StockDeskWidget.git
cd StockDeskWidget
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

## 测试

```powershell
python -m unittest -v test_app.py
```

## 构建 EXE

```powershell
.\build.ps1
```

生成文件位于 `dist/StockDeskWidget-vX.Y.Z.exe`。推送 `v*` 标签后，仓库内的 GitHub Actions 工作流会自动运行测试、构建 EXE 并发布到 Releases。

## 许可证

本项目使用 [Apache License 2.0](LICENSE) 开源。

你可以在遵守许可证条款的前提下使用、修改和分发本项目。再发布修改版本时，请保留许可证与版权/归属声明，并对修改过的文件作出显著说明。

## 开发者

- 开发者：没有蜡烛
- 联系邮箱：1414324637@qq.com

