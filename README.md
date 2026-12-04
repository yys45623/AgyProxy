<div align="center">
  <img src="assets/logo.png" width="88" height="88" alt="AgyProxy Logo" />
  <h1>AgyProxy</h1>
  <p><b>专为 Antigravity IDE 与 Antigravity Tools 打造的 Windows 进程级 TUN 分流代理工具</b></p>
  <p>
    简体中文 | <a href="README_EN.md">English</a>
  </p>
</div>

---

## 简介

**AgyProxy** 是一款轻量、开箱即用的 Windows 桌面代理分流工具，基于 [mihomo](https://github.com/MetaCubeX/mihomo) 内核的 **TUN 全量接管 + 规则层精确分流** 机制：

- 仅将 `Antigravity IDE.exe`、`antigravity-tools.exe`、`antigravity-server.exe` 等指定进程（以及 Google / Antigravity 登录相关域名）的流量送入代理；
- 其余系统与应用流量全部 `MATCH,DIRECT` 直连，不影响日常国内访问与本地服务。

---

## 核心特性

- **代理方式二选一**：
  - **ISP 代理（表单填写）**：支持 `socks5` / `http` / `https` 协议、账号密码显隐切换，支持一键从剪贴板或文本自动识别 `socks5://user:pass@ip:port`、`ip:port:user:pass` 等格式。
  - **订阅链接（机场节点）**：支持 Clash YAML 与 `ss / ssr / vmess / vless / trojan / hysteria2 / tuic` 订阅链接，支持节点测速与自动恢复上次可用节点。
- **链式前置代理**：支持直连、自动读取 Windows 系统代理、或自定义前置代理。
- **快捷方式自动识别与代理守卫**：
  - 自动扫描桌面与开始菜单中的 `Antigravity Tools` 与 `Antigravity IDE` 快捷方式（支持手动浏览）。
  - 启动软件前强制检测 TUN 代理是否已就绪，未启动代理时自动拦截并提示。
  - 若尚未安装对应工具，提供一键跳转官方下载页（含 Antigravity IDE 独立应用下载指引）。
- **系统托盘与单实例运行**：
  - 最小化自动隐藏至系统托盘，托盘图标实时区分运行/停止状态，右键菜单支持快速启停与一键启动软件。
  - 首次关闭窗口时询问「隐藏到系统托盘」或「直接退出」并记住选择。
  - 全局单实例运行，重复打开时自动唤醒并置顶已运行窗口。

---

## 快速使用（推荐下载 Release 成品）

1. 前往 [Releases](../../releases) 下载最新的 `AgyProxy-v1.0.0-win64.zip` 并解压（内置 `mihomo.exe` 与 Geo 数据，无需安装 Python）。
2. 双击运行 `AgyProxy.exe`（程序需要管理员权限以创建 TUN 虚拟网卡，请在 UAC 弹窗点击「是」）。
3. 在「**1. 代理配置**」中选择 **ISP 代理** 或 **订阅链接** 并完成配置（可先点「测试连通性」验证可用性）。
4. 点击 **「▶ 启动 TUN 代理」**，待右上角状态变为 **● 运行中** 后，即可在「**2. 快捷启动软件**」中启动 `Antigravity Tools` 与 `Antigravity IDE`。

---

## 从源码运行与打包

环境要求：Windows 10/11、Python 3.10+（Tkinter）。

```bash
# 1. 克隆仓库
git clone https://github.com/yys45623/AgyProxy.git
cd agy-proxy

# 2. 直接运行（若提示缺少内核，可在界面点击「下载内核」自动拉取）
python agy_proxy.py

# 3. 打包为可执行程序（需安装 pyinstaller）
pip install pyinstaller
python build_exe.py          # 生成 dist/AgyProxy/ 目录版（推荐）
python build_exe.py onefile  # 生成单文件 dist/AgyProxy.exe
```

---

## 致谢与声明

- 核心代理能力由 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) 提供。
- 本项目仅用于学习交流与合法合规的网络开发调试，请遵守当地法律法规。
- 开源协议：[MIT License](LICENSE)
