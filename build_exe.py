# -*- coding: utf-8 -*-
"""
把 agy_proxy.py 打包成不依赖 Python 环境的 AgyProxy.exe。

用法：
    python build_exe.py            # 生成文件夹版 dist/AgyProxy/（推荐，启动快、误报少）
    python build_exe.py onefile    # 生成单文件 dist/AgyProxy.exe

两种产物都需要同目录下带 core/（mihomo.exe + geo 数据），脚本会自动复制过去。
分发时把整个 dist/AgyProxy 文件夹（或 exe + core）拷到目标机器即可。
"""

import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "AgyProxy"
DIST = os.path.join(HERE, "dist")
BUILD = os.path.join(HERE, "build")
CORE_SRC = os.path.join(HERE, "core")


def move_old_output(target):
    """PyInstaller 会先删掉已存在的产物目录，某些环境会拦截批量删除，
    这里改成先改名腾位置，失败也不影响构建。"""
    if not os.path.isdir(target):
        return
    bak = target + ".old-" + time.strftime("%H%M%S")
    try:
        os.replace(target, bak)
        print("[构建] 旧产物已改名为 %s（确认新版本可用后可手动删除）" % bak)
    except Exception as e:
        print("[构建] 旧产物改名失败：%s" % e)


def copy_core(target_dir):
    """把 core/ 拷到产物目录，exe 会按自身位置找 core/mihomo.exe。"""
    if not os.path.isdir(CORE_SRC):
        print("[警告] 没找到 core/ 目录，产物里将缺少内核，需要手动放 core/")
        return
    dst = os.path.join(target_dir, "core")
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(CORE_SRC, dst)
    print("[构建] 已复制 core/ -> %s" % dst)


def main():
    if shutil.which("pyinstaller") is None:
        r = subprocess.run([sys.executable, "-m", "PyInstaller", "--version"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit("未检测到 PyInstaller，请先执行：pip install pyinstaller")

    onefile = len(sys.argv) > 1 and sys.argv[1].lower() == "onefile"
    mode = "--onefile" if onefile else "--onedir"

    if not onefile:
        move_old_output(os.path.join(DIST, NAME))

    assets_src = os.path.join(HERE, "assets")
    add_data_args = ["--add-data", "%s;assets" % assets_src] if os.path.isdir(assets_src) else []
    logo_ico = os.path.join(assets_src, "logo.ico")
    icon_args = ["--icon", logo_ico] if os.path.isfile(logo_ico) else []

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--noconsole",              # GUI 程序，不要黑框控制台
        mode,
        "--name", NAME,
        "--distpath", DIST,
        "--workpath", BUILD,
        "--specpath", BUILD,
        *icon_args,
        *add_data_args,
        os.path.join(HERE, "agy_proxy.py"),
    ]
    print("[构建] %s" % " ".join(cmd))
    subprocess.run(cmd, check=True)

    if onefile:
        copy_core(DIST)
        target = os.path.join(DIST, NAME + ".exe")
        print("\n[完成] %s" % target)
        print("[完成] 分发时把 core/ 文件夹放在 exe 旁边")
    else:
        out_dir = os.path.join(DIST, NAME)
        copy_core(out_dir)
        print("\n[完成] %s" % os.path.join(out_dir, NAME + ".exe"))
        print("[完成] 分发时整个 %s 文件夹一起拷走" % out_dir)


if __name__ == "__main__":
    main()
