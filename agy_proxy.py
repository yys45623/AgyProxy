# -*- coding: utf-8 -*-
"""
AgyProxy - 只让 Antigravity IDE 走代理的 TUN 小工具

原理：
  Windows 的 TUN 无法按进程建立路由，所以这里采用
  「TUN 全量接管 + 规则层精确分流」：
    第 1 条规则  PROCESS-NAME,<目标进程>,PROXY
    最后一条规则 MATCH,DIRECT
  即：只有目标进程的流量被送去代理，其余全部直连。

  工具自包含：内核与 Geo 数据放在同目录 core/ 下，不依赖任何第三方软件。

代理来源支持三种：单条 URL、mihomo proxies 配置段、以及订阅链接
（订阅链接会拉取机场返回的 Clash 配置或 ss/vmess/trojan 等节点列表）。
"""

import os
import re
import sys
import json
import time
import base64
import queue
import shutil
import ctypes
import signal
import socket
import ssl
import struct
import zipfile
import threading
import subprocess
import webbrowser
from ctypes import wintypes
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext, simpledialog
from urllib.parse import urlparse, unquote, quote, parse_qs
from urllib.request import urlopen, Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
from concurrent.futures import ThreadPoolExecutor

APP_TITLE = "AgyProxy - 只让 Antigravity 走代理"

if getattr(sys, "frozen", False):
    # exe 所在目录：可写，下载内核时放这里
    HERE = os.path.dirname(os.path.abspath(sys.executable))
    # 打包资源目录（临时解压）：内置的内核在这里
    BUNDLE_DIR = getattr(sys, "_MEIPASS", HERE)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = HERE

LOCALAPPDATA = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")

WORK_DIR = os.path.join(LOCALAPPDATA, "AgyProxy")
CFG_PATH = os.path.join(WORK_DIR, "config.yaml")
SETTINGS_PATH = os.path.join(WORK_DIR, "settings.json")

# 优先用打包进去的内核；没有内置时才退回 exe 旁边的 core/
BUNDLE_CORE_DIR = os.path.join(BUNDLE_DIR, "core")
EXTERNAL_CORE_DIR = os.path.join(HERE, "core")
CORE_DIR = (BUNDLE_CORE_DIR
            if os.path.isfile(os.path.join(BUNDLE_CORE_DIR, "mihomo.exe"))
            else EXTERNAL_CORE_DIR)
CORE_EXE = os.path.join(CORE_DIR, "mihomo.exe")
CORE_VERSION = "v1.19.26"

TOOLS_DOWNLOAD_URL = "https://github.com/lbjlaq/Antigravity-Manager"
IDE_DOWNLOAD_URL = "https://antigravity.google/download"


def asset_path(name):
    p = os.path.join(BUNDLE_DIR, "assets", name)
    if os.path.isfile(p):
        return p
    return os.path.join(HERE, "assets", name)


IDE_GUIDE_IMG = asset_path("ide_download_guide.png")
LOGO_PNG = asset_path("logo.png")
LOGO_ICO = asset_path("logo.ico")
TRAY_OFF_ICO = asset_path("tray_logo.ico")
TRAY_ON_ICO = asset_path("tray_on.ico")
CHK_ON_PNG = asset_path("chk_on.png")
CHK_OFF_PNG = asset_path("chk_off.png")
INSTANCE_PORT = 19099
INSTANCE_PORT_FILE = os.path.join(WORK_DIR, "instance.port")
CORE_URL = ("https://github.com/MetaCubeX/mihomo/releases/download/%s/"
            "mihomo-windows-amd64-%s.zip" % (CORE_VERSION, CORE_VERSION))
GEO_BASE = "https://github.com/MetaCubeX/meta-rules-dat/releases/download/latest/"
GEO_FILES = ("geoip.dat", "geosite.dat")

MIXED_PORT = 17897
CTRL_PORT = 19097
DNS_PORT = 1053
TUN_DEVICE = "AgyTun"

# 默认要代理由两个软件：Antigravity IDE 本体及其拉起的 agy.exe / language_server，
# 以及 Antigravity Tools 的 antigravity-tools.exe 与 antigravity-server.exe
DEFAULT_PROCS = (
    "Antigravity IDE.exe",
    "Antigravity.exe",
    "agy.exe",
    "language_server_windows_x64.exe",
    "antigravity-tools.exe",
    "antigravity-server.exe",
)
LEGACY_DEFAULT_PROCS = (
    ("antigravity ide.exe",),
    ("antigravity ide.exe", "antigravity-tools.exe", "antigravity-server.exe"),
)
DEFAULT_PROC = DEFAULT_PROCS[0]
DEFAULT_PROC_TEXT = ", ".join(DEFAULT_PROCS)

# 连通性测试专用（复用配置但不启用 TUN、端口全部错开，避免和主实例抢端口）
TEST_MIXED_PORT = 17898
TEST_CTRL_PORT = 19098
TEST_DNS_PORT = 1055
PROBE_CFG = "probe.yaml"
TEST_TARGETS = (
    "https://www.gstatic.com/generate_204",
    "https://cp.cloudflare.com/generate_204",
)

# 目标进程需要访问的域名（用于 Google 账号登录、网页验证、扩展市场等）
SERVER_DOMAINS = [
    # Antigravity 本体与 AI 接口
    "antigravity.google",
    "antigravity.dev",
    "goog",
    "deepmind.google",
    "gemini.google.com",
    "aistudio.google.com",
    "cloudcode-pa.googleapis.com",
    "daily-cloudcode-pa.googleapis.com",
    "generativelanguage.googleapis.com",
    # Google 账号登录（OAuth / 登录态 / 同步 / 验证码）
    "accounts.google.com",
    "account.google.com",
    "myaccount.google.com",
    "oauth2.googleapis.com",
    "www.googleapis.com",
    "identitytoolkit.googleapis.com",
    "securetoken.googleapis.com",
    "googleapis.com",
    "google.com",
    "google.com.hk",
    "google.com.tw",
    "google.co.jp",
    "recaptcha.net",
    "withgoogle.com",
    "pki.goog",
    "1e100.net",
    # 静态资源 / 头像 / 用户内容
    "googleusercontent.com",
    "gstatic.com",
    "ggpht.com",
    "gvt1.com",
    "gvt2.com",
    "gvt3.com",
    "youtube.com",
    "ytimg.com",
    # 扩展市场 / 代码托管
    "open-vsx.org",
    "github.com",
    "githubusercontent.com",
    "githubassets.com",
]

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


# --------------------------------------------------------------------------
# 单实例与系统托盘
# --------------------------------------------------------------------------

def _read_instance_port():
    try:
        with open(INSTANCE_PORT_FILE, "r", encoding="utf-8") as f:
            p = int(f.read().strip())
            if 1 <= p <= 65535:
                return p
    except Exception:
        pass
    return INSTANCE_PORT


def notify_existing_instance():
    """若已有 AgyProxy 在运行，通知其显示主窗口并返回 True。"""
    ports = []
    p = _read_instance_port()
    ports.append(p)
    if INSTANCE_PORT not in ports:
        ports.append(INSTANCE_PORT)
    for port in ports:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5) as s:
                s.sendall(b"AGYPROXY_SHOW")
                resp = s.recv(32)
                if resp == b"AGYPROXY_OK":
                    return True
        except Exception:
            pass
    return False


class SingleInstanceServer:
    """单实例监听：阻止重复打开，并在收到唤醒请求时显示已运行的主窗口。"""

    def __init__(self, on_show):
        self.on_show = on_show
        self._sock = None
        self._mutex = None
        self._stop = False

    def start(self):
        try:
            self._mutex = ctypes.windll.kernel32.CreateMutexW(
                None, False, "Local\\AgyProxy_SingleInstance_Mutex"
            )
        except Exception:
            self._mutex = None

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        except Exception:
            pass
        try:
            srv.bind(("127.0.0.1", INSTANCE_PORT))
        except OSError:
            srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        srv.settimeout(0.5)
        self._sock = srv
        port = srv.getsockname()[1]
        try:
            os.makedirs(WORK_DIR, exist_ok=True)
            with open(INSTANCE_PORT_FILE, "w", encoding="utf-8") as f:
                f.write(str(port))
        except Exception:
            pass
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop and self._sock:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            try:
                data = conn.recv(64)
                if data.startswith(b"AGYPROXY_SHOW"):
                    conn.sendall(b"AGYPROXY_OK")
                    if self.on_show:
                        self.on_show()
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def stop(self):
        self._stop = True
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        try:
            if os.path.isfile(INSTANCE_PORT_FILE):
                os.remove(INSTANCE_PORT_FILE)
        except Exception:
            pass
        if self._mutex:
            try:
                ctypes.windll.kernel32.CloseHandle(self._mutex)
            except Exception:
                pass
            self._mutex = None


class WinTray:
    """原生 Windows 系统托盘图标（零外部依赖，支持右键菜单与运行状态切换）。"""

    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_USER = 0x0400
    WM_TRAY = WM_USER + 20
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x00000010
    LR_DEFAULTSIZE = 0x00000040

    TPM_LEFTALIGN = 0x0000
    TPM_BOTTOMALIGN = 0x0020
    TPM_RIGHTBUTTON = 0x0002
    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800

    ID_SHOW = 1001
    ID_TOGGLE_PROXY = 1002
    ID_LAUNCH_ALL = 1003
    ID_EXIT = 1004

    def __init__(self, on_show, on_toggle_proxy, on_launch_all, on_exit, is_running_fn):
        self.on_show = on_show
        self.on_toggle_proxy = on_toggle_proxy
        self.on_launch_all = on_launch_all
        self.on_exit = on_exit
        self.is_running_fn = is_running_fn
        self._hwnd = None
        self._hicon_off = None
        self._hicon_on = None
        self._running = False
        self._ready = threading.Event()
        self._wndproc_ref = None

        self._user32 = ctypes.windll.user32
        self._shell32 = ctypes.windll.shell32
        self._kernel32 = ctypes.windll.kernel32
        self._setup_ctypes()

    def _setup_ctypes(self):
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self._WNDPROC = WNDPROC

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
            ]

        self._WNDCLASSW = WNDCLASSW
        self._NOTIFYICONDATAW = NOTIFYICONDATAW

        self._user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._user32.DefWindowProcW.restype = LRESULT
        self._user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        self._user32.RegisterClassW.restype = wintypes.ATOM
        self._user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        self._user32.CreateWindowExW.restype = wintypes.HWND
        self._user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        self._user32.LoadImageW.restype = wintypes.HANDLE
        self._user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._user32.PostMessageW.restype = wintypes.BOOL
        self._shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self._shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    def start(self):
        t = threading.Thread(target=self._run, daemon=True)
        t.start()
        self._ready.wait(timeout=2.0)

    def _load_icon(self, path):
        if path and os.path.isfile(path):
            h = self._user32.LoadImageW(
                None, path, self.IMAGE_ICON, 0, 0, self.LR_LOADFROMFILE | self.LR_DEFAULTSIZE
            )
            if h:
                return h
        return self._user32.LoadIconW(None, 32512)

    def _nid(self, tip="AgyProxy"):
        nid = self._NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(self._NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = (self._hicon_on if self._running else self._hicon_off) or self._hicon_off
        nid.szTip = tip[:127]
        return nid

    def _run(self):
        hinst = self._kernel32.GetModuleHandleW(None)
        cls_name = "AgyProxyTrayWnd_%d" % os.getpid()

        def wndproc(hwnd, msg, wparam, lparam):
            if msg == self.WM_TRAY:
                ev = lparam & 0xFFFF
                if ev in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                    self.on_show()
                elif ev == self.WM_RBUTTONUP:
                    self._show_menu(hwnd)
                return 0
            if msg == self.WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == self.ID_SHOW:
                    self.on_show()
                elif cmd == self.ID_TOGGLE_PROXY:
                    self.on_toggle_proxy()
                elif cmd == self.ID_LAUNCH_ALL:
                    self.on_launch_all()
                elif cmd == self.ID_EXIT:
                    self.on_exit()
                return 0
            if msg == self.WM_DESTROY:
                self._user32.PostQuitMessage(0)
                return 0
            return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = self._WNDPROC(wndproc)
        wc = self._WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        self._user32.RegisterClassW(ctypes.byref(wc))

        self._hwnd = self._user32.CreateWindowExW(
            0, cls_name, "AgyProxyTray", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        self._hicon_off = self._load_icon(TRAY_OFF_ICO) or self._load_icon(LOGO_ICO)
        self._hicon_on = self._load_icon(TRAY_ON_ICO) or self._hicon_off

        nid = self._nid("AgyProxy - 未运行")
        self._shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid))
        self._ready.set()

        msg = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

    def _show_menu(self, hwnd):
        menu = self._user32.CreatePopupMenu()
        running = bool(self.is_running_fn())
        self._user32.AppendMenuW(menu, self.MF_STRING, self.ID_SHOW, "显示主界面")
        self._user32.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
        self._user32.AppendMenuW(
            menu, self.MF_STRING, self.ID_TOGGLE_PROXY,
            "停止代理" if running else "启动 TUN 代理",
        )
        self._user32.AppendMenuW(menu, self.MF_STRING, self.ID_LAUNCH_ALL, "一键启动 Antigravity")
        self._user32.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
        self._user32.AppendMenuW(menu, self.MF_STRING, self.ID_EXIT, "退出 AgyProxy")

        pt = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        self._user32.SetForegroundWindow(hwnd)
        self._user32.TrackPopupMenu(
            menu, self.TPM_LEFTALIGN | self.TPM_BOTTOMALIGN | self.TPM_RIGHTBUTTON,
            pt.x, pt.y, 0, hwnd, None,
        )
        self._user32.PostMessageW(hwnd, 0, 0, 0)
        self._user32.DestroyMenu(menu)

    def set_status(self, status_text):
        if not self._hwnd:
            return
        self._running = (status_text == "运行中")
        try:
            nid = self._nid("AgyProxy - %s" % status_text)
            self._shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def stop(self):
        if not self._hwnd:
            return
        try:
            nid = self._nid()
            self._shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
        try:
            self._user32.PostMessageW(self._hwnd, self.WM_DESTROY, 0, 0)
        except Exception:
            pass
        self._hwnd = None


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin():
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = ""
    else:
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            cand = exe[: -len("python.exe")] + "pythonw.exe"
            if os.path.exists(cand):
                exe = cand
        params = '"%s"' % os.path.abspath(__file__)
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, HERE, 1)
    except Exception:
        ret = 0
    if ret <= 32:
        # 用户点了「否」或提权失败，不提示的话双击 exe 就像没反应
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showwarning(
                "需要管理员权限",
                "AgyProxy 需要管理员权限才能创建 TUN 网卡。\n\n"
                "请在弹出的用户账户控制窗口点「是」；\n"
                "如果没有弹窗，请右键 AgyProxy.exe →「以管理员身份运行」。",
            )
            root.destroy()
        except Exception:
            pass


