<div align="center">
  <img src="assets/logo.png" width="88" height="88" alt="AgyProxy Logo" />
  <h1>AgyProxy</h1>
  <p><b>A Windows Process-Level TUN Split-Proxy Launcher for Antigravity IDE &amp; Antigravity Tools</b></p>
  <p>
    <a href="README.md">简体中文</a> | English
  </p>
</div>

---

## Overview

**AgyProxy** is a lightweight, self-contained Windows desktop utility built on [mihomo](https://github.com/MetaCubeX/mihomo) using **TUN mode + process/domain-level split routing**:

- Routes only target processes (`Antigravity IDE.exe`, `antigravity-tools.exe`, `antigravity-server.exe`) and Antigravity / Google OAuth domains through your proxy;
- All other system and application traffic goes `DIRECT` without affecting local services or regular browsing.

---

## Key Features

- **2-in-1 Proxy Configuration**:
  - **ISP Proxy (Form Mode)**: Clean form for `socks5` / `http` / `https`, host, port, username, and password (with visibility toggle), plus one-click smart parsing from clipboard (`socks5://user:pass@ip:port`, `ip:port:user:pass`, etc.).
  - **Subscription Mode**: Supports Clash YAML and `ss / ssr / vmess / vless / trojan / hysteria2 / tuic` share links, built-in latency probing, and automatic node recovery on startup.
- **Chained Upstream (Front Proxy)**: Supports Direct, System Proxy auto-detection, or Custom upstream proxy.
- **App Shortcut Auto-Detection & Proxy Guard**:
  - Automatically detects `Antigravity Tools` and `Antigravity IDE` shortcuts from Desktop / Start Menu (or browse manually).
  - Enforces a proxy-running check before launching either app.
  - Built-in download links and visual guide when either tool is not yet installed.
- **System Tray & Single Instance**:
  - Minimizes to the Windows system tray with live running/idle status icons and quick-action context menu.
  - Remembers your close-button preference (hide to tray vs. exit) after the first prompt.
  - Enforces single-instance execution and brings the existing window to the foreground on relaunch.

---

## Quick Start (Pre-built Release)

1. Download `AgyProxy-v1.0.0-win64.zip` from [Releases](../../releases) and extract it (includes `mihomo.exe` and Geo data; no Python required).
2. Run `AgyProxy.exe` (accept the Windows UAC prompt so mihomo can create the TUN adapter).
3. Configure either **ISP Proxy** or **Subscription** in Section 1, optionally run **Test Connectivity**.
4. Click **Start TUN Proxy** and wait for the status badge to turn **Running**, then launch **Antigravity Tools** and **Antigravity IDE**.

---

## Run from Source & Build

Requirements: Windows 10/11, Python 3.10+ (with Tkinter).

```bash
git clone https://github.com/yys45623/AgyProxy.git
cd agy-proxy

# Run directly (click "Download Core" in the UI if core/mihomo.exe is not present)
python agy_proxy.py

# Build standalone executable
pip install pyinstaller
python build_exe.py          # Recommended folder distribution: dist/AgyProxy/
python build_exe.py onefile  # Single-file executable: dist/AgyProxy.exe
```

---

## Credits & License

- Powered by [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo).
- Licensed under the [MIT License](LICENSE).
