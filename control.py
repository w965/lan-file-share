#!/usr/bin/env python3
"""
LAN Share 服务控制脚本（支持命令行参数 + 交互菜单）
用法：
  python control.py start [--port 8000]   后台启动服务
  python control.py stop                  停止服务
  python control.py restart [--port 8000] 重启服务
  python control.py status                查看运行状态与所有局域网 IP
  python control.py                       进入交互式控制菜单
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import psutil

BASE_DIR = Path(__file__).resolve().parent
SERVER_SCRIPT = BASE_DIR / "server.py"
SHARED_DIR = BASE_DIR / "shared"
PID_FILE = BASE_DIR / ".server.json"
LOG_FILE = BASE_DIR / "server.log"
DEFAULT_PORT = 8000


def _load_state() -> dict | None:
    if not PID_FILE.exists():
        return None
    try:
        return json.loads(PID_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _save_state(pid: int, port: int) -> None:
    PID_FILE.write_text(
        json.dumps({"pid": pid, "port": port, "shared_dir": str(SHARED_DIR)}, indent=2),
        encoding="utf-8",
    )


def _clear_state() -> None:
    if PID_FILE.exists():
        try:
            PID_FILE.unlink()
        except OSError:
            pass


def get_running_process() -> tuple[psutil.Process | None, int]:
    """检查记录的 PID 是否仍在运行且确认为当前项目的 server.py。"""
    state = _load_state()
    if not state:
        return None, DEFAULT_PORT

    pid = state.get("pid")
    port = int(state.get("port", DEFAULT_PORT))
    if not pid:
        _clear_state()
        return None, port

    try:
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
            _clear_state()
            return None, port
        cmdline = " ".join(proc.cmdline()).lower()
        if "server.py" not in cmdline:
            _clear_state()
            return None, port
        return proc, port
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        _clear_state()
        return None, port


def print_lan_addresses(port: int) -> str | None:
    """调用 server.py 中的网卡探测逻辑并打印本机所有局域网 IP。"""
    sys.path.insert(0, str(BASE_DIR))
    try:
        from server import get_lan_interfaces
    except Exception:
        print(f"  本机访问: http://127.0.0.1:{port}")
        return f"http://127.0.0.1:{port}"

    interfaces = get_lan_interfaces(port)
    print("\n可用的局域网访问地址：")
    primary_url = f"http://127.0.0.1:{port}"
    if not interfaces:
        print(f"  - 未检测到局域网网卡，可先本机访问: {primary_url}")
        return primary_url

    for idx, iface in enumerate(interfaces):
        tag = " [推荐]" if iface.get("recommended") else ""
        virt = " (虚拟网卡)" if iface.get("is_virtual") else ""
        print(f"  {idx + 1}. {iface['url']:<28}  [{iface['name']} · {iface['category']}]{virt}{tag}")
        if iface.get("recommended") and primary_url.startswith("http://127."):
            primary_url = iface["url"]
    return primary_url


def start_server(port: int = DEFAULT_PORT) -> bool:
    proc, running_port = get_running_process()
    if proc is not None:
        print(f"[提示] 服务已在运行中 (PID: {proc.pid}, 端口: {running_port})")
        print_lan_addresses(running_port)
        return True

    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["LAN_SHARE_DIR"] = str(SHARED_DIR)
    env["LAN_SHARE_PORT"] = str(port)

    log_handle = LOG_FILE.open("ab")
    popen_kwargs: dict = {
        "cwd": str(BASE_DIR),
        "env": env,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
    }

    if os.name == "nt":
        # Windows 下脱离当前控制台后台运行
        popen_kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        )
    else:
        popen_kwargs["start_new_session"] = True

    child = subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT), "--host", "0.0.0.0", "--port", str(port)],
        **popen_kwargs,
    )
    log_handle.close()

    # 等待短时间确认进程未立即异常退出
    time.sleep(1.0)
    if child.poll() is not None:
        print(f"[错误] 服务启动失败，请查看日志文件: {LOG_FILE}")
        return False

    _save_state(child.pid, port)
    print(f"[成功] 局域网文件服务已启动 (PID: {child.pid}, 端口: {port})")
    print(f"       共享目录: {SHARED_DIR}")
    print(f"       日志文件: {LOG_FILE}")
    print_lan_addresses(port)
    return True


def stop_server() -> bool:
    proc, port = get_running_process()
    if proc is None:
        print("[提示] 当前没有运行中的服务。")
        return True

    pid = proc.pid
    try:
        # 先优雅终止，再兜底强杀子进程树
        children = proc.children(recursive=True)
        proc.terminate()
        for child in children:
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass

        _, alive = psutil.wait_procs([proc, *children], timeout=5)
        for p in alive:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
    except psutil.NoSuchProcess:
        pass
    finally:
        _clear_state()

    print(f"[成功] 服务已停止 (原 PID: {pid}, 端口: {port})")
    return True


def show_status() -> None:
    proc, port = get_running_process()
    if proc is None:
        print("当前状态：已停止")
        print(f"共享目录：{SHARED_DIR}")
    else:
        print(f"当前状态：运行中 (PID: {proc.pid}, 端口: {port})")
        print(f"共享目录：{SHARED_DIR}")
        print_lan_addresses(port)


def interactive_menu(port: int) -> None:
    while True:
        print("\n" + "=" * 46)
        print("       LAN Share 局域网文件快传控制台")
        print("=" * 46)
        proc, active_port = get_running_process()
        if proc:
            print(f" 状态：● 运行中 (PID: {proc.pid}, 端口: {active_port})")
        else:
            print(f" 状态：○ 已停止 (默认端口: {port})")
        print(f" 目录：{SHARED_DIR}")
        print("-" * 46)
        print("  1. 启动服务")
        print("  2. 停止服务")
        print("  3. 重启服务")
        print("  4. 查看所有局域网 IP")
        print("  5. 在浏览器中打开网页")
        print("  0. 退出控制台（不影响后台服务）")
        print("-" * 46)

        choice = input("请输入选项编号并回车: ").strip()
        if choice == "1":
            start_server(port)
        elif choice == "2":
            stop_server()
        elif choice == "3":
            stop_server()
            start_server(port)
        elif choice == "4":
            print_lan_addresses(active_port if proc else port)
        elif choice == "5":
            if not proc:
                print("[提示] 服务尚未启动，正在自动启动...")
                if not start_server(port):
                    continue
                active_port = port
            url = f"http://127.0.0.1:{active_port}"
            print(f"[提示] 正在打开 {url}")
            webbrowser.open(url)
        elif choice == "0":
            print("已退出控制台。")
            break
        else:
            print("[提示] 无效输入，请输入 0-5 之间的数字。")


def main() -> None:
    parser = argparse.ArgumentParser(description="LAN Share 服务启停控制脚本")
    parser.add_argument(
        "action",
        nargs="?",
        choices=["start", "stop", "restart", "status"],
        help="执行的操作（留空则进入交互菜单）",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="服务端口，默认 8000")
    args = parser.parse_args()

    if args.action == "start":
        start_server(args.port)
    elif args.action == "stop":
        stop_server()
    elif args.action == "restart":
        stop_server()
        start_server(args.port)
    elif args.action == "status":
        show_status()
    else:
        interactive_menu(args.port)


if __name__ == "__main__":
    main()