def enable_dpi_awareness():
    """开启 Windows 高分屏 DPI 感知，避免界面字体发糊。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def find_antigravity_shortcuts():
    """在桌面和开始菜单自动查找 Antigravity Tools 与 Antigravity IDE 的快捷方式。"""
    search_roots = []
    user_desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    public_desktop = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")
    user_start = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs")
    all_start = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Microsoft", "Windows", "Start Menu", "Programs")

    for d in (user_desktop, public_desktop, user_start, all_start):
        if d and os.path.isdir(d) and d not in search_roots:
            search_roots.append(d)

    tools_path = ""
    ide_path = ""
    for root in search_roots:
        for cur_dir, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.lower().endswith(".lnk"):
                    continue
                stem = os.path.splitext(fn)[0].strip().lower()
                full = os.path.join(cur_dir, fn)
                if not tools_path and any(k in stem for k in ("antigravity tools", "antigravity-tools", "antigravity_tools")):
                    tools_path = full
                if not ide_path and any(k in stem for k in ("antigravity ide", "antigravity-ide", "antigravity_ide")):
                    ide_path = full
            if tools_path and ide_path:
                return tools_path, ide_path
    return tools_path, ide_path


def find_core():
    """定位内核：只认工具自带 core/mihomo.exe。"""
    for path in (CORE_EXE, os.path.join(HERE, "mihomo.exe")):
        if os.path.isfile(path):
            return os.path.abspath(path)
    return ""


def port_in_use(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def _pid_on_port(port):
    """找出占用本地 TCP 端口的 PID（只查 LISTENING）。"""
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, encoding="mbcs", errors="replace",
            timeout=15, creationflags=CREATE_NO_WINDOW,
        ).stdout or ""
    except Exception:
        return None

    suffix = ":%d" % port
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(suffix) and parts[3].upper() == "LISTENING":
            if parts[4].isdigit():
                return int(parts[4])
    return None


def kill_pid(pid):
    """无条件强杀进程树。"""
    if not pid:
        return False
    try:
        r = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True, text=True, encoding="mbcs", errors="replace",
            timeout=15, creationflags=CREATE_NO_WINDOW,
        )
        return r.returncode == 0
    except Exception:
        return False


def cleanup_stale(log=None):
    """清理上次残留的内核进程（端口被占说明进程还活着）。"""
    killed = []
    for port in (MIXED_PORT, CTRL_PORT, TEST_MIXED_PORT, TEST_CTRL_PORT):
        pid = _pid_on_port(port)
        if pid and kill_pid(pid):
            killed.append(pid)
            if log:
                log("[清理] 已结束残留进程 PID=%d（端口 %d）" % (pid, port))
    if killed:
        time.sleep(1.2)
    return killed


def detect_foreign_tun():
    """检测是否已有其它 TUN 网卡（如 Clash Verge 的 Mihomo）。"""
    try:
        out = subprocess.run(
            ["netsh", "interface", "show", "interface"],
            capture_output=True, text=True, encoding="mbcs", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ).stdout or ""
    except Exception:
        return []
    hits = []
    for line in out.splitlines():
        low = line.lower()
        # AgyTun 是本工具自己的网卡，残留时由 cleanup_stale 处理，不算外部冲突
        if TUN_DEVICE.lower() in low:
            continue
        if any(k in low for k in ("mihomo", "clash", "tun", "wintun")):
            hits.append(line.strip())
    return hits


# --------------------------------------------------------------------------
# 代理配置解析
# --------------------------------------------------------------------------

NAME_KEY_RE = re.compile(r'''(?:^|[\s,{])["']?name["']?\s*:\s*''')


def _read_scalar(text, pos, flow=False):
    """从 pos 开始读一个 YAML 标量（支持引号；flow 写法下 , } 结束）。"""
    n = len(text)
    while pos < n and text[pos] in " \t":
        pos += 1
    if pos >= n:
        return ""
    ch = text[pos]

    if ch in "\"'":
        quote = ch
        i = pos + 1
        buf = []
        while i < n:
            c = text[i]
            if c == quote:
                # YAML 单引号里 '' 表示一个单引号
                if quote == "'" and i + 1 < n and text[i + 1] == quote:
                    buf.append(quote)
                    i += 2
                    continue
                break
            if c == "\\" and quote == '"' and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            buf.append(c)
            i += 1
        return "".join(buf)

    stop = ",}\n" if flow else "\n"
    i = pos
    while i < n and text[i] not in stop:
        i += 1
    return text[pos:i].strip()


def extract_names(block):
    """提取节点名，兼容块写法（- name: x）和 flow 写法（- { name: x, ... }）。"""
    block = block or ""
    names = []
    for m in NAME_KEY_RE.finditer(block):
        # 判断这个 name 是否落在 flow 映射的花括号里（决定逗号是不是结束符）
        line_start = block.rfind("\n", 0, m.start()) + 1
        prefix = block[line_start:m.start()]
        flow = prefix.count("{") > prefix.count("}")
        n = _read_scalar(block, m.end(), flow).strip()
        if n and n not in names:
            names.append(n)
    return names


def _strip_indent(lines):
    indents = [len(l) - len(l.lstrip()) for l in lines if l.strip()]
    cut = min(indents) if indents else 0
    return [l[cut:] if len(l) >= cut else l for l in lines]


def _proxy_from_url(text):
    """
    解析 scheme://user:pass@host:port
    手动切分而不是 urlparse，这样密码里含 @ : / 等字符也能正确解析。
    """
    m = re.match(r"^([A-Za-z0-9+.-]+)://(.*)$", text.strip())
    if not m:
        raise ValueError("代理地址格式不正确")
    scheme = m.group(1).lower()
    rest = m.group(2)

    # 去掉可能存在的路径部分
    rest = rest.split("/", 1)[0].split("?", 1)[0]

    username = password = ""
    if "@" in rest:
        cred, rest = rest.rsplit("@", 1)
        if ":" in cred:
            username, password = cred.split(":", 1)
        else:
            username = cred

    # IPv6 形如 [::1]:8080
    if rest.startswith("["):
        host, _, tail = rest.partition("]")
        host = host + "]"
        port_str = tail.lstrip(":")
    elif ":" in rest:
        host, _, port_str = rest.rpartition(":")
    else:
        host, port_str = rest, ""

    if not host:
        raise ValueError("代理地址缺少主机名")

    if scheme.startswith("socks"):
        typ = "socks5"
        default_port = 1080
    else:
        typ = "http"
        default_port = 7890

    try:
        port = int(port_str) if port_str else default_port
    except ValueError:
        raise ValueError("端口不是合法数字：%s" % port_str)

    host = host.strip("[]")
    name = "manual-%s-%s-%d" % (typ, host, port)
    # 名字重复时加序号，避免多行输入互相覆盖
    obj = {"name": name, "type": typ, "server": host, "port": port, "udp": True}
    if username:
        obj["username"] = unquote(username)
        obj["password"] = unquote(password)
    if scheme in ("https", "http+tls"):
        obj["tls"] = True

    body = "  - " + json.dumps(obj, ensure_ascii=False)
    return "proxies:\n" + body, [name]


def _proxy_from_block(text):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # 贴整份 Clash 配置时只取 proxies 段，别把 proxy-groups / rules 混进来
    block = _extract_proxies_block(text)
    if block:
        body = block.split(":", 1)[1]
    else:
        body = text.lstrip("\n")
        m = re.match(r"^[ \t]*proxies[ \t]*:", body)
        if m:
            body = body[m.end():]
    # 只去掉首尾空行，保留首行缩进，否则多行 YAML 的层级会被拉平
    text = body.strip("\n").rstrip()
    if not text.strip():
        raise ValueError("没有解析到节点")

    names = extract_names(text)
    if not names:
        raise ValueError("没有解析到节点名称（name 字段）")

    stripped = text.strip()
    if stripped.startswith("["):
        section = "proxies: " + stripped
    else:
        lines = [l for l in text.splitlines() if l.strip()]
        lines = _strip_indent(lines)
        if not lines[0].lstrip().startswith("-"):
            lines[0] = "- " + lines[0].lstrip()
        section = "proxies:\n" + "\n".join("  " + l for l in lines)

    return section, names


def parse_proxy_input(text):
    """返回 (proxies 段文本, 节点名列表)。支持 URL 或 mihomo proxies 片段。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("代理配置为空")
    if re.match(r"^(https?|socks5h?|socks4a?)://", raw, re.I):
        return _proxy_from_url(raw)
    return _proxy_from_block(text)


ISP_PROTOCOLS = ("socks5", "http", "https")


def build_isp_proxy_section(proto, host, port, username="", password=""):
    """根据 ISP 代理表单字段生成 mihomo proxies 配置段和节点名列表。"""
    proto = (proto or "socks5").strip().lower()
    if proto not in ISP_PROTOCOLS:
        raise ValueError("不支持的代理协议：%s" % proto)
    host = (host or "").strip().strip("[]")
    if not host:
        raise ValueError("请填写 ISP 代理的服务器地址")
    port_str = str(port or "").strip()
    if not port_str:
        raise ValueError("请填写 ISP 代理的端口")
    try:
        port_num = int(port_str)
    except ValueError:
        raise ValueError("端口必须是整数：%s" % port_str)
    if not (1 <= port_num <= 65535):
        raise ValueError("端口范围必须在 1~65535 之间")

    typ = "socks5" if proto == "socks5" else "http"
    name = "ISP-%s-%s-%d" % (proto, host, port_num)
    obj = {"name": name, "type": typ, "server": host, "port": port_num, "udp": True}
    user = (username or "").strip()
    pwd = password or ""
    if user:
        obj["username"] = user
        obj["password"] = pwd
    if proto == "https":
        obj["tls"] = True

    body = "  - " + json.dumps(obj, ensure_ascii=False)
    return "proxies:\n" + body, [name]


def parse_isp_quick_text(text):
    """
    智能解析常见的 ISP 代理格式，返回 (proto, host, port, username, password)。
    支持：
      - socks5://user:pass@host:port / http://... / https://...
      - host:port:user:pass
      - user:pass@host:port
      - host:port
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("输入为空")

    if re.match(r"^(https?|socks5h?|socks4a?)://", raw, re.I):
        m = re.match(r"^([A-Za-z0-9+.-]+)://(.*)$", raw)
        scheme = m.group(1).lower()
        rest = m.group(2).split("/", 1)[0].split("?", 1)[0]
        user = pwd = ""
        if "@" in rest:
            cred, rest = rest.rsplit("@", 1)
            if ":" in cred:
                user, pwd = cred.split(":", 1)
            else:
                user = cred
        host, port = _split_host_port(rest)
        proto = "socks5" if scheme.startswith("socks") else ("https" if scheme == "https" else "http")
        if not port:
            port = "1080" if proto == "socks5" else "7890"
        return proto, host.strip("[]"), str(port), unquote(user), unquote(pwd)

    if "@" in raw:
        cred, addr = raw.rsplit("@", 1)
        user, pwd = cred.split(":", 1) if ":" in cred else (cred, "")
        host, port = _split_host_port(addr)
        if not host or not port:
            raise ValueError("无法识别主机和端口")
        return "socks5", host.strip("[]"), str(port), user, pwd

    parts = raw.split(":")
    if len(parts) == 4 and parts[1].isdigit():
        return "socks5", parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3]
    if len(parts) == 2 and parts[1].isdigit():
        return "socks5", parts[0].strip(), parts[1].strip(), "", ""

    raise ValueError("无法识别的代理格式，请使用 socks5://user:pass@ip:port 或 ip:port:user:pass")


# --------------------------------------------------------------------------
# 订阅：订阅链接 -> 大量节点（Clash 配置 或 节点链接列表）
# --------------------------------------------------------------------------

SUB_UA = "clash-verge/v2.2.3"   # 多数机场见到 clash 系 UA 会直接返回 Clash 配置
SUB_MAX_NODES = 500


def _b64_decode(text):
    """宽容的 base64 解码：兼容 URL-safe、缺省 padding、换行。"""
    s = re.sub(r"\s+", "", text or "")
    s = s.replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)


def _b64_text(text):
    return _b64_decode(text).decode("utf-8", "replace")


def _split_host_port(text):
    """解析 host:port / [v6]:port。"""
    s = (text or "").strip().rstrip("/")
    if not s:
        raise ValueError("缺少服务器地址")
    if s.startswith("["):
        host, _, tail = s.partition("]")
        host = host[1:]
        port_str = tail.lstrip(":")
    elif ":" in s:
        host, _, port_str = s.rpartition(":")
    else:
        host, port_str = s, ""
    if not host:
        raise ValueError("缺少服务器地址")
    try:
        port = int(port_str) if port_str else 0
    except ValueError:
        raise ValueError("端口不是合法数字：%s" % port_str)
    return host.strip("[]"), port


def _qget(query, *keys):
    for k in keys:
        v = query.get(k)
        if v and v[0] not in ("", None):
            return v[0]
    return ""


def _truthy(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _ws_opts(host, path):
    opts = {"path": path or "/"}
    if host:
        opts["headers"] = {"Host": host}
    return opts


def _ss_plugin(plugin_text):
    """把 SIP003 plugin 参数翻译成 mihomo 的 plugin / plugin-opts。"""
    parts = [p for p in unquote(plugin_text or "").split(";") if p.strip()]
    if not parts:
        return None, None
    head = parts[0].strip().lower()
    opts, flags = {}, []
    for item in parts[1:]:
        if "=" in item:
            k, _, v = item.partition("=")
            opts[k.strip().lower()] = v.strip()
        else:
            flags.append(item.strip().lower())

    if head in ("obfs-local", "simple-obfs", "obfs"):
        po = {"mode": opts.get("obfs", "http")}
        if opts.get("obfs-host"):
            po["host"] = opts["obfs-host"]
        return "obfs", po

    if head == "v2ray-plugin":
        po = {"mode": opts.get("mode", "websocket")}
        if opts.get("host"):
            po["host"] = opts["host"]
        if opts.get("path"):
            po["path"] = opts["path"]
        if "tls" in flags or _truthy(opts.get("tls", "")):
            po["tls"] = True
        return "v2ray-plugin", po

    return None, None


def _obj_ss(uri):
    body = uri.split("://", 1)[1]
    name = ""
    if "#" in body:
        body, frag = body.split("#", 1)
        name = unquote(frag)

    plugin_text = ""
    if "?" in body:
        body, query = body.split("?", 1)
        plugin_text = _qget(parse_qs(query, keep_blank_values=True), "plugin")

    if "@" in body:
        cred, hostport = body.rsplit("@", 1)
        if ":" not in cred:
            cred = _b64_text(cred)
        method, _, password = cred.partition(":")
    else:
        cred, _, hostport = _b64_text(body).rpartition("@")
        method, _, password = cred.partition(":")

    host, port = _split_host_port(hostport)
    obj = {
        "type": "ss", "server": host, "port": port or 8388,
        "cipher": unquote(method), "password": unquote(password), "udp": True,
    }
    plugin, opts = _ss_plugin(plugin_text)
    if plugin:
        obj["plugin"] = plugin
        obj["plugin-opts"] = opts
    obj["name"] = name
    return obj


def _obj_ssr(uri):
    raw = _b64_text(uri.split("://", 1)[1])
    main, _, query = raw.partition("/?")
    parts = main.split(":")
    if len(parts) < 6:
        raise ValueError("SSR 链接格式不正确")
    host, port_str, protocol, method, obfs = parts[0], parts[1], parts[2], parts[3], parts[4]
    password = _b64_text(":".join(parts[5:]))

    params = {}
    for kv in query.split("&"):
        if "=" not in kv:
            continue
        k, _, v = kv.partition("=")
        try:
            params[k] = _b64_text(v)
        except Exception:
            params[k] = v

    obj = {
        "type": "ssr", "server": host, "port": int(port_str), "cipher": method,
        "password": password, "protocol": protocol, "obfs": obfs, "udp": True,
    }
    if params.get("protoparam"):
        obj["protocol-param"] = params["protoparam"]
    if params.get("obfsparam"):
        obj["obfs-param"] = params["obfsparam"]
    obj["name"] = params.get("remarks", "")
    return obj


def _obj_vmess(uri):
    body = uri.split("://", 1)[1]
    try:
        j = json.loads(_b64_text(body))
    except Exception:
        j = json.loads(unquote(body))
    if not isinstance(j, dict) or not j.get("add"):
        raise ValueError("vmess 内容不完整")

    net = str(j.get("net") or "tcp").lower()
    host = j.get("host") or ""
    path = j.get("path") or "/"

    obj = {
        "type": "vmess",
        "server": str(j["add"]).strip("[]"),
        "port": int(str(j.get("port") or 443)),
        "uuid": str(j.get("id") or ""),
        "alterId": int(str(j.get("aid") or 0)),
        "cipher": j.get("scy") or "auto",
        "udp": True,
    }

    if net == "ws":
        obj["network"] = "ws"
        obj["ws-opts"] = _ws_opts(host, path)
    elif net == "grpc":
        obj["network"] = "grpc"
        obj["grpc-opts"] = {"grpc-service-name": str(path).lstrip("/")}
    elif net in ("h2", "http"):
        obj["network"] = "h2"
        obj["h2-opts"] = {"path": path}
        if host:
            obj["h2-opts"]["host"] = [h for h in str(host).split(",") if h]

    if str(j.get("tls") or "").lower() in ("tls", "reality", "true", "1"):
        obj["tls"] = True
        sni = j.get("sni") or j.get("serverName") or host
        if sni:
            obj["servername"] = str(sni)
        alpn = j.get("alpn")
        if alpn:
            items = alpn.split(",") if isinstance(alpn, str) else alpn
            obj["alpn"] = [a for a in items if a]
        if j.get("fp"):
            obj["client-fingerprint"] = str(j["fp"])
        if _truthy(j.get("allowInsecure") or ""):
            obj["skip-cert-verify"] = True

    obj["name"] = str(j.get("ps") or "")
    return obj


def _obj_vless(uri):
    u = urlparse(uri)
    if not u.hostname:
        raise ValueError("vless 缺少服务器地址")
    q = parse_qs(u.query, keep_blank_values=True)
    net = (_qget(q, "type", "network") or "tcp").lower()

    obj = {
        "type": "vless", "server": u.hostname.strip("[]"), "port": int(u.port or 443),
        "uuid": unquote(u.username or ""), "udp": True,
    }

    if net == "ws":
        obj["network"] = "ws"
        obj["ws-opts"] = _ws_opts(_qget(q, "host"), _qget(q, "path") or "/")
    elif net == "grpc":
        obj["network"] = "grpc"
        obj["grpc-opts"] = {"grpc-service-name": _qget(q, "serviceName", "path")}
    elif net in ("h2", "http"):
        obj["network"] = "h2"
        obj["h2-opts"] = {"path": _qget(q, "path") or "/"}
        host = _qget(q, "host")
        if host:
            obj["h2-opts"]["host"] = [h for h in host.split(",") if h]

    sec = (_qget(q, "security") or "none").lower()
    if sec in ("tls", "reality", "xtls"):
        obj["tls"] = True
        sni = _qget(q, "sni", "peer")
        if sni:
            obj["servername"] = sni
        alpn = _qget(q, "alpn")
        if alpn:
            obj["alpn"] = [a for a in alpn.split(",") if a]
        fp = _qget(q, "fp")
        if fp:
            obj["client-fingerprint"] = fp
        elif sec == "reality":
            obj["client-fingerprint"] = "chrome"
        if sec == "reality":
            reality = {}
            if _qget(q, "pbk"):
                reality["public-key"] = _qget(q, "pbk")
            if _qget(q, "sid"):
                reality["short-id"] = _qget(q, "sid")
            if reality:
                obj["reality-opts"] = reality
        if _truthy(_qget(q, "allowInsecure", "insecure")):
            obj["skip-cert-verify"] = True

    flow = _qget(q, "flow")
    if flow:
        obj["flow"] = flow

    obj["name"] = unquote(u.fragment or "")
    return obj


def _obj_trojan(uri):
    u = urlparse(uri)
    if not u.hostname:
        raise ValueError("trojan 缺少服务器地址")
    q = parse_qs(u.query, keep_blank_values=True)
    net = (_qget(q, "type", "network") or "tcp").lower()

    obj = {
        "type": "trojan", "server": u.hostname.strip("[]"), "port": int(u.port or 443),
        "password": unquote(u.username or ""), "udp": True,
    }
    sni = _qget(q, "sni", "peer")
    if sni:
        obj["sni"] = sni
    alpn = _qget(q, "alpn")
    if alpn:
        obj["alpn"] = [a for a in alpn.split(",") if a]
    if _truthy(_qget(q, "allowInsecure", "insecure")):
        obj["skip-cert-verify"] = True

    if net == "ws":
        obj["network"] = "ws"
        obj["ws-opts"] = _ws_opts(_qget(q, "host"), _qget(q, "path") or "/")
    elif net == "grpc":
        obj["network"] = "grpc"
        obj["grpc-opts"] = {"grpc-service-name": _qget(q, "serviceName", "path")}

    obj["name"] = unquote(u.fragment or "")
    return obj


def _obj_hysteria2(uri):
    u = urlparse(uri)
    if not u.hostname:
        raise ValueError("hysteria2 缺少服务器地址")
    q = parse_qs(u.query, keep_blank_values=True)

    auth = unquote(u.username or "")
    if u.password:
        auth = "%s:%s" % (auth, unquote(u.password))

    obj = {
        "type": "hysteria2", "server": u.hostname.strip("[]"), "port": int(u.port or 443),
        "password": auth or _qget(q, "auth"), "udp": True,
    }
    sni = _qget(q, "sni", "peer")
    if sni:
        obj["sni"] = sni
    if _truthy(_qget(q, "insecure", "allowInsecure")):
        obj["skip-cert-verify"] = True
    if _qget(q, "obfs"):
        obj["obfs"] = _qget(q, "obfs")
        if _qget(q, "obfs-password", "obfsPassword"):
            obj["obfs-password"] = _qget(q, "obfs-password", "obfsPassword")
    if _qget(q, "pinSHA256"):
        obj["fingerprint"] = _qget(q, "pinSHA256")
    obj["name"] = unquote(u.fragment or "")
    return obj


def _obj_tuic(uri):
    u = urlparse(uri)
    if not u.hostname:
        raise ValueError("tuic 缺少服务器地址")
    q = parse_qs(u.query, keep_blank_values=True)

    obj = {
        "type": "tuic", "server": u.hostname.strip("[]"), "port": int(u.port or 443),
        "uuid": unquote(u.username or ""), "password": unquote(u.password or ""),
        "udp": True,
    }
    sni = _qget(q, "sni", "peer")
    if sni:
        obj["sni"] = sni
    alpn = _qget(q, "alpn")
    if alpn:
        obj["alpn"] = [a for a in alpn.split(",") if a]
    if _qget(q, "congestion_control", "congestion-controller"):
        obj["congestion-controller"] = _qget(q, "congestion_control", "congestion-controller")
    if _qget(q, "udp_relay_mode", "udp-relay-mode"):
        obj["udp-relay-mode"] = _qget(q, "udp_relay_mode", "udp-relay-mode")
    if _truthy(_qget(q, "allow_insecure", "insecure")):
        obj["skip-cert-verify"] = True
    obj["name"] = unquote(u.fragment or "")
    return obj


def _obj_simple(uri):
    """http / socks 这类简单协议，复用已有解析逻辑。"""
    section, _names = _proxy_from_url(uri)
    body = section.split(":", 1)[1].strip()
    return json.loads(body[1:].strip())


def _obj_from_uri(uri):
    low = uri.lower()
    if low.startswith("ssr://"):
        return _obj_ssr(uri)
    if low.startswith("ss://"):
        return _obj_ss(uri)
    if low.startswith("vmess://"):
        return _obj_vmess(uri)
    if low.startswith("vless://"):
        return _obj_vless(uri)
    if low.startswith("trojan://"):
        return _obj_trojan(uri)
    if low.startswith(("hysteria2://", "hy2://")):
        return _obj_hysteria2(uri)
    if low.startswith("tuic://"):
        return _obj_tuic(uri)
    if low.startswith(("http://", "https://", "socks://", "socks4://",
                       "socks5://", "socks5h://")):
        return _obj_simple(uri)
    raise ValueError("暂不支持的协议 %s" % uri.split("://", 1)[0])


def parse_share_links(text, log=None):
    """逐行解析 ss/vmess/trojan/... 链接，返回 mihomo 节点对象列表。"""
    objs = []
    seen = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "://" not in line:
            continue
        try:
            obj = _obj_from_uri(line)
        except Exception as e:
            if log:
                log("[订阅] 跳过无法解析的节点 %s（%s）" % (line[:48], e))
            continue
        if not obj:
            continue
        name = str(obj.get("name") or "").strip()
        if not name:
            name = "%s-%s-%s" % (obj.get("type"), obj.get("server"), obj.get("port"))
        if name in seen:
            seen[name] += 1
            name = "%s #%d" % (name, seen[name])
        else:
            seen[name] = 1
        obj["name"] = name
        obj.setdefault("udp", True)
        objs.append(obj)
    return objs


def _extract_proxies_block(text):
    """从完整 Clash 配置里抽出 proxies: 段；不是 YAML 则返回空串。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^proxies\s*:", line):
            start = i
            break

    if start is None:
        stripped = [l for l in lines if l.strip()]
        if stripped and stripped[0].lstrip().startswith("-") and "type:" in text:
            return "proxies:\n" + "\n".join(stripped)
        return ""

    inline = lines[start].split(":", 1)[1].strip()
    if inline:
        return "proxies: " + inline

    body = []
    for line in lines[start + 1:]:
        if not line.strip():
            body.append(line)
            continue
        if not line[0].isspace():
            break
        body.append(line)
    while body and not body[-1].strip():
        body.pop()
    if not body:
        return ""
    return "proxies:\n" + "\n".join(body)


