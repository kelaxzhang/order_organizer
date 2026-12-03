# CFID 客户工作台

把文员订单和仓库出库记录整理到客户名下，追踪订单、装货、放行和客户跟进。

**[直接体验浏览器演示](https://kelaxzhang.github.io/order_organizer/)** · **[下载 Windows 版与模拟资料](https://github.com/kelaxzhang/order_organizer/releases/tag/v1.4.0-showcase)**

## 两种体验方式

- `CFID-Windows-1.4.0.exe`：Windows x64 原生 WPF 窗口，首次使用为空白，自带运行环境。升级会保留这台电脑已有的资料。
- `CFID-Windows-Demo.zip`：解压后双击“打开模拟演示.cmd”，启动载入虚构资料的原生窗口。演示资料保存在解压目录内，与已安装工作台的数据分开。
- 浏览器演示：无需安装，可搜索和浏览客户、订单、出库、原始来源、时间线与趋势，体验预设助手核对、步骤还原和联系记录。文件导入、原始资料修改、移除恢复、业务词典修改和真实模型连接请使用 Windows 版。

## 用模拟资料展示功能

79笔订单、12个客户、83条仓库消息均为虚构，覆盖正常出库、重复确认、追加、每日累计、装车暂不放行、后续放行、ERP与首都记录差异、非首都仓判断，以及客户下单趋势和跟进。评估日固定为2026-12-02。

从演示窗口顶部打开“演示指南”，可直接选中示例订单。助手“核对”重放三个固定场景；“处理记录”支持撤回。预设演示不会调用在线模型，也不接收API Key。正式 Windows 助手可以连接 DeepSeek 等服务，核对和对话会向所选服务发送相关业务文字。

[模拟资料与导入步骤](samples/README.md)。所有订单按已收齐处理。

## 仓库内容

| 目录 | 内容 |
| --- | --- |
| `app/` | 数据引擎、导入、可逆核对、客户跟进与原有网页界面源码 |
| `packaging/windows/` | 原生 WPF 窗口、安装器、快捷方式与运行环境打包 |
| `docs/` | GitHub Pages 演示窗口，纯静态、数据已明确标为虚构 |
| `samples/` | 虚构订单Excel、仓库TXT、结构化数据与模拟备份 |
| `tools/` | 模拟资料和演示窗口生成工具 |

安装包及模拟体验包通过 GitHub Releases 分发。源码树不包含真实数据库、原始业务文件、聊天记录或密钥。

## 在 Windows 构建

使用 Windows x64 的普通 Python 3.12 安装（运行软件本身不需要另装 Python）：

```powershell
python -m pip install -r requirements.txt
python packaging/windows/build_installer.py
```

产物位于 `release/`。构建脚本使用系统 .NET Framework 编译原生 WPF 窗口，运行环境随安装包提供。浏览器预览可直接打开 `docs/index.html`，或用静态服务器访问。

## 数据与验证

Windows 正式资料默认保存在当前账户的 LocalAppData/CFIDWorkbench，API Key 使用 Windows 账户加密。仓库、演示页面和下载包均不含真实业务资料。原始文件保留，助手订单修改是可撤回的独立步骤。

发布检查包含空白安装、内置运行环境自检、原生窗口五个页面与搜索、模拟文件重复导入保护、首都记录优先、追加与去重、暂扣及放行、助手演示还原、重置、来源引用和手机布局。浏览器预设回复用于展示交互，不能代表真实模型效果。

## 客户余额演示更新


[直接查看余额演示](https://kelaxzhang.github.io/order_organizer/?demo=balances)。新增5个客户的6个币种账户，含预付款、配对转账、重复凭证、待放行和金额缺失案例。页面内可下载配套对账Excel，或[下载最新模拟资料包](https://kelaxzhang.github.io/order_organizer/CFID-sample-data.zip)。

本次扩展浏览器演示；原生Windows安装包保持上一发布版本。新增余额表尚未作为Windows导入格式。