def parse_subscription(text, log=None):
    """订阅文本 -> (proxies 段文本, 节点名列表)。"""
    raw = (text or "").strip().lstrip("\ufeff")
    if not raw:
        raise ValueError("订阅内容为空")
    if raw.lower().startswith(("<!doctype", "<html", "<?xml")):
        raise ValueError("订阅返回的是网页，链接可能已失效或缺少 token")

    block = _extract_proxies_block(raw)
    if block:
        try:
            section, names = _proxy_from_block(block)
        except Exception:
            names = []
        if names:
            return section, names

    if "://" not in raw:
        try:
            decoded = _b64_text(raw).strip().lstrip("\ufeff")
        except Exception:
            decoded = ""
        if decoded:
            block = _extract_proxies_block(decoded)
            if block:
                try:
                    section, names = _proxy_from_block(block)
                except Exception:
                    names = []
                if names:
                    return section, names
            raw = decoded

    if "://" in raw:
        objs = parse_share_links(raw, log)
        if not objs:
            raise ValueError("订阅里没有解析到可用节点")
        if len(objs) > SUB_MAX_NODES:
            if log:
                log("[订阅] 节点过多（%d 个），只保留前 %d 个" % (len(objs), SUB_MAX_NODES))
            objs = objs[:SUB_MAX_NODES]
        section = "proxies:\n" + "\n".join(
            "  - " + json.dumps(o, ensure_ascii=False) for o in objs)
        return section, [o["name"] for o in objs]

    raise ValueError("无法识别的订阅格式（既不是 Clash 配置，也不是节点链接列表）")


def _unquote_yaml(value):
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _read_yaml_list(text, key):
    """取 YAML 里某个 key 的列表值（支持 [a, b] 与换行 - 两种写法）。"""
    m = re.search(r'''^([ \t]*)[\"']?%s[\"']?\s*:(.*)$''' % re.escape(key), text or "", re.M)
    if not m:
        return []
    indent = len(m.group(1))
    rest = m.group(2).strip()
    if rest.startswith("["):
        inner = rest[1:rest.rfind("]")] if "]" in rest else rest[1:]
        items = [_unquote_yaml(x) for x in inner.split(",")] if inner.strip() else []
    elif rest:
        items = [_unquote_yaml(rest)]
    else:
        items = []
        for line in text[m.end():].split("\n"):
            if not line.strip():
                continue
            if len(line) - len(line.lstrip()) <= indent:
                break
            s = line.strip()
            if not s.startswith("-"):
                break
            items.append(_unquote_yaml(s[1:]))
    return [i for i in items if i]


def _read_yaml_block(text, key):
    """取 YAML 里某个顶层段的原文（用于 hosts 这种键值段）。"""
    m = re.search(r'''^([ \t]*)[\"']?%s[\"']?\s*:\s*$''' % re.escape(key), text or "", re.M)
    if not m:
        return ""
    indent = len(m.group(1))
    lines = []
    for line in text[m.end():].split("\n"):
        if not line.strip():
            continue
        if len(line) - len(line.lstrip()) <= indent:
            break
        lines.append(line)
    return "\n".join(lines)


def extract_dns_settings(text):
    """
    从订阅/整份配置里取出与「解析节点域名」有关的设置。
    不少机场的节点域名只能用机场自己的 DoH 解析，系统 DNS 查不到。
    """
    out = {}
    psn = _read_yaml_list(text, "proxy-server-nameserver")
    if psn:
        out["proxy-server-nameserver"] = psn
    hosts = _read_yaml_block(text, "hosts")
    if hosts and re.search(r"[\w.-]+\s*:", hosts):
        out["hosts"] = "hosts:\n" + hosts
    return out


def _fetch_raw(url, proxy_url=""):
    req = Request(url, headers={"User-Agent": SUB_UA, "Accept": "*/*"})
    if proxy_url and proxy_url.lower().startswith(("http://", "https://")):
        opener = build_opener(ProxyHandler({"http": proxy_url, "https": proxy_url}))
        with opener.open(req, timeout=30) as resp:
            return resp.read()
    with urlopen(req, timeout=30) as resp:
        return resp.read()


def fetch_subscription(url, log=None, proxy_url=""):
    """下载订阅内容（不做解析）。直连失败时如果填了 HTTP 前置代理就再试一次。"""
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("订阅地址必须以 http:// 或 https:// 开头")
    if log:
        log("[订阅] 请求 %s" % url)

    data = None
    try:
        data = _fetch_raw(url)
    except Exception as e:
        proxy_url = (proxy_url or "").strip()
        if not proxy_url.lower().startswith(("http://", "https://")):
            raise
        if log:
            log("[订阅] 直连失败（%s），改走 %s 重试" % (e, proxy_url))
        data = _fetch_raw(url, proxy_url)

    if not data:
        raise ValueError("订阅返回空内容")
    for enc in ("utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


# --------------------------------------------------------------------------
# 前置代理（链式 / dialer-proxy）
# --------------------------------------------------------------------------

FRONT_NAME = "__front"

FRONT_DIRECT = "直连"
FRONT_SYSTEM = "系统代理"
FRONT_CUSTOM = "自定义"
FRONT_MODES = (FRONT_DIRECT, FRONT_SYSTEM, FRONT_CUSTOM)


def get_system_proxy():
    """读取 Windows 当前系统代理，返回 http://host:port；未开启则返回空串。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
        server, _ = winreg.QueryValueEx(key, "ProxyServer")
        winreg.CloseKey(key)
    except Exception:
        return ""

    server = (server or "").strip()
    if not enabled or not server:
        return ""

    # 形如 http=127.0.0.1:19828;https=127.0.0.1:19828
    if "=" in server:
        for part in server.split(";"):
            k, _, v = part.partition("=")
            if k.strip().lower() in ("http", "https"):
                server = v.strip()
                break
        else:
            server = ""

    server = server.strip().strip("/")
    if not server:
        return ""
    if "://" not in server:
        server = "http://" + server
    return server


def _front_object(front_url):
    """把前置代理解析成一个节点对象。"""
    section, names = parse_proxy_input(front_url)
    body = section[len("proxies:"):].strip()

    if body.startswith("["):
        obj = json.loads(body)[0]
    else:
        first = body.splitlines()[0].strip()
        if first.startswith("-"):
            first = first[1:].strip()
        obj = json.loads(first)

    obj["name"] = FRONT_NAME
    obj.pop("dialer-proxy", None)
    return obj

def _inject_yaml_field(lines, field_line):
    """在每个顶层 YAML 列表项的末尾插入一行字段。"""
    indents = [len(l) - len(l.lstrip()) for l in lines if l.strip()]
    if not indents:
        return lines
    base = min(indents)
    starts = [i for i, l in enumerate(lines)
              if l.strip().startswith("-") and (len(l) - len(l.lstrip())) == base]
    if not starts:
        return lines

    ends = [s - 1 for s in starts[1:]] + [len(lines) - 1]
    out = list(lines)
    for s, e in reversed(list(zip(starts, ends))):
        if out[s].strip()[1:].strip().startswith("{"):
            # flow 写法 "- { ... }"：新字段必须塞进花括号里，否则 YAML 层级会错
            idx = e
            while idx > s and not out[idx].rstrip().endswith("}"):
                idx -= 1
            if out[idx].rstrip().endswith("}"):
                out[idx] = out[idx].rstrip()[:-1].rstrip() + ", " + field_line + " }"
                continue
        out.insert(e + 1, " " * (base + 2) + field_line)
    return out


def _rebuild_proxies(section, front_obj=None, dialer=None):
    """重建 proxies 段：可选追加前置节点，并给已有节点注入 dialer-proxy。"""
    body = section[len("proxies:"):]
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip("\n").rstrip()
    plain = body.strip()
    objects = None

    if plain.startswith("["):
        try:
            objects = json.loads(plain)
        except Exception:
            objects = None

    if objects is None:
        lines = [l for l in body.splitlines() if l.strip()]
        if lines and all(l.strip().startswith("-") and "{" in l for l in lines):
            try:
                objects = [json.loads(l.strip()[1:].strip()) for l in lines]
            except Exception:
                objects = None

    # 情况一：能完全按对象处理（最可靠）
    if objects is not None:
        out = []
        if front_obj:
            out.append("  - " + json.dumps(front_obj, ensure_ascii=False))
        for o in objects:
            if dialer:
                o["dialer-proxy"] = dialer
            out.append("  - " + json.dumps(o, ensure_ascii=False))
        return "proxies:\n" + "\n".join(out)

    # 情况二：多行 YAML，按缩进插入
    lines = [l for l in body.splitlines() if l.strip()]
    lines = _strip_indent(lines)
    if not lines[0].lstrip().startswith("-"):
        lines[0] = "- " + lines[0].lstrip()
    lines = ["  " + l for l in lines]

    if dialer:
        lines = _inject_yaml_field(lines, "dialer-proxy: " + json.dumps(dialer, ensure_ascii=False))
    if front_obj:
        lines.insert(0, "  - " + json.dumps(front_obj, ensure_ascii=False))

    return "proxies:\n" + "\n".join(lines)


# --------------------------------------------------------------------------
# 内核与数据文件
# --------------------------------------------------------------------------

def _download(url, dst):
    req = Request(url, headers={"User-Agent": "AgyProxy/1.0"})
    tmp = dst + ".part"
    with urlopen(req, timeout=60) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dst)


def download_core(log=None):
    """下载 mihomo 内核到 exe 旁边的 core/（打包版的内置目录是只读的）。"""
    os.makedirs(EXTERNAL_CORE_DIR, exist_ok=True)
    target = os.path.join(EXTERNAL_CORE_DIR, "mihomo.exe")
    zip_path = os.path.join(EXTERNAL_CORE_DIR, "mihomo.zip")
    if log:
        log("[下载] 内核 %s" % CORE_URL)
    _download(CORE_URL, zip_path)

    with zipfile.ZipFile(zip_path) as z:
        exe_name = next((n for n in z.namelist() if n.lower().endswith(".exe")), None)
        if not exe_name:
            raise RuntimeError("压缩包内没有可执行文件")
        with z.open(exe_name) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)

    try:
        os.remove(zip_path)
    except OSError:
        pass
    if not os.path.isfile(target):
        raise RuntimeError("内核解压失败")
    return target


def download_geo(log=None):
    """补齐 exe 旁边 core/ 下的 GeoIP / GeoSite 数据。"""
    os.makedirs(EXTERNAL_CORE_DIR, exist_ok=True)
    for name in GEO_FILES:
        dst = os.path.join(EXTERNAL_CORE_DIR, name)
        if os.path.isfile(dst) and os.path.getsize(dst) > 1024:
            continue
        if log:
            log("[下载] %s" % (GEO_BASE + name))
        _download(GEO_BASE + name, dst)


def ensure_geo_files():
    """把 core/ 下的 GeoIP / GeoSite 数据库同步到运行目录。返回 (有geoip, 有geosite)。"""
    os.makedirs(WORK_DIR, exist_ok=True)
    for name in GEO_FILES:
        src = os.path.join(CORE_DIR, name)
        dst = os.path.join(WORK_DIR, name)
        if not os.path.isfile(src):
            continue
        try:
            if not os.path.isfile(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
                shutil.copy2(src, dst)
        except OSError:
            pass
    has_geoip = os.path.isfile(os.path.join(WORK_DIR, "geoip.dat"))
    has_geosite = os.path.isfile(os.path.join(WORK_DIR, "geosite.dat"))
    return has_geoip, has_geosite


AUTO_GROUP = "AUTO"
AUTO_MIN_NODES = 8


def default_choice(names, prefer=""):
    """启动时实际会用的节点（用于日志与界面提示）。"""
    if prefer and prefer in names:
        return prefer
    if len(names) > AUTO_MIN_NODES:
        name = AUTO_GROUP
        while name in names:
            name += "2"
        return name
    return names[0] if names else ""


DEFAULT_PROXY_DNS = (
    "https://doh.pub/dns-query",
    "https://dns.alidns.com/dns-query",
)


def build_config(section, names, proc_names, include_domains, has_geosite,
                 for_test=False, front_url="", prefer="", sub_dns=None):
    if (front_url or "").strip():
        front_obj = _front_object(front_url)
        section = _rebuild_proxies(section, front_obj, FRONT_NAME)

    sub_dns = sub_dns or {}

    L = []
    add = L.append

    mixed = TEST_MIXED_PORT if for_test else MIXED_PORT
    ctrl = TEST_CTRL_PORT if for_test else CTRL_PORT

    add("# Generated by AgyProxy" + (" (probe)" if for_test else ""))
    add("mixed-port: %d" % mixed)
    add("allow-lan: false")
    add("bind-address: 127.0.0.1")
    add("mode: rule")
    add("log-level: info")
    add("ipv6: false")
    add("find-process-mode: always")
    add("external-controller: 127.0.0.1:%d" % ctrl)
    add("geodata-mode: true")
    add("geodata-loader: memconservative")
    add("geo-auto-update: false")
    add("unified-delay: true")
    add("tcp-concurrent: true")
    add("")

    add("dns:")
    add("  enable: true")
    add("  ipv6: false")
    add("  listen: 127.0.0.1:%d" % (TEST_DNS_PORT if for_test else DNS_PORT))
    add("  enhanced-mode: fake-ip")
    add("  fake-ip-range: 198.19.0.1/16")
    add("  fake-ip-filter:")
    # 国内常用站点直接走系统 DNS，避免被 fake-ip + 境外 DNS policy 拖慢/解析失败
    for d in ("*.lan", "*.local", "+.msftconnecttest.com", "+.msftncsi.com",
              "localhost.ptlogin2.qq.com", "+.cn.bing.com", "+.bing.com",
              "+.baidu.com", "+.qq.com", "+.taobao.com", "+.jd.com"):
        add("    - '%s'" % d)
    add("  default-nameserver:")
    add("    - 223.5.5.5")
    add("    - 119.29.29.29")
    add("  nameserver:")
    add("    - https://doh.pub/dns-query")
    add("    - https://dns.alidns.com/dns-query")
    # 注意：这里不再设置 geosite:geolocation-!cn -> 1.1.1.1/8.8.8.8。
    # 那会把 cn.bing.com 等国内可直连的域名也归到境外 DNS，国内直连时经常超时，
    # 导致浏览器打不开。fake-ip 模式下规则按域名匹配，代理侧会做远端解析，
    # 本地只需要一个能快速响应的 DNS 即可。
    # 节点域名必须用机场自带的 DNS 解析（订阅里通常写死了私有 DoH）
    proxy_dns = sub_dns.get("proxy-server-nameserver") or list(DEFAULT_PROXY_DNS)
    add("  proxy-server-nameserver:")
    for u in proxy_dns:
        add("    - " + json.dumps(u, ensure_ascii=False))
    add("")

    if sub_dns.get("hosts"):
        add(sub_dns["hosts"])
        add("")

    add("tun:")
    add("  enable: %s" % ("false" if for_test else "true"))
    add("  device: %s" % TUN_DEVICE)
    add("  stack: system")
    add("  auto-route: true")
    add("  auto-detect-interface: true")
    add("  dns-hijack:")
    add("    - any:53")
    add("  strict-route: false")
    add("  mtu: 1500")
    add("  route-exclude-address:")
    for cidr in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12",
                 "192.168.0.0/16", "169.254.0.0/16", "224.0.0.0/4"):
        add("    - %s" % cidr)
    add("")

    add(section)
    add("")

    add("proxy-groups:")
    auto = len(names) > AUTO_MIN_NODES
    auto_name = AUTO_GROUP
    while auto_name in names:
        auto_name += "2"
    # 订阅里真有可能出现叫 PROXY 的节点，重名会让内核认为分组自引用
    group = "PROXY"
    while group in names:
        group += "2"

    order = list(names)
    if auto:
        # 节点很多（典型是订阅）时额外给一个自动测速分组，省得在一堆节点里手挑
        add("  - name: %s" % auto_name)
        add("    type: url-test")
        add("    url: %s" % TEST_TARGETS[0])
        add("    interval: 300")
        add("    tolerance: 50")
        add("    lazy: true")
        add("    proxies:")
        for n in order:
            add("      - " + json.dumps(n, ensure_ascii=False))
        add("")

    # select 组默认用第一个：界面上点选了具体节点就把它排到最前（盖过 AUTO 默认）
    items = ([auto_name] if auto else []) + [n for n in order if n != auto_name]
    if prefer and prefer != auto_name and prefer in items:
        items.remove(prefer)
        items.insert(0, prefer)

    add("  - name: %s" % group)
    add("    type: select")
    add("    proxies:")
    for n in items:
        add("      - " + json.dumps(n, ensure_ascii=False))
    add("")

    add("rules:")
    for p in proc_names:
        add("  - PROCESS-NAME,%s,%s" % (p, group))
    # 兜底按安装路径匹配 Antigravity IDE / Antigravity Tools / .gemini 下的所有子进程
    add(r"  - PROCESS-PATH-REGEX,(?i).*[/\\]Antigravity( IDE| Tools)?[/\\].*,%s" % group)
    add(r"  - PROCESS-PATH-REGEX,(?i).*[/\\]\.gemini[/\\]bin[/\\].*,%s" % group)
    if include_domains:
        # 屏蔽 Google 系 QUIC (UDP 443)，强制浏览器走 TCP TLS 代理，避免谷歌账号网页加载卡顿/半残
        if has_geosite:
            add("  - AND,((NETWORK,UDP),(DST-PORT,443),(GEOSITE,google)),REJECT")
        for qd in ("google.com", "googleapis.com", "gstatic.com", "googleusercontent.com"):
            add("  - AND,((NETWORK,UDP),(DST-PORT,443),(DOMAIN-SUFFIX,%s)),REJECT" % qd)
        if has_geosite:
            add("  - GEOSITE,google,%s" % group)
            add("  - GEOSITE,github,%s" % group)
        for d in SERVER_DOMAINS:
            add("  - DOMAIN-SUFFIX,%s,%s" % (d, group))
    add("  - GEOIP,CN,DIRECT")
    add("  - MATCH,DIRECT")

    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------
# 连通性测试
# --------------------------------------------------------------------------

SERVER_RE = re.compile(r'''["']?server["']?\s*:\s*["']?([^\s"',}\]]+)''')
PORT_RE = re.compile(r'''["']?port["']?\s*:\s*["']?(\d+)''')

ENDPOINT_OK = "ok"
ENDPOINT_DNS = "dns"
ENDPOINT_TCP = "tcp"


def extract_endpoints(section):
    """从 proxies 段粗略提取 {节点名: (server, port)}，用于连通性预检。"""
    body = section.split(":", 1)[1] if section.startswith("proxies") else section
    items, cur = [], []
    for line in body.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        if line.lstrip().startswith("-"):
            if cur:
                items.append(cur)
            cur = [line]
        elif cur:
            cur.append(line)
    if cur:
        items.append(cur)

    out = {}
    for item in items:
        text = "\n".join(item)
        names = extract_names(text)
        m = SERVER_RE.search(text)
        if not names or not m:
            continue
        p = PORT_RE.search(text)
        out[names[0]] = (m.group(1).strip("[]"), int(p.group(1)) if p else 443)
    return out


def _dns_query_bytes(name, qtype=1):
    header = struct.pack(">HHHHHH", 0x2F2F, 0x0100, 1, 0, 0, 0)
    parts = [p.encode("ascii", "ignore") for p in (name or "").split(".") if p]
    q = b"".join(bytes([len(p)]) + p for p in parts) + b"\x00"
    return header + q + struct.pack(">HH", qtype, 1)


def _dns_parse_a(buf):
    if len(buf) < 12:
        return []
    _tid, _flags, qd, an = struct.unpack(">HHHH", buf[:8])
    pos, ips = 12, []
    try:
        for _ in range(qd):
            while buf[pos]:
                pos += buf[pos] + 1
            pos += 5
        for _ in range(an):
            if buf[pos] & 0xC0 == 0xC0:
                pos += 2
            else:
                while buf[pos]:
                    pos += buf[pos] + 1
                pos += 1
            rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", buf[pos:pos + 10])
            pos += 10
            data = buf[pos:pos + rdlen]
            pos += rdlen
            if rtype == 1 and rdlen == 4:
                ips.append("%d.%d.%d.%d" % tuple(data))
    except Exception:
        pass
    return ips


def doh_endpoints(urls):
    """把 DoH URL 列表转成 (host, port, path)。"""
    out = []
    for u in urls or []:
        try:
            p = urlparse(u)
        except Exception:
            continue
        if p.scheme != "https" or not p.hostname:
            continue
        out.append((p.hostname, p.port or 443, p.path or "/dns-query"))
    return out


def _doh_query(endpoint, name, timeout=6.0):
    """向 DoH（wire 格式）查 A 记录。IP 直连的 DoH 不校验证书。"""
    host, port, path = endpoint
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
        try:
            host = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        except Exception:
            return []
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    sock = None
    try:
        body = _dns_query_bytes(name)
        req = ("POST %s HTTP/1.1\r\nHost: %s:%d\r\nContent-Type: application/dns-message\r\n"
               "Accept: application/dns-message\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
               % (path, host, port, len(body)))
        sock = socket.create_connection((host, port), timeout=timeout)
        sock = ctx.wrap_socket(sock, server_hostname=host)
        sock.settimeout(timeout)
        sock.sendall(req.encode() + body)
        buf = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
    except Exception:
        return []
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    head, _, payload = buf.partition(b"\r\n\r\n")
    if b" 200 " not in head.split(b"\r\n", 1)[0]:
        return []
    return _dns_parse_a(payload)


class _HostResolver:
    """系统 DNS 优先，失败或连不上时再问机场自带 DoH。"""

    def __init__(self, endpoints=None):
        self.endpoints = endpoints or []
        self._cache = {}
        self._lock = threading.Lock()
        self.doh_used = 0

    def system(self, host):
        try:
            infos = socket.getaddrinfo(host, 0, socket.AF_UNSPEC, socket.SOCK_STREAM)
            return [i[4][0] for i in infos]
        except Exception:
            return []

    def via_doh(self, host):
        with self._lock:
            cached = self._cache.get(host)
        if cached is not None:
            return cached
        ips = []
        for ep in self.endpoints:
            ips = _doh_query(ep, host)
            if ips:
                break
        with self._lock:
            self._cache[host] = ips
            if ips:
                self.doh_used += 1
        return ips


def _tcp_test(ips, port, timeout):
    err = ""
    for ip in ips:
        s = socket.socket(socket.AF_INET if ":" not in ip else socket.AF_INET6, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect((ip, port))
            return True, ip
        except Exception as e:
            err = str(e)
        finally:
            try:
                s.close()
            except Exception:
                pass
    return False, err


def check_endpoints(endpoints, log=None, timeout=4.0, doh_urls=None):
    """并发检查节点服务器能否解析 / 建立 TCP。返回 {节点名: (状态, 说明)}。"""
    resolver = _HostResolver(doh_endpoints(doh_urls))

    def one(item):
        name, (host, port) = item
        ips = resolver.system(host)
        if ips:
            ok, info = _tcp_test(ips, port, timeout)
            if ok:
                return name, (ENDPOINT_OK, info)
            err = info
        else:
            err = ""

        # 系统 DNS 查不到或连不上，再试机场自己的 DoH
        if resolver.endpoints:
            doh_ips = resolver.via_doh(host)
            if doh_ips:
                ok, info = _tcp_test(doh_ips, port, timeout)
                if ok:
                    return name, (ENDPOINT_OK, info)
                err = info

        if not ips and not err:
            return name, (ENDPOINT_DNS, "域名解析失败 %s（系统 DNS 和机场 DNS 都解析不到）" % host)
        if not ips:
            return name, (ENDPOINT_DNS, "域名解析失败 %s" % host)
        return name, (ENDPOINT_TCP, "服务器连不上 %s:%s（%s）" % (host, port, err or "超时"))

    if not endpoints:
        return {}
    items = list(endpoints.items())
    workers = min(12, len(items))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        result = list(ex.map(one, items))
    if resolver.doh_used and log:
        log("[测试] 其中 %d 个节点的域名只能靠机场自带 DNS 解析" % resolver.doh_used)
    return dict(result)


def _query_delay(name, target, timeout_ms=6000):
    """调用内核 delay API，测某个节点到目标站点的延迟。"""
    url = ("http://127.0.0.1:%d/proxies/%s/delay?timeout=%d&url=%s"
           % (TEST_CTRL_PORT, quote(name, safe=""), timeout_ms, quote(target, safe="")))
    try:
        with urlopen(url, timeout=timeout_ms / 1000.0 + 5) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        delay = data.get("delay")
        if isinstance(delay, int) and delay > 0:
            return True, delay
        return False, str(data.get("message") or data)
    except HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8", "replace"))
            return False, str(body.get("message") or body)
        except Exception:
            return False, "HTTP %s" % e.code
    except Exception as e:
        return False, str(e)


def _wait_controller(proc, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urlopen("http://127.0.0.1:%d/version" % TEST_CTRL_PORT, timeout=1) as r:
                r.read()
            return True
        except Exception:
            time.sleep(0.25)
    return False


def probe_nodes(core, probe_cfg_path, names, log=None, timeout_ms=6000,
                sequential=False, stop_on_ok=False, cancel=None):
    """
    启动一个临时内核（不启用 TUN），测试各节点连通性。
    sequential=True  按列表顺序逐个测（不再并发）
    stop_on_ok=True  遇到第一个可用节点就停止（配合 sequential 使用）
    cancel            threading.Event，置位后在下一个节点前中断
    返回 [(节点名, 是否可用, 延迟或错误信息)]，只包含实际测过的节点。
    """
    proc = None
    probe_log = os.path.join(WORK_DIR, "probe.log")
    results = []
    try:
        with open(probe_log, "w", encoding="utf-8", errors="replace") as lf:
            proc = subprocess.Popen(
                [core, "-d", WORK_DIR, "-f", probe_cfg_path],
                cwd=WORK_DIR, stdout=lf, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
            )

            if not _wait_controller(proc):
                tail = ""
                try:
                    with open(probe_log, "r", encoding="utf-8", errors="replace") as f:
                        tail = f.read().strip()
                except OSError:
                    pass
                if tail and log:
                    log("[测试] " + tail.replace("\n", " | ")[-400:])
                msg = "测试实例启动失败（端口占用或配置错误）"
                return [(n, False, msg) for n in names]

        def one(name):
            ok, info = False, "目标不可达"
            for target in TEST_TARGETS:
                ok, info = _query_delay(name, target, timeout_ms)
                if ok:
                    if log:
                        log("[测试] %s  ✓  %d ms" % (name, info))
                    break
                if "An error occurred" in str(info):
                    info = "连接失败（认证失败 / 节点不可达 / 协议不匹配）"
                if log:
                    log("[测试] %s  ✗  %s" % (name, info))
            return (name, ok, info)

        if sequential:
            for n in names:
                if cancel is not None and cancel.is_set():
                    if log:
                        log("[测试] 已取消")
                    break
                r = one(n)
                results.append(r)
                if stop_on_ok and r[1]:
                    break
            return results

        # 订阅动辄几十上百个节点，串行太慢，这里并发测试
        workers = min(8, max(1, len(names)))
        if workers <= 1:
            results = [one(n) for n in names]
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                results = list(ex.map(one, names))
        return results
    finally:
        if proc and proc.poll() is None:
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            except Exception:
                pass
            for _ in range(20):
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

class AgyProxyApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("920x860")
        self.minsize(780, 720)
        self.configure(bg="#F3F5F9")

        self.proc = None
        self._queue = queue.Queue()
        self.core_var = tk.StringVar(value="")
        self.proc_var = tk.StringVar(value=DEFAULT_PROC_TEXT)
        self.domains_var = tk.BooleanVar(value=True)
        self.front_var = tk.StringVar(value="")
        self.front_mode_var = tk.StringVar(value=FRONT_DIRECT)

        # 代理方式 2 选 1：isp / sub
        self.proxy_mode_var = tk.StringVar(value="isp")
        self.isp_proto_var = tk.StringVar(value="socks5")
        self.isp_host_var = tk.StringVar(value="")
        self.isp_port_var = tk.StringVar(value="1080")
        self.isp_user_var = tk.StringVar(value="")
        self.isp_pass_var = tk.StringVar(value="")
        self._isp_show_pass = False

        self.sub_var = tk.StringVar(value="")
        self.sub_status_var = tk.StringVar(value="")
        self.sub_section = ""

        # 快捷方式路径
        self.tools_path_var = tk.StringVar(value="")
        self.ide_path_var = tk.StringVar(value="")

        self.status_var = tk.StringVar(value="未运行")
        self.close_action = ""  # "", "tray", "exit"
        self.selected_node = ""
        self._nodes = []
        self.dns_settings = {}
        self._auto_running = False
        self._auto_cancel = threading.Event()
        self._last_start_auto = False

        self._apply_window_icon()
        self._setup_style()
        self._build_ui()
        self.status_var.trace_add("write", lambda *_: self._update_status_style())
        self._update_status_style()

        self._load_settings()
        self._on_proxy_mode_change()
        self._on_front_mode()
        self._auto_detect_core()
        self._auto_detect_shortcuts()
        self._after_id = self.after(150, self._drain_queue)
        self.after(600, self._auto_boot)
        self.bind("<Unmap>", self._on_unmap)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._tray = WinTray(
            on_show=lambda: self._call(self._show_from_tray),
            on_toggle_proxy=lambda: self._call(self._tray_toggle_proxy),
            on_launch_all=lambda: self._call(self._launch_both_apps),
            on_exit=lambda: self._call(self._quit_app),
            is_running_fn=lambda: bool(self.proc and self.proc.poll() is None),
        )
        self._tray.start()

        self._single_srv = SingleInstanceServer(
            on_show=lambda: self._call(self._show_from_tray)
        )
        try:
            self._single_srv.start()
        except Exception:
            pass

    def _apply_window_icon(self):
        if os.path.isfile(LOGO_ICO):
            try:
                self.iconbitmap(LOGO_ICO)
            except Exception:
                pass
        if os.path.isfile(LOGO_PNG):
            try:
                self._app_icon_img = tk.PhotoImage(file=LOGO_PNG)
                self.iconphoto(True, self._app_icon_img)
            except Exception:
                self._app_icon_img = None

    # ---------------- 样式与 UI ----------------
    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        bg = "#F3F5F9"
        card = "#FFFFFF"
        border = "#DCE2EC"
        text = "#1E293B"
        muted = "#64748B"
        font_base = ("Microsoft YaHei UI", 9)
        font_bold = ("Microsoft YaHei UI", 9, "bold")

        style.configure(".", background=bg, foreground=text, font=font_base)
        style.configure("TFrame", background=bg)
        style.configure("Card.TFrame", background=card)
        style.configure("Card.TLabelframe", background=card, bordercolor=border,
                        relief="solid", borderwidth=1, padding=(10, 6, 10, 8))
        style.configure("Card.TLabelframe.Label", background=card, foreground="#0F172A",
                        font=font_bold)
        style.configure("Card.TLabel", background=card, foreground=text)
        style.configure("Muted.TLabel", background=card, foreground=muted, font=("Microsoft YaHei UI", 8))
        style.configure("Card.TRadiobutton", background=card, foreground=text, font=font_bold)
        style.configure("Card.TCheckbutton", background=card, foreground=text)

        style.configure("TEntry", fieldbackground="#FFFFFF", bordercolor="#CBD5E1",
                        lightcolor="#CBD5E1", darkcolor="#CBD5E1", padding=(5, 4))
        style.configure("TCombobox", fieldbackground="#FFFFFF", bordercolor="#CBD5E1",
                        padding=(5, 3))

        style.configure("TButton", padding=(10, 4), background="#E2E8F0", foreground=text,
                        bordercolor="#CBD5E1", focusthickness=0)
        style.map("TButton", background=[("active", "#CBD5E1"), ("disabled", "#F1F5F9")],
                  foreground=[("disabled", "#94A3B8")])

        style.configure("Primary.TButton", padding=(14, 6), background="#2563EB",
                        foreground="#FFFFFF", bordercolor="#1D4ED8", font=font_bold)
        style.map("Primary.TButton", background=[("active", "#1D4ED8"), ("disabled", "#93C5FD")],
                  foreground=[("disabled", "#EFF6FF")])

        style.configure("Success.TButton", padding=(12, 4), background="#16A34A",
                        foreground="#FFFFFF", bordercolor="#15803D", font=font_bold)
        style.map("Success.TButton", background=[("active", "#15803D"), ("disabled", "#86EFAC")],
                  foreground=[("disabled", "#F0FDF4")])

        style.configure("Danger.TButton", padding=(12, 6), background="#DC2626",
                        foreground="#FFFFFF", bordercolor="#B91C1C", font=font_bold)
        style.map("Danger.TButton", background=[("active", "#B91C1C"), ("disabled", "#FCA5A5")],
                  foreground=[("disabled", "#FEF2F2")])

    def _build_ui(self):
        pad = {"padx": 12, "pady": 4}

        # 顶部标题与状态徽章
        header = tk.Frame(self, bg="#F3F5F9")
        header.pack(fill="x", padx=12, pady=(10, 4))

        title_box = tk.Frame(header, bg="#F3F5F9")
        title_box.pack(side="left")
        if os.path.isfile(LOGO_PNG):
            try:
                self._hdr_logo_img = tk.PhotoImage(file=LOGO_PNG).subsample(9, 9)
                tk.Label(title_box, image=self._hdr_logo_img, bg="#F3F5F9").pack(side="left", padx=(0, 8))
            except Exception:
                self._hdr_logo_img = None
        tk.Label(title_box, text="AgyProxy", bg="#F3F5F9", fg="#0F172A",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(side="left")
        tk.Label(title_box, text="  Antigravity 专属 TUN 分流代理", bg="#F3F5F9",
                 fg="#64748B", font=("Microsoft YaHei UI", 9)).pack(side="left", pady=(4, 0))

        self.lbl_status_badge = tk.Label(
            header, text="● 未运行", bg="#E2E8F0", fg="#475569",
            font=("Microsoft YaHei UI", 9, "bold"), padx=12, pady=4,
        )
        self.lbl_status_badge.pack(side="right", pady=2)

        # 1. 代理配置（ISP 代理 / 订阅链接 2 选 1）
        frm_proxy = ttk.LabelFrame(self, text="1. 代理配置（二选一）", style="Card.TLabelframe")
        frm_proxy.pack(fill="x", **pad)

        mode_bar = ttk.Frame(frm_proxy, style="Card.TFrame")
        mode_bar.pack(fill="x", pady=(2, 6))
        ttk.Label(mode_bar, text="代理方式：", style="Card.TLabel").pack(side="left")
        ttk.Radiobutton(
            mode_bar, text="ISP 代理（表单填写）", value="isp",
            variable=self.proxy_mode_var, command=self._on_proxy_mode_change,
            style="Card.TRadiobutton",
        ).pack(side="left", padx=(6, 18))
        ttk.Radiobutton(
            mode_bar, text="订阅链接（机场节点）", value="sub",
            variable=self.proxy_mode_var, command=self._on_proxy_mode_change,
            style="Card.TRadiobutton",
        ).pack(side="left")

        # 模式容器
        self.frm_mode_body = ttk.Frame(frm_proxy, style="Card.TFrame")
        self.frm_mode_body.pack(fill="x")

        # 1A. ISP 代理表单
        self.frm_isp = ttk.Frame(self.frm_mode_body, style="Card.TFrame")

        isp_row1 = ttk.Frame(self.frm_isp, style="Card.TFrame")
        isp_row1.pack(fill="x", pady=(2, 6))
        ttk.Label(isp_row1, text="协议", width=7, style="Card.TLabel").pack(side="left")
        self.cmb_isp_proto = ttk.Combobox(
            isp_row1, textvariable=self.isp_proto_var, values=ISP_PROTOCOLS,
            state="readonly", width=9,
        )
        self.cmb_isp_proto.pack(side="left", padx=(0, 12))
        self.cmb_isp_proto.bind("<<ComboboxSelected>>", self._on_isp_proto_change)

        ttk.Label(isp_row1, text="服务器地址", style="Card.TLabel").pack(side="left")
        ttk.Entry(isp_row1, textvariable=self.isp_host_var).pack(
            side="left", fill="x", expand=True, padx=(6, 12),
        )

        ttk.Label(isp_row1, text="端口", style="Card.TLabel").pack(side="left")
        ttk.Entry(isp_row1, textvariable=self.isp_port_var, width=9).pack(side="left", padx=(6, 0))

        isp_row2 = ttk.Frame(self.frm_isp, style="Card.TFrame")
        isp_row2.pack(fill="x", pady=(0, 6))
        ttk.Label(isp_row2, text="用户名", width=7, style="Card.TLabel").pack(side="left")
        ttk.Entry(isp_row2, textvariable=self.isp_user_var).pack(
            side="left", fill="x", expand=True, padx=(0, 12),
        )

        ttk.Label(isp_row2, text="密码", style="Card.TLabel").pack(side="left")
        self.ent_isp_pass = ttk.Entry(isp_row2, textvariable=self.isp_pass_var, show="●")
        self.ent_isp_pass.pack(side="left", fill="x", expand=True, padx=(6, 6))
        self.btn_isp_eye = ttk.Button(isp_row2, text="显示", width=5, command=self._toggle_isp_pass)
        self.btn_isp_eye.pack(side="left")

        isp_bar = ttk.Frame(self.frm_isp, style="Card.TFrame")
        isp_bar.pack(fill="x", pady=(0, 4))
        ttk.Button(isp_bar, text="粘贴链接/文本识别", command=self._paste_isp_from_clipboard).pack(side="left")
        ttk.Button(isp_bar, text="填入示例", command=self._fill_isp_example).pack(side="left", padx=6)
        ttk.Button(isp_bar, text="清空表单", command=self._clear_isp_form).pack(side="left")
        ttk.Label(
            isp_bar, style="Muted.TLabel",
            text="  支持复制 socks5://user:pass@ip:port 或 ip:port:user:pass 一键识别填入",
        ).pack(side="left", padx=6)

        # 1B. 订阅链接与节点选择
        self.frm_sub = ttk.Frame(self.frm_mode_body, style="Card.TFrame")

        row_sub = ttk.Frame(self.frm_sub, style="Card.TFrame")
        row_sub.pack(fill="x", pady=(2, 6))
        ttk.Label(row_sub, text="订阅 URL", style="Card.TLabel").pack(side="left")
        ttk.Entry(row_sub, textvariable=self.sub_var).pack(side="left", fill="x", expand=True, padx=8)
        self.btn_sub = ttk.Button(row_sub, text="获取订阅节点", command=self._fetch_sub)
        self.btn_sub.pack(side="left")
        ttk.Label(row_sub, textvariable=self.sub_status_var, foreground="#16A34A",
                  background="#FFFFFF").pack(side="left", padx=(8, 0))

        row_node = ttk.Frame(self.frm_sub, style="Card.TFrame")
        row_node.pack(fill="x", pady=(0, 4))
        self.lst_nodes = tk.Listbox(
            row_node, height=5, font=("Consolas", 9),
            selectmode="browse", exportselection=False, activestyle="none",
            bg="#F8FAFC", fg="#0F172A", selectbackground="#2563EB", selectforeground="#FFFFFF",
            relief="solid", bd=1, highlightthickness=0,
        )
        self.lst_nodes.pack(side="left", fill="both", expand=True)
        sb_node = ttk.Scrollbar(row_node, orient="vertical", command=self.lst_nodes.yview)
        sb_node.pack(side="left", fill="y")
        self.lst_nodes.configure(yscrollcommand=sb_node.set)
        self.lst_nodes.bind("<<ListboxSelect>>", self._on_node_select)

        col_node = ttk.Frame(row_node, style="Card.TFrame")
        col_node.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(col_node, text="刷新列表", command=self._refresh_nodes).pack(fill="x")
        ttk.Button(col_node, text="取消选择", command=self._clear_node_select).pack(fill="x", pady=5)
        self.lbl_nodes = ttk.Label(col_node, text="共 0 个节点", style="Muted.TLabel")
        self.lbl_nodes.pack(anchor="w")

        ttk.Separator(frm_proxy, orient="horizontal").pack(fill="x", pady=(6, 6))

        # 前置代理（两种模式共用）
        row_front = ttk.Frame(frm_proxy, style="Card.TFrame")
        row_front.pack(fill="x")
        ttk.Label(row_front, text="前置代理", width=8, style="Card.TLabel").pack(side="left")
        self.cmb_front = ttk.Combobox(
            row_front, textvariable=self.front_mode_var,
            values=FRONT_MODES, state="readonly", width=10,
        )
        self.cmb_front.pack(side="left", padx=(0, 8))
        self.cmb_front.bind("<<ComboboxSelected>>", self._on_front_mode)
        self.ent_front = ttk.Entry(row_front, textvariable=self.front_var)
        self.ent_front.pack(side="left", fill="x", expand=True)
        ttk.Button(row_front, text="读系统代理", command=self._fill_system_proxy).pack(side="left", padx=(6, 0))

        self.lbl_front_tip = ttk.Label(frm_proxy, style="Muted.TLabel", text="")
        self.lbl_front_tip.pack(anchor="w", pady=(3, 0))

        # 2. 快捷启动软件（需先启动代理）
        frm_apps = ttk.LabelFrame(self, text="2. 快捷启动软件（需先启动代理）", style="Card.TLabelframe")
        frm_apps.pack(fill="x", **pad)

        gate_row = ttk.Frame(frm_apps, style="Card.TFrame")
        gate_row.pack(fill="x", pady=(0, 6))
        self.lbl_launch_gate = tk.Label(
            gate_row, text="⚠ 请先启动代理，才能开启 Antigravity Tools 和 Antigravity IDE",
            bg="#FFFFFF", fg="#D97706", font=("Microsoft YaHei UI", 8, "bold"),
        )
        self.lbl_launch_gate.pack(side="left")
        ttk.Button(gate_row, text="一键启动全部", style="Success.TButton",
                   command=self._launch_both_apps).pack(side="right")
        ttk.Button(gate_row, text="自动识别快捷方式",
                   command=lambda: self._auto_detect_shortcuts(force=True, log_result=True)
                   ).pack(side="right", padx=(0, 8))

        row_tools = ttk.Frame(frm_apps, style="Card.TFrame")
        row_tools.pack(fill="x", pady=(0, 5))
        ttk.Label(row_tools, text="Antigravity Tools", width=16, style="Card.TLabel").pack(side="left")
        ttk.Entry(row_tools, textvariable=self.tools_path_var).pack(side="left", fill="x", expand=True, padx=(4, 6))
        ttk.Button(row_tools, text="浏览", width=6,
                   command=lambda: self._pick_shortcut("Antigravity Tools", self.tools_path_var)).pack(side="left")
        ttk.Button(row_tools, text="下载", width=6,
                   command=self._download_tools).pack(side="left", padx=(6, 0))
        self.btn_launch_tools = ttk.Button(
            row_tools, text="启动", width=7,
            command=lambda: self._launch_app("Antigravity Tools", self.tools_path_var),
        )
        self.btn_launch_tools.pack(side="left", padx=(6, 0))

        row_ide = ttk.Frame(frm_apps, style="Card.TFrame")
        row_ide.pack(fill="x")
        ttk.Label(row_ide, text="Antigravity IDE", width=16, style="Card.TLabel").pack(side="left")
        ttk.Entry(row_ide, textvariable=self.ide_path_var).pack(side="left", fill="x", expand=True, padx=(4, 6))
        ttk.Button(row_ide, text="浏览", width=6,
                   command=lambda: self._pick_shortcut("Antigravity IDE", self.ide_path_var)).pack(side="left")
        ttk.Button(row_ide, text="下载", width=6,
                   command=self._download_ide).pack(side="left", padx=(6, 0))
        self.btn_launch_ide = ttk.Button(
            row_ide, text="启动", width=7,
            command=lambda: self._launch_app("Antigravity IDE", self.ide_path_var),
        )
        self.btn_launch_ide.pack(side="left", padx=(6, 0))

        # 3. 分流进程与内核
        frm_sys = ttk.LabelFrame(self, text="3. 分流进程与内核", style="Card.TLabelframe")
        frm_sys.pack(fill="x", **pad)

        row_proc = ttk.Frame(frm_sys, style="Card.TFrame")
        row_proc.pack(fill="x", pady=(0, 5))
        ttk.Label(row_proc, text="代理进程", width=10, style="Card.TLabel").pack(side="left")
        ttk.Entry(row_proc, textvariable=self.proc_var).pack(side="left", fill="x", expand=True, padx=(4, 10))
        if os.path.isfile(CHK_ON_PNG) and os.path.isfile(CHK_OFF_PNG):
            self._chk_on_img = tk.PhotoImage(file=CHK_ON_PNG)
            self._chk_off_img = tk.PhotoImage(file=CHK_OFF_PNG)
            tk.Checkbutton(
                row_proc, text=" 同时代理 Google / Antigravity 登录域名",
                variable=self.domains_var,
                image=self._chk_off_img, selectimage=self._chk_on_img,
                indicatoron=False, compound="left", bd=0,
                bg="#FFFFFF", activebackground="#FFFFFF", selectcolor="#FFFFFF",
                fg="#1E293B", activeforeground="#1E293B",
                font=("Microsoft YaHei UI", 9), highlightthickness=0, cursor="hand2",
            ).pack(side="left")
        else:
            tk.Checkbutton(
                row_proc, text="同时代理 Google / Antigravity 登录域名",
                variable=self.domains_var, bg="#FFFFFF", activebackground="#FFFFFF",
                fg="#1E293B", font=("Microsoft YaHei UI", 9), highlightthickness=0,
            ).pack(side="left")

        row_core = ttk.Frame(frm_sys, style="Card.TFrame")
        row_core.pack(fill="x")
        ttk.Label(row_core, text="mihomo 内核", width=10, style="Card.TLabel").pack(side="left")
        ttk.Entry(row_core, textvariable=self.core_var).pack(side="left", fill="x", expand=True, padx=(4, 6))
        ttk.Button(row_core, text="浏览", width=6, command=self._pick_core).pack(side="left")
        ttk.Button(row_core, text="下载内核", command=self._do_download_core).pack(side="left", padx=(6, 8))
        self.lbl_ver = ttk.Label(row_core, style="Muted.TLabel", text="检测中…")
        self.lbl_ver.pack(side="left")

        # 4. 控制栏
        frm_run = tk.Frame(self, bg="#F3F5F9")
        frm_run.pack(fill="x", padx=12, pady=6)

        self.btn_start = ttk.Button(frm_run, text="▶ 启动 TUN 代理", style="Primary.TButton",
                                    command=self._start)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(frm_run, text="■ 停止", style="Danger.TButton",
                                   command=self._stop, state="disabled")
        self.btn_stop.pack(side="left", padx=8)
        ttk.Button(frm_run, text="校验配置", command=self._test_config).pack(side="left")
        self.btn_probe = ttk.Button(frm_run, text="测试连通性", command=self._test_connectivity)
        self.btn_probe.pack(side="left", padx=8)

        ttk.Button(frm_run, text="清空日志", command=self._clear_log).pack(side="right")

        # 5. 运行日志
        frm_log = ttk.LabelFrame(self, text="4. 运行日志", style="Card.TLabelframe")
        frm_log.pack(fill="both", expand=True, padx=12, pady=(2, 10))

        self.txt_log = scrolledtext.ScrolledText(
            frm_log, height=7, state="disabled",
            font=("Consolas", 9), background="#0F172A", foreground="#E2E8F0",
            insertbackground="#E2E8F0", relief="flat", bd=0, padx=6, pady=6,
        )
        self.txt_log.pack(fill="both", expand=True)

    def _update_status_style(self):
        st = self.status_var.get()
        if st == "运行中":
            self.lbl_status_badge.configure(text="● 运行中", bg="#DCFCE7", fg="#15803D")
            self.lbl_launch_gate.configure(
                text="✔ 代理已启动，可以开启 Antigravity Tools 和 Antigravity IDE",
                fg="#16A34A",
            )
        elif "启动中" in st:
            self.lbl_status_badge.configure(text="● " + st, bg="#DBEAFE", fg="#1D4ED8")
            self.lbl_launch_gate.configure(
                text="⏳ 代理正在启动中，请稍候片刻再开启软件…",
                fg="#2563EB",
            )
        else:
            self.lbl_status_badge.configure(text="● " + st, bg="#E2E8F0", fg="#475569")
            self.lbl_launch_gate.configure(
                text="⚠ 请先启动代理，才能开启 Antigravity Tools 和 Antigravity IDE",
                fg="#D97706",
            )
        if hasattr(self, "_tray") and self._tray:
            self._tray.set_status(st)

    def _clear_log(self):
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    # ---------------- 日志 ----------------
    def log(self, msg):
        self._queue.put(str(msg))

    def _call(self, fn):
        """把回调交给主线程执行（Tk 控件只能在主线程里动）。"""
        self._queue.put(fn)

    def _drain_queue(self):
        try:
            while True:
                msg = self._queue.get_nowait()
                if callable(msg):
                    try:
                        msg()
                    except Exception as e:
                        self.log("[异常] %s" % e)
                    continue
                self.txt_log.configure(state="normal")
                self.txt_log.insert("end", msg + "\n")
                self.txt_log.see("end")
                self.txt_log.configure(state="disabled")
        except queue.Empty:
            pass
        self._after_id = self.after(150, self._drain_queue)

    # ---------------- 设置持久化 ----------------
    def _load_settings(self):
        data = {}
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass

        self.sub_section = data.get("sub_section") or data.get("proxy_text") or ""

        # ISP 代理表单字段
        if data.get("isp_proto") in ISP_PROTOCOLS:
            self.isp_proto_var.set(data["isp_proto"])
        if data.get("isp_host") is not None:
            self.isp_host_var.set(data["isp_host"])
        if data.get("isp_port"):
            self.isp_port_var.set(str(data["isp_port"]))
        if data.get("isp_user") is not None:
            self.isp_user_var.set(data["isp_user"])
        if data.get("isp_pass") is not None:
            self.isp_pass_var.set(data["isp_pass"])

        # 代理方式 2 选 1（兼容旧配置：若之前有订阅 URL 且未保存过 proxy_mode，则默认切到订阅）
        pm = data.get("proxy_mode")
        if pm in ("isp", "sub"):
            self.proxy_mode_var.set(pm)
        elif data.get("sub_url") or self.sub_section:
            self.proxy_mode_var.set("sub")

        proc = (data.get("proc_name") or "").strip()
        if proc:
            old = tuple(p.strip().lower() for p in re.split(r"[,，;；\n]", proc) if p.strip())
            if old in LEGACY_DEFAULT_PROCS:
                # 旧版默认列表自动升级，补全 agy.exe / Antigravity.exe / language_server
                self.proc_var.set(DEFAULT_PROC_TEXT)
                self.log("[配置] 代理进程已升级为最新默认列表：%s" % DEFAULT_PROC_TEXT)
            else:
                self.proc_var.set(proc)
        if data.get("core_path"):
            self.core_var.set(data["core_path"])
        if data.get("front_url"):
            self.front_var.set(data["front_url"])
        mode = data.get("front_mode")
        if mode in FRONT_MODES:
            self.front_mode_var.set(mode)
        elif data.get("front_url"):
            # 兼容旧配置：以前只有 URL 输入框，视为自定义
            self.front_mode_var.set(FRONT_CUSTOM)
        if data.get("sub_url"):
            self.sub_var.set(data["sub_url"])
        if "include_domains" in data:
            self.domains_var.set(bool(data["include_domains"]))

        if data.get("tools_path"):
            self.tools_path_var.set(data["tools_path"])
        if data.get("ide_path"):
            self.ide_path_var.set(data["ide_path"])
        if data.get("close_action") in ("tray", "exit"):
            self.close_action = data["close_action"]

        # 恢复节点列表与上次选中的节点
        self.selected_node = data.get("selected_node") or ""
        self._refresh_nodes()
        if isinstance(data.get("dns_settings"), dict):
            self.dns_settings = data["dns_settings"]

    def _save_settings(self):
        try:
            os.makedirs(WORK_DIR, exist_ok=True)
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump({
                    "proxy_mode": self.proxy_mode_var.get(),
                    "isp_proto": self.isp_proto_var.get(),
                    "isp_host": self.isp_host_var.get().strip(),
                    "isp_port": self.isp_port_var.get().strip(),
                    "isp_user": self.isp_user_var.get().strip(),
                    "isp_pass": self.isp_pass_var.get(),
                    "sub_section": self.sub_section,
                    "proc_name": self.proc_var.get(),
                    "core_path": self.core_var.get(),
                    "front_url": self.front_var.get(),
                    "front_mode": self.front_mode_var.get(),
                    "sub_url": self.sub_var.get().strip(),
                    "selected_node": self.selected_node,
                    "dns_settings": self.dns_settings or {},
                    "include_domains": self.domains_var.get(),
                    "tools_path": self.tools_path_var.get().strip(),
                    "ide_path": self.ide_path_var.get().strip(),
                    "close_action": self.close_action,
                }, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------------- 代理模式与 ISP 表单 ----------------
    def _on_proxy_mode_change(self):
        mode = self.proxy_mode_var.get()
        self.frm_isp.pack_forget()
        self.frm_sub.pack_forget()
        if mode == "isp":
            self.frm_isp.pack(fill="x")
        else:
            self.frm_sub.pack(fill="x")

    def _on_isp_proto_change(self, _event=None):
        proto = self.isp_proto_var.get()
        cur_port = self.isp_port_var.get().strip()
        if not cur_port or cur_port in ("1080", "7890", "443"):
            self.isp_port_var.set("1080" if proto == "socks5" else ("443" if proto == "https" else "7890"))

    def _toggle_isp_pass(self):
        self._isp_show_pass = not self._isp_show_pass
        self.ent_isp_pass.configure(show="" if self._isp_show_pass else "●")
        self.btn_isp_eye.configure(text="隐藏" if self._isp_show_pass else "显示")

    def _apply_isp_tuple(self, proto, host, port, user, pwd):
        self.isp_proto_var.set(proto)
        self.isp_host_var.set(host)
        self.isp_port_var.set(port)
        self.isp_user_var.set(user)
        self.isp_pass_var.set(pwd)

    def _paste_isp_from_clipboard(self):
        raw = ""
        try:
            raw = self.clipboard_get()
        except Exception:
            raw = ""
        parsed = None
        if raw and raw.strip():
            try:
                parsed = parse_isp_quick_text(raw)
            except ValueError:
                parsed = None
        if not parsed:
            raw = simpledialog.askstring(
                "识别 ISP 代理",
                "请粘贴 ISP 代理文本：\n支持 socks5://user:pass@ip:port 或 ip:port:user:pass",
                parent=self,
            )
            if not raw:
                return
            try:
                parsed = parse_isp_quick_text(raw)
            except ValueError as e:
                messagebox.showerror("识别失败", str(e))
                return
        self._apply_isp_tuple(*parsed)
        self.log("[ISP] 已从文本自动填入：%s://%s:%s" % (parsed[0], parsed[1], parsed[2]))

    def _fill_isp_example(self):
        self._apply_isp_tuple("socks5", "1.2.3.4", "1080", "user", "password")

    def _clear_isp_form(self):
        self._apply_isp_tuple("socks5", "", "1080", "", "")

    # ---------------- 快捷方式识别与启动 ----------------
    def _auto_detect_shortcuts(self, force=False, log_result=False):
        found_tools, found_ide = find_antigravity_shortcuts()
        cur_tools = self.tools_path_var.get().strip()
        cur_ide = self.ide_path_var.get().strip()

        if (force or not cur_tools or not os.path.isfile(cur_tools)) and found_tools:
            self.tools_path_var.set(found_tools)
            self.log("[快捷方式] 已识别 Antigravity Tools：%s" % found_tools)
        elif log_result and not found_tools:
            self.log("[快捷方式] 未自动找到 Antigravity Tools 快捷方式，请点「浏览」手动选择")

        if (force or not cur_ide or not os.path.isfile(cur_ide)) and found_ide:
            self.ide_path_var.set(found_ide)
            self.log("[快捷方式] 已识别 Antigravity IDE：%s" % found_ide)
        elif log_result and not found_ide:
            self.log("[快捷方式] 未自动找到 Antigravity IDE 快捷方式，请点「浏览」手动选择")

        if log_result and (not found_tools or not found_ide):
            missing = []
            if not (self.tools_path_var.get().strip() and os.path.isfile(self.tools_path_var.get().strip())):
                missing.append("Antigravity Tools")
            if not (self.ide_path_var.get().strip() and os.path.isfile(self.ide_path_var.get().strip())):
                missing.append("Antigravity IDE")
            if missing:
                messagebox.showinfo(
                    "快捷方式识别结果",
                    "以下软件未在桌面/开始菜单找到快捷方式，请点击对应「浏览」按钮手动选择：\n\n• "
                    + "\n• ".join(missing),
                )

    def _pick_shortcut(self, label, var):
        path = filedialog.askopenfilename(
            title="选择 %s 快捷方式或程序" % label,
            filetypes=[("快捷方式与程序", "*.lnk;*.exe"), ("快捷方式", "*.lnk"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if path:
            var.set(path)
            self._save_settings()
            self.log("[快捷方式] 已手动选择 %s：%s" % (label, path))

    def _is_proxy_running(self):
        if not self.proc or self.proc.poll() is not None:
            return False, "代理尚未启动！请先点击「启动 TUN 代理」并等待状态变为「运行中」，再开启软件。"
        if self.status_var.get() == "启动中…" and not (port_in_use(MIXED_PORT) or port_in_use(CTRL_PORT)):
            return False, "代理正在启动中，请等待 1~2 秒待状态变为「运行中」后再开启软件。"
        return True, ""

    def _download_tools(self):
        self.log("[下载引导] 正在打开 Antigravity Tools 下载页：%s" % TOOLS_DOWNLOAD_URL)
        webbrowser.open(TOOLS_DOWNLOAD_URL)

    def _download_ide(self, open_browser=True):
        if open_browser:
            self.log("[下载引导] 正在打开 Antigravity IDE 下载页：%s" % IDE_DOWNLOAD_URL)
            webbrowser.open(IDE_DOWNLOAD_URL)

        win = tk.Toplevel(self)
        win.title("Antigravity IDE 下载指引")
        win.configure(bg="#FFFFFF")
        win.resizable(False, False)
        win.transient(self)

        tk.Label(
            win,
            text="请优先选择「Antigravity IDE（独立应用）」进行下载",
            bg="#FFFFFF", fg="#0F172A",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 4))

        tk.Label(
            win,
            text="在打开的页面中，找到下图所示区域，点击「下载 x64 版本」（ARM64 设备选 ARM64）：",
            bg="#FFFFFF", fg="#475569",
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=16, pady=(0, 10))

        if os.path.isfile(IDE_GUIDE_IMG):
            try:
                img = tk.PhotoImage(file=IDE_GUIDE_IMG)
                lbl_img = tk.Label(win, image=img, bg="#FFFFFF", relief="solid", bd=1)
                lbl_img.image = img  # 保持引用避免被回收
                lbl_img.pack(padx=16, pady=(0, 12))
            except Exception:
                pass

        btn_bar = tk.Frame(win, bg="#FFFFFF")
        btn_bar.pack(fill="x", padx=16, pady=(0, 14))
        ttk.Button(
            btn_bar, text="打开下载页面", style="Primary.TButton",
            command=lambda: webbrowser.open(IDE_DOWNLOAD_URL),
        ).pack(side="left")
        ttk.Button(btn_bar, text="关闭", command=win.destroy).pack(side="right")

    def _prompt_missing_app(self, label):
        if messagebox.askyesno(
            "未找到 %s" % label,
            "未检测到 %s 的快捷方式或程序文件。\n\n是否立即前往官方页面下载安装？\n"
            "（如已安装到其他位置，请点「否」后点击「浏览」手动选择）" % label,
        ):
            if "Tools" in label:
                self._download_tools()
            else:
                self._download_ide()

    def _launch_app(self, label, path_var):
        ok, reason = self._is_proxy_running()
        if not ok:
            self.log("[启动软件] 已拦截：代理未启动，禁止开启 %s" % label)
            messagebox.showwarning("代理未启动", reason)
            return False

        path = path_var.get().strip()
        if not path or not os.path.isfile(path):
            self._prompt_missing_app(label)
            return False

        try:
            os.startfile(path)
            self.log("[启动软件] 已启动 %s：%s" % (label, path))
            self._save_settings()
            return True
        except Exception as e:
            self.log("[启动软件] 启动 %s 失败：%s" % (label, e))
            messagebox.showerror("启动失败", "无法启动 %s：\n%s" % (label, e))
            return False

    def _launch_both_apps(self):
        ok, reason = self._is_proxy_running()
        if not ok:
            self.log("[启动软件] 已拦截：代理未启动，禁止开启软件")
            messagebox.showwarning("代理未启动", reason)
            return

        launched = []
        for label, var in (("Antigravity Tools", self.tools_path_var), ("Antigravity IDE", self.ide_path_var)):
            p = var.get().strip()
            if not p or not os.path.isfile(p):
                self._prompt_missing_app(label)
                return
        for label, var in (("Antigravity Tools", self.tools_path_var), ("Antigravity IDE", self.ide_path_var)):
            if self._launch_app(label, var):
                launched.append(label)
        if launched:
            self.log("[启动软件] 已全部启动：%s" % "、".join(launched))

    # ---------------- 事件 ----------------
    def _pick_core(self):
        path = filedialog.askopenfilename(
            title="选择 mihomo 内核",
            filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if path:
            self.core_var.set(path)

    def _auto_detect_core(self):
        cur = self.core_var.get().strip()
        found = cur if cur and os.path.isfile(cur) else find_core()
        if found:
            self.core_var.set(found)
            self._show_core_version(found)
        else:
            self.core_var.set("")
            self.lbl_ver.configure(text="内核版本：未找到，请点「下载内核」", foreground="#c00")
            self.log("[内核] 未找到 core/mihomo.exe，请点「下载内核」")

    def _show_core_version(self, path):
        try:
            r = subprocess.run([path, "-v"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=10,
                               creationflags=CREATE_NO_WINDOW)
            first = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
            ver = first[0] if first else "未知版本"
            self.lbl_ver.configure(text="内核版本：%s" % ver, foreground="#0a7")
            self.log("[内核] %s" % ver)
        except Exception as e:
            self.lbl_ver.configure(text="内核版本：无法读取", foreground="#c00")
            self.log("[内核] 读取版本失败：%s" % e)

    # ---------------- 前置代理模式 ----------------
    def _front_value(self):
        """根据当前模式返回实际前置代理 URL；直连返回空串。"""
        mode = self.front_mode_var.get()
        if mode == FRONT_DIRECT:
            return ""
        if mode == FRONT_SYSTEM:
            return get_system_proxy()
        return self.front_var.get().strip()

    def _on_front_mode(self, _event=None):
        if not hasattr(self, "ent_front"):
            return
        mode = self.front_mode_var.get()
        if mode == FRONT_CUSTOM:
            self.ent_front.configure(state="normal")
            self.lbl_front_tip.configure(text="自定义：填 http://host:port 或 socks5://user:pass@host:port")
        elif mode == FRONT_SYSTEM:
            self.ent_front.configure(state="disabled")
            p = get_system_proxy()
            self.lbl_front_tip.configure(
                text=("系统代理：%s（自动读取；改了系统代理后再点一次下拉框刷新）" % p) if p
                else "系统代理：未检测到已开启的系统代理，请先开启或改用自定义")
        else:
            self.ent_front.configure(state="disabled")
            self.lbl_front_tip.configure(text="直连：主代理自己连出去，不经过任何前置")

    def _fill_system_proxy(self):
        p = get_system_proxy()
        if not p:
            messagebox.showinfo("系统代理", "当前没有开启系统代理。")
            return
        self.front_var.set(p)
        self.front_mode_var.set(FRONT_CUSTOM)
        self._on_front_mode()
        self.log("[前置] 已读取系统代理：%s" % p)

    # ---------------- 节点列表 ----------------
    def _set_nodes(self, names, keep=True):
        self._nodes = list(names)
        self.lst_nodes.delete(0, "end")
        for n in self._nodes:
            self.lst_nodes.insert("end", n)
        self.lbl_nodes.configure(text="共 %d 个节点" % len(self._nodes))
        self.lst_nodes.selection_clear(0, "end")
        if keep and self.selected_node in self._nodes:
            idx = self._nodes.index(self.selected_node)
            self.lst_nodes.selection_set(idx)
            self.lst_nodes.see(idx)
        else:
            self.selected_node = ""

    def _refresh_nodes(self):
        try:
            _section, names = parse_proxy_input(self.sub_section)
        except Exception:
            names = []
        self._set_nodes(names)

    def _current_nodes(self):
        """根据当前选择的代理方式（ISP 表单 / 订阅节点）返回 (proxies 段, 节点名列表)。"""
        if self.proxy_mode_var.get() == "isp":
            section, names = build_isp_proxy_section(
                self.isp_proto_var.get(),
                self.isp_host_var.get(),
                self.isp_port_var.get(),
                self.isp_user_var.get(),
                self.isp_pass_var.get(),
            )
            return section, names

        if not (self.sub_section or "").strip():
            raise ValueError("当前为「订阅链接」模式，请先填写订阅 URL 并点击「获取订阅节点」")
        section, names = parse_proxy_input(self.sub_section)
        self._set_nodes(names)
        return section, names

    def _dns_for_config(self):
        """订阅里带来的 DNS 设置（ISP 模式无需机场 DNS）。"""
        if self.proxy_mode_var.get() == "isp":
            return {}
        dns = dict(self.dns_settings or {})
        dns.update(extract_dns_settings(self.sub_section))
        return dns

    def _selected_name(self):
        if self.proxy_mode_var.get() == "isp":
            return ""
        sel = self.lst_nodes.curselection()
        if not sel:
            return ""
        try:
            return self._nodes[sel[0]]
        except IndexError:
            return ""

    def _on_node_select(self, _event=None):
        name = self._selected_name()
        if not name or name == self.selected_node:
            return
        self.selected_node = name
        self.log("[节点] 已选中：%s" % name)
        self._save_settings()

    def _clear_node_select(self):
        self.lst_nodes.selection_clear(0, "end")
        if self.selected_node:
            self.log("[节点] 已取消选择")
        self.selected_node = ""
        self._save_settings()

    # ---------------- 订阅 ----------------
    def _fetch_sub(self):
        url = self.sub_var.get().strip()
        if not url:
            messagebox.showerror("订阅地址", "请先填写订阅 URL。")
            return
        if not re.match(r"^https?://", url, re.I):
            messagebox.showerror("订阅地址", "订阅地址必须以 http:// 或 https:// 开头。")
            return

        # 控件的值必须在主线程读好再交给子线程，否则会触发 Tk 的线程限制
        front = self._front_value()

        self.btn_sub.configure(state="disabled")
        self.sub_status_var.set("获取中…")
        self.log("=" * 60)
        self.log("[订阅] 开始更新订阅")

        def work():
            try:
                text = fetch_subscription(url, self.log, front)
                section, names = parse_subscription(text, self.log)
                dns = extract_dns_settings(text)
            except URLError as e:
                msg = "无法连接订阅地址：%s" % e.reason
                self._call(lambda: self._sub_failed(msg))
                return
            except Exception as e:
                msg = str(e)
                self._call(lambda: self._sub_failed(msg))
                return
            self._call(lambda: self._sub_done(section, names, dns))

        threading.Thread(target=work, daemon=True).start()

    def _sub_done(self, section, names, dns=None):
        self.btn_sub.configure(state="normal")
        self.sub_section = section
        self._set_nodes(names)          # 同一批订阅里如果还有同名节点，保留上次的选择
        self.dns_settings = dict(dns or {})
        self.sub_status_var.set("已获取 %d 个节点" % len(names))
        self.log("[订阅] 解析到 %d 个节点" % len(names))
        psn = self.dns_settings.get("proxy-server-nameserver")
        if psn:
            self.log("[订阅] 节点域名使用机场自带 DNS 解析：%s" % "、".join(psn[:3]))
        preview = "、".join(names[:8]) + ("…" if len(names) > 8 else "")
        self.log("[订阅] %s" % preview)
        self._save_settings()
        messagebox.showinfo("订阅更新完成",
                            "已获取 %d 个节点，节点列表已刷新，可直接点击选择要用的节点。\n\n"
                            "可以先点「测试连通性」筛掉不可用节点，再点「启动 TUN 代理」。\n\n%s"
                            % (len(names), preview))

    def _sub_failed(self, msg):
        self.btn_sub.configure(state="normal")
        self.sub_status_var.set("获取失败")
        self.log("[订阅] 失败：%s" % msg)
        messagebox.showerror("订阅获取失败", "%s\n\n请检查订阅地址是否有效、是否需要联网代理。" % msg)

    # ---------------- 启动时自动恢复 ----------------
    def _auto_boot(self):
        """启动后自动恢复：仅在「订阅链接」模式下自动更新订阅 → 匹配上次节点 → 顺序测速 → 自动启动。"""
        if self.proxy_mode_var.get() != "sub":
            return
        url = self.sub_var.get().strip()
        if not url:
            return
        if self.proc and self.proc.poll() is None:
            return

        foreign = detect_foreign_tun()
        if foreign:
            self.log("[自动] 检测到其它代理软件的 TUN 网卡在运行，跳过自动启动（避免抢默认路由断网）")
            for line in foreign[:3]:
                self.log("[自动]   网卡：%s" % line)
            return

        self._auto_running = True
        self._auto_cancel.clear()
        self._auto_set_busy(True)
        self.log("=" * 60)
        self.log("[自动] 检测到已保存的订阅，开始自动恢复")
        self.log("[自动] 上次使用节点：%s" % (self.selected_node or "（无，从第一个开始）"))

        front = self._front_value()

        def work():
            try:
                text = fetch_subscription(url, self.log, front)
                section, names = parse_subscription(text, self.log)
                dns = extract_dns_settings(text)
            except Exception as e:
                msg = str(getattr(e, "reason", e))
                self._call(lambda: self._auto_fail("订阅更新失败：%s" % msg))
                return
            self._call(lambda: self._auto_apply(section, names, dns))

        threading.Thread(target=work, daemon=True).start()

    def _auto_set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for btn in (self.btn_sub, self.btn_start, self.btn_probe):
            try:
                btn.configure(state=state)
            except Exception:
                pass
        try:
            if busy:
                # 自动流程期间「停止」按钮临时用来取消
                self.btn_stop.configure(text="取消自动启动", state="normal",
                                        command=self._auto_cancel_click)
                self.status_var.set("自动启动中…")
            else:
                running = bool(self.proc and self.proc.poll() is None)
                self.btn_stop.configure(text="停止", command=self._stop,
                                        state="normal" if running else "disabled")
        except Exception:
            pass

    def _auto_cancel_click(self):
        if not self._auto_running:
            return
        self._auto_cancel.set()
        self.log("[自动] 已请求取消，当前节点测完就停")

    def _auto_fail(self, msg):
        self._auto_running = False
        self._auto_set_busy(False)
        self.status_var.set("未运行")
        self.log("[自动] %s" % msg)

    def _auto_apply(self, section, names, dns):
        """订阅已在后台拉好，主线程里套用结果并开始顺序测速。"""
        if not self._auto_running:
            return
        if self._auto_cancel.is_set():
            self._auto_fail("已取消自动启动")
            return
        self.sub_section = section
        self.dns_settings = dict(dns or {})
        self._set_nodes(names)          # 同名节点保留上次选择
        self.sub_status_var.set("已获取 %d 个节点" % len(names))
        self.log("[自动] 订阅已更新，共 %d 个节点" % len(names))

        if not names:
            self._auto_fail("订阅里没有解析到任何节点，已取消自动启动")
            return

        prev = self.selected_node or ""
        order = ([prev] if prev in names else []) + [n for n in names if n != prev]

        try:
            core = self.core_var.get().strip()
            if not core or not os.path.isfile(core):
                raise ValueError("未找到可用的 mihomo 内核，请先点「下载内核」")
            has_geoip, has_geosite = ensure_geo_files()
            if not has_geoip:
                raise ValueError("缺少 GeoIP 数据（core/geoip.dat），请先点「下载内核」补齐")
            procs = [p.strip() for p in re.split(r"[,，;；\n]", self.proc_var.get()) if p.strip()]
            cfg = build_config(section, names, procs or [DEFAULT_PROC],
                               self.domains_var.get(), has_geosite, for_test=True,
                               front_url=self._front_value(), prefer=order[0],
                               sub_dns=self._dns_for_config())
        except Exception as e:
            self._auto_fail(str(e))
            return

        os.makedirs(WORK_DIR, exist_ok=True)
        probe_path = os.path.join(WORK_DIR, PROBE_CFG)
        with open(probe_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(cfg)

        self.log("[自动] 从「%s」开始逐个测速，不可用就试下一个" % order[0])

        def work():
            try:
                results = probe_nodes(core, probe_path, order, self.log, timeout_ms=5000,
                                      sequential=True, stop_on_ok=True,
                                      cancel=self._auto_cancel)
            except Exception as e:
                msg = str(e)
                self._call(lambda: self._auto_fail("测速异常：%s" % msg))
                return
            self._call(lambda: self._auto_probe_done(results))

        threading.Thread(target=work, daemon=True).start()

    def _auto_probe_done(self, results):
        if not self._auto_running:
            return
        if self._auto_cancel.is_set():
            self._auto_fail("已取消自动启动")
            return
        hit = next((r for r in results if r[1]), None)
        if not hit:
            self._auto_fail("全部节点均不可用（已测 %d 个），未自动启动" % len(results))
            return

        name, _ok, delay = hit[0], hit[1], hit[2]
        self.selected_node = name
        if name in self._nodes:
            idx = self._nodes.index(name)
            self.lst_nodes.selection_clear(0, "end")
            self.lst_nodes.selection_set(idx)
            self.lst_nodes.see(idx)
        self._save_settings()
        self.log("[自动] 选中可用节点：%s（%d ms）" % (name, delay))
        self._start(auto=True)

    # ---------------- 下载内核 ----------------
    def _do_download_core(self):
        if not messagebox.askyesno(
            "下载内核",
            "将从 GitHub 下载 mihomo %s 内核（约 17MB）以及 Geo 数据文件（约 21MB）\n"
            "保存到程序目录的 core/ 下。\n\n继续吗？" % CORE_VERSION,
        ):
            return

        def work():
            try:
                self.log("[下载] 开始下载内核…")
                path = download_core(self.log)
                self.log("[下载] 内核就绪：%s" % path)
                self.log("[下载] 开始下载 Geo 数据…")
                download_geo(self.log)
                self.log("[下载] 全部完成")
                self.after(0, lambda: (self.core_var.set(path), self._show_core_version(path)))
                self.after(0, lambda: messagebox.showinfo("完成", "内核与数据文件已就绪。"))
            except Exception as e:
                self.log("[下载] 失败：%s" % e)
                # e 在 except 块结束后会被清除，必须用默认参数固定住
                self.after(0, lambda err=str(e): messagebox.showerror("下载失败", err))

        self.log("[下载] 内核版本 %s" % CORE_VERSION)
        threading.Thread(target=work, daemon=True).start()

    # ---------------- 配置构建 ----------------
    def _collect(self):
        core = self.core_var.get().strip()
        if not core or not os.path.isfile(core):
            raise ValueError("请先指定有效的 mihomo 内核路径")

        section, names = self._current_nodes()

        procs = [p.strip() for p in re.split(r"[,，;；\n]", self.proc_var.get()) if p.strip()]
        if not procs:
            raise ValueError("请填写要代理的进程名")

        has_geoip, has_geosite = ensure_geo_files()
        if not has_geoip:
            raise ValueError("缺少 GeoIP 数据（core/geoip.dat），请先点「下载内核」补齐")

        prefer = self._selected_name()
        cfg = build_config(section, names, procs, self.domains_var.get(), has_geosite,
                           front_url=self._front_value(), prefer=prefer,
                           sub_dns=self._dns_for_config())

        os.makedirs(WORK_DIR, exist_ok=True)
        with open(CFG_PATH, "w", encoding="utf-8", newline="\n") as f:
            f.write(cfg)
        return core, cfg, names, procs

    def _test_config(self):
        try:
            core, _cfg, names, procs = self._collect()
        except Exception as e:
            messagebox.showerror("配置错误", str(e))
            return

        self.log("[校验] 共 %d 个节点，默认使用 %s"
                 % (len(names), default_choice(names, self._selected_name())))
        self.log("[校验] 进程：%s" % ", ".join(procs))
        self.log("[校验] 配置文件：%s" % CFG_PATH)

        try:
            r = subprocess.run(
                [core, "-t", "-d", WORK_DIR, "-f", CFG_PATH],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=30, creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:
            messagebox.showerror("校验失败", "内核无法执行：%s" % e)
            return

        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if out:
            self.log(out)
        if r.returncode == 0:
            self.log("[校验] 配置合法 ✓")
            messagebox.showinfo("校验通过", "配置合法，可以启动。")
        else:
            self.log("[校验] 配置存在错误，返回码 %d" % r.returncode)
            messagebox.showerror("校验失败", out or "内核返回非 0")

    # ---------------- 连通性测试 ----------------
    def _test_connectivity(self):
        try:
            core = self.core_var.get().strip()
            if not core or not os.path.isfile(core):
                raise ValueError("请先指定有效的内核路径")

            section, names = self._current_nodes()

            has_geoip, has_geosite = ensure_geo_files()
            if not has_geoip:
                raise ValueError("缺少 GeoIP 数据（core/geoip.dat），请先点「下载内核」补齐")

            procs = [p.strip() for p in re.split(r"[,，;；\n]", self.proc_var.get()) if p.strip()]
            dns = self._dns_for_config()
            cfg = build_config(section, names, procs or [DEFAULT_PROC],
                               self.domains_var.get(), has_geosite, for_test=True,
                               front_url=self._front_value(), prefer=self._selected_name(),
                               sub_dns=dns)
        except Exception as e:
            messagebox.showerror("配置错误", str(e))
            return

        os.makedirs(WORK_DIR, exist_ok=True)
        probe_path = os.path.join(WORK_DIR, PROBE_CFG)
        with open(probe_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(cfg)

        self.btn_probe.configure(state="disabled")
        self.log("=" * 60)
        front = self._front_value()
        if front:
            self.log("[测试] 链式：先经 %s 再连主代理" % front)
        self.log("[测试] 连通性测试开始，共 %d 个节点，目标 %s" % (len(names), TEST_TARGETS[0]))
        self.log("[测试] 已生成临时配置 %s（不启用 TUN）" % probe_path)

        endpoints = extract_endpoints(section)

        def work():
            try:
                # 第一步：先看节点服务器本身能不能解析/连上，这类问题不用等内核超时
                if endpoints:
                    self.log("[测试] 正在检查 %d 个节点的服务器地址…" % len(endpoints))
                net = check_endpoints(endpoints, self.log,
                                      doh_urls=dns.get("proxy-server-nameserver"))
                skip = {}
                for n in names:
                    st = net.get(n)
                    if st and st[0] != ENDPOINT_OK:
                        skip[n] = st[1]
                bad_dns = [n for n, st in net.items() if st[0] == ENDPOINT_DNS]
                bad_tcp = [n for n, st in net.items() if st[0] == ENDPOINT_TCP]
                if net:
                    self.log("[测试] 服务器预检：可连通 %d/%d"
                             % (len(net) - len(bad_dns) - len(bad_tcp), len(net)))
                for label, items in (("域名解析失败", bad_dns), ("端口连不上", bad_tcp)):
                    if items:
                        self.log("[测试] %s %d 个：%s%s"
                                 % (label, len(items),
                                    "、".join(items[:6]), "…" if len(items) > 6 else ""))

                todo = [n for n in names if n not in skip]
                if todo:
                    got = {r[0]: r for r in probe_nodes(core, probe_path, todo, self.log)}
                else:
                    self.log("[测试] 所有节点服务器都不可达，跳过内核测试")
                    got = {}

                results = []
                for n in names:
                    if n in skip:
                        results.append((n, False, skip[n]))
                        continue
                    r = got.get(n)
                    if not r:
                        results.append((n, False, "未测试"))
                    elif r[1]:
                        results.append(r)
                    else:
                        info = str(r[2])
                        if info.startswith("连接失败"):
                            info = "TCP 可达，但握手/认证失败（协议、密码、UUID 或公钥不对）"
                        else:
                            info = "%s（TCP 可达）" % info
                        results.append((n, False, info))
            except Exception as e:
                results = [(n, False, "测试异常：%s" % e) for n in names]
            self._call(lambda: self._probe_done(results))

        threading.Thread(target=work, daemon=True).start()

    def _probe_done(self, results):
        self.btn_probe.configure(state="normal")

        lines = []
        for name, ok, info in results:
            if ok:
                lines.append("  ✔ %s    %d ms" % (name, info))
            else:
                lines.append("  ✘ %s    %s" % (name, info))

        ok_items = [r for r in results if r[1]]
        self.log("-" * 60)
        for line in lines:
            self.log(line)

        # 节点可能上百个，弹窗里只放前 20 行，完整结果看日志
        shown = "\n".join(lines[:20])
        if len(lines) > 20:
            shown += "\n… 其余 %d 个见日志" % (len(lines) - 20)

        if ok_items:
            best = min(ok_items, key=lambda r: r[2])
            self.log("[测试] 可用 %d/%d，最快 %s（%d ms）" % (len(ok_items), len(results), best[0], best[2]))
            messagebox.showinfo("连通性测试",
                                "可用 %d/%d 个节点，最快：%s（%d ms）\n\n%s"
                                % (len(ok_items), len(results), best[0], best[2], shown))
            return

        # 全挂的时候给出能落地的原因，而不是一句「协议不匹配」
        dns_bad = [r for r in results if "域名解析失败" in str(r[2])]
        tcp_bad = [r for r in results if "服务器连不上" in str(r[2])]
        hint = "请检查：节点地址/端口、账号密码、协议类型。"
        if dns_bad:
            if any("机场 DNS 都解析不到" in str(r[2]) for r in dns_bad):
                hint = ("其中 %d 个节点的域名用系统 DNS 和机场自带 DNS 都解析不到，"
                        "多半是机场 DNS 不通或订阅已失效。" % len(dns_bad))
            else:
                hint = ("其中 %d 个节点的域名在本机无法解析（NXDOMAIN / 被污染），"
                        "说明订阅里的节点地址多半已失效，建议更新或更换订阅。" % len(dns_bad))
        elif tcp_bad:
            hint = ("其中 %d 个节点的服务器端口连不上，可能是服务器被墙 / 端口封了，"
                    "也可能需要填前置代理。" % len(tcp_bad))

        tail = self._probe_log_tail()
        if tail:
            self.log("[测试] 内核日志：%s" % tail)

        self.log("[测试] 全部节点不可用")
        messagebox.showerror("连通性测试失败",
                             "所有节点均无法连通目标站点。\n\n%s\n\n%s" % (hint, shown))

    @staticmethod
    def _probe_log_tail(limit=400):
        """取 probe.log 里最后的错误信息，方便定位内核侧原因。"""
        path = os.path.join(WORK_DIR, "probe.log")
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = [l.strip() for l in f.read().splitlines() if "error" in l.lower()]
        except OSError:
            return ""
        if not lines:
            return ""
        return " | ".join(lines[-3:])[:limit]

    # ---------------- 启停 ----------------
    def _start(self, auto=False):
        if self.proc and self.proc.poll() is None:
            if auto:
                self._auto_running = False
                self._auto_set_busy(False)
                self.status_var.set("运行中")
            else:
                messagebox.showinfo("提示", "已经在运行中了。")
            return

        try:
            core, _cfg, names, procs = self._collect()
        except Exception as e:
            if auto:
                self._auto_fail("启动前的配置检查失败：%s" % e)
            else:
                messagebox.showerror("配置错误", str(e))
            return

        # 先清理上次残留：进程没退干净会占住端口和 AgyTun，导致二次启动必然失败
        cleanup_stale(self.log)

        foreign = detect_foreign_tun()
        if foreign:
            for line in foreign:
                self.log("[警告] 现有网卡: %s" % line)
            if auto:
                # 自动模式下不问人，直接放弃，避免抢默认路由把网络搞断
                self._auto_fail("检测到其它 TUN 网卡在运行（多半是其它代理软件开了 TUN 模式），"
                                "为避免断网已取消自动启动")
                return
            ok = messagebox.askyesno(
                "检测到其它 TUN 网卡",
                "检测到已有代理软件的 TUN 网卡在运行，同时开启会抢默认路由导致断网。\n\n"
                "建议先关闭 Clash Verge 等软件中的「TUN 模式」。\n\n仍要继续吗？",
            )
            if not ok:
                return

        if port_in_use(MIXED_PORT):
            if auto:
                self._auto_fail("本地端口 %d 已被占用，已取消自动启动" % MIXED_PORT)
            else:
                messagebox.showerror("端口占用", "本地端口 %d 已被占用，请关闭占用的程序。" % MIXED_PORT)
            return

        self.log("=" * 60)
        self.log("[启动] 内核 %s" % core)
        self.log("[启动] 共 %d 个节点，使用 %s"
                 % (len(names), default_choice(names, self._selected_name())))
        self.log("[启动] 代理进程 %s" % ", ".join(procs))
        self.log("[启动] 其余流量按 MATCH,DIRECT 直连")

        try:
            self.proc = subprocess.Popen(
                [core, "-d", WORK_DIR, "-f", CFG_PATH],
                cwd=WORK_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
            )
        except Exception as e:
            if auto:
                self._auto_fail("启动失败：%s" % e)
            else:
                messagebox.showerror("启动失败", str(e))
            return

        threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        self._last_start_auto = auto
        if auto:
            self._auto_running = False
            self._auto_set_busy(False)
            self.log("[自动] 已自动启动，当前节点：%s" % self._selected_name())
        self.status_var.set("启动中…")
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self._save_settings()
        self.after(2500, self._check_alive)

    def _pump(self, proc):
        try:
            for line in proc.stdout:
                self.log(line.rstrip())
        except Exception:
            pass
        code = proc.poll()
        self.log("[内核] 已退出，返回码 %s" % code)
        self._queue.put("__STOPPED__")

    def _check_alive(self):
        if not self.proc:
            return
        if self.proc.poll() is None:
            self.status_var.set("运行中")
            self.log("[状态] TUN 已就绪，%s 的流量走代理，其余直连" % self.proc_var.get())
        else:
            self.status_var.set("已退出")
            self.btn_start.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            if self._last_start_auto:
                self.log("[自动] 自动启动后内核退出了，请查看上方日志"
                         "（常见原因：没有管理员权限、端口冲突、配置错误）")
            else:
                messagebox.showerror("启动失败", "内核已退出，请查看日志。\n常见原因：没有管理员权限、端口冲突、配置错误。")

    def _stop(self):
        proc = self.proc
        pid = proc.pid if proc else None

        if pid:
            self.log("[停止] 正在结束内核 PID=%d…" % pid)
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            except Exception:
                pass

            for _ in range(20):
                if proc.poll() is not None:
                    break
                time.sleep(0.1)

            # 不信任 poll()：无条件强杀，确保 TUN 路由和端口都释放
            kill_pid(pid)
            time.sleep(0.8)
        else:
            self.log("[停止] 没有活动内核，检查残留进程…")

        # 兜底：清掉所有可能的残留（包括上次异常退出遗留的）
        cleanup_stale(self.log)

        self.proc = None
        self.status_var.set("已停止")
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")

        if port_in_use(MIXED_PORT) or port_in_use(CTRL_PORT):
            left = _pid_on_port(MIXED_PORT) or _pid_on_port(CTRL_PORT)
            self.log("[停止] 警告：端口仍被占用（PID=%s），内核可能没退干净" % left)
            self.log("[停止] 请再点一次「停止」，或重启工具后点「启动 TUN」自动清理")
        else:
            self.log("[停止] 已停止，系统网络已恢复为直连")

    # ---------------- 托盘与窗口生命周期 ----------------
    def _on_unmap(self, event):
        if event.widget is self:
            try:
                if self.state() == "iconic":
                    self._hide_to_tray()
            except Exception:
                pass

    def _hide_to_tray(self):
        self.withdraw()

    def _show_from_tray(self):
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
            self.attributes("-topmost", True)
            self.after(120, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    def _tray_toggle_proxy(self):
        if self.proc and self.proc.poll() is None:
            self._stop()
        else:
            self._show_from_tray()
            self._start()

    def _ask_close_action(self):
        """首次关闭主窗口时询问：隐藏到托盘还是直接退出，并记住选择。"""
        choice = {"val": ""}
        dlg = tk.Toplevel(self)
        dlg.title("关闭确认")
        dlg.configure(bg="#FFFFFF")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        if os.path.isfile(LOGO_ICO):
            try:
                dlg.iconbitmap(LOGO_ICO)
            except Exception:
                pass

        tk.Label(
            dlg, text="关闭主窗口时，您希望如何处理？",
            bg="#FFFFFF", fg="#0F172A", font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", padx=18, pady=(16, 6))
        tk.Label(
            dlg, text="本次选择将作为后续默认行为（如需彻底退出，可在系统托盘右键菜单中点击「退出 AgyProxy」）。",
            bg="#FFFFFF", fg="#64748B", font=("Microsoft YaHei UI", 8), wraplength=380, justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 14))

        bar = tk.Frame(dlg, bg="#FFFFFF")
        bar.pack(fill="x", padx=18, pady=(0, 16))

        def choose(v):
            choice["val"] = v
            dlg.destroy()

        ttk.Button(bar, text="隐藏到系统托盘（默认）", style="Primary.TButton",
                   command=lambda: choose("tray")).pack(side="left")
        ttk.Button(bar, text="直接退出", command=lambda: choose("exit")).pack(side="left", padx=8)
        ttk.Button(bar, text="取消", command=lambda: choose("")).pack(side="right")

        dlg.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - dlg.winfo_width()) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - dlg.winfo_height()) // 2)
        dlg.geometry("+%d+%d" % (x, y))
        self.wait_window(dlg)
        return choice["val"]

    def _on_close(self):
        act = self.close_action
        if act not in ("tray", "exit"):
            act = self._ask_close_action()
            if not act:
                return
            self.close_action = act
            self._save_settings()
        if act == "tray":
            self._hide_to_tray()
            return
        self._quit_app()

    def _quit_app(self):
        if self.proc and self.proc.poll() is None:
            self._stop()
        self._save_settings()
        try:
            if hasattr(self, "_tray") and self._tray:
                self._tray.stop()
        except Exception:
            pass
        try:
            if hasattr(self, "_single_srv") and self._single_srv:
                self._single_srv.stop()
        except Exception:
            pass
        try:
            if self._after_id:
                self.after_cancel(self._after_id)
        except Exception:
            pass
        self.destroy()


def main():
    enable_dpi_awareness()
    if notify_existing_instance():
        return
    if not is_admin():
        relaunch_as_admin()
        return
    if notify_existing_instance():
        return

    os.makedirs(WORK_DIR, exist_ok=True)
    try:
        app = AgyProxyApp()
        app.mainloop()
    except Exception:
        # 打包成无控制台的 exe 后，出错会静默退出，这里落盘 + 弹窗提示
        import traceback
        detail = traceback.format_exc()
        err_path = os.path.join(WORK_DIR, "error.log")
        try:
            with open(err_path, "a", encoding="utf-8") as f:
                f.write("[%s]\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), detail))
        except Exception:
            pass
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("AgyProxy 出错",
                                 "程序遇到未处理的错误，详情已写入：\n%s\n\n%s"
                                 % (err_path, detail[-1200:]))
            root.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    main()
