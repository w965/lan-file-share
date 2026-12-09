#!/usr/bin/env python3
"""
LAN Share 局域网文件传输服务端 (FastAPI)
- 默认共享项目目录下的 shared/ 文件夹
- 自动枚举本机所有活跃网卡 IPv4 地址，区分物理网卡与虚拟网卡
- 流式上传/下载、支持 Range 断点续传、路径穿越防护
"""

from __future__ import annotations

import argparse
import mimetypes
import os
import re
import shutil
import socket
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil
import uvicorn
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_SHARED_DIR = BASE_DIR / "shared"

# 可通过环境变量覆盖（供 control.py 启动时传入）
SHARED_DIR = Path(os.environ.get("LAN_SHARE_DIR", str(DEFAULT_SHARED_DIR))).resolve()
SERVER_PORT = int(os.environ.get("LAN_SHARE_PORT", "8000"))

SHARED_DIR.mkdir(parents=True, exist_ok=True)

VIRTUAL_KEYWORDS = (
    "vmware",
    "virtualbox",
    "vbox",
    "vethernet",
    "wsl",
    "hyper-v",
    "docker",
    "virbr",
    "br-",
    "veth",
    "tailscale",
    "zerotier",
    "wireguard",
    "wg",
    "tun",
    "tap",
    "vpn",
    "clash",
    "mihomo",
    "utun",
    "loopback",
    "npcap",
)

PHYSICAL_KEYWORDS = (
    "wi-fi",
    "wifi",
    "wlan",
    "ethernet",
    "以太网",
    "无线",
    "en0",
    "en1",
    "eth0",
    "eth1",
    "wlp",
    "enp",
)


def _get_default_outbound_ip() -> str | None:
    """尝试获取本机默认出站网卡的局域网 IP（不发送实际网络包）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def _is_private_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return (
        a == 10
        or (a == 172 and 16 <= b <= 31)
        or (a == 192 and b == 168)
    )


def get_lan_interfaces(port: int) -> list[dict[str, Any]]:
    """枚举本机所有可用 IPv4 网卡地址，标注虚拟网卡与推荐地址。"""
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    outbound_ip = _get_default_outbound_ip()

    interfaces: list[dict[str, Any]] = []
    seen_ips: set[str] = set()

    for iface_name, addr_list in addrs.items():
        st = stats.get(iface_name)
        if st is not None and not st.isup:
            continue

        lower_name = iface_name.lower()
        is_virtual = any(k in lower_name for k in VIRTUAL_KEYWORDS)
        is_physical_hint = any(k in lower_name for k in PHYSICAL_KEYWORDS)

        for addr in addr_list:
            if addr.family != socket.AF_INET:
                continue
            ip = addr.address
            if not ip or ip.startswith("127.") or ip.startswith("169.254."):
                continue
            if ip in seen_ips:
                continue
            seen_ips.add(ip)

            is_private = _is_private_ipv4(ip)
            is_outbound = ip == outbound_ip
            recommended = (is_outbound and not is_virtual) or (
                not is_virtual and is_private and is_physical_hint
            )

            if is_virtual:
                category = "虚拟网卡 / VPN"
            elif any(k in lower_name for k in ("wi-fi", "wifi", "wlan", "无线", "wlp")):
                category = "无线局域网 (Wi-Fi)"
            elif any(k in lower_name for k in ("ethernet", "以太网", "eth", "enp", "en0")):
                category = "有线网络"
            else:
                category = "局域网网卡"

            score = 0
            if is_outbound:
                score += 100
            if not is_virtual:
                score += 50
            if is_physical_hint:
                score += 20
            if is_private:
                score += 10

            interfaces.append(
                {
                    "name": iface_name,
                    "ip": ip,
                    "url": f"http://{ip}:{port}",
                    "netmask": addr.netmask or "",
                    "is_virtual": is_virtual,
                    "is_outbound": is_outbound,
                    "recommended": recommended,
                    "category": category,
                    "_score": score,
                }
            )

    interfaces.sort(key=lambda item: (-item["_score"], item["ip"]))
    if interfaces and not any(i["recommended"] for i in interfaces):
        interfaces[0]["recommended"] = True

    for item in interfaces:
        item.pop("_score", None)

    return interfaces


def resolve_safe_path(rel_path: str) -> Path:
    """将前端传入的相对路径安全解析到 SHARED_DIR 内，防止路径穿越攻击。"""
    cleaned = (rel_path or "").strip().lstrip("/\\")
    target = (SHARED_DIR / cleaned).resolve()
    try:
        target.relative_to(SHARED_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="禁止访问共享目录之外的路径") from exc
    return target


def sanitize_filename(name: str) -> str:
    """清理文件名中的非法路径字符。"""
    base = Path(name).name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    if not base or base in (".", ".."):
        raise HTTPException(status_code=400, detail="无效的文件或文件夹名称")
    return base


def unique_destination(dest: Path) -> Path:
    """若同名文件已存在，自动追加 (1), (2)... 避免意外覆盖。"""
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


app = FastAPI(title="LAN Share 局域网文件快传", version="1.0.0")


class MkdirRequest(BaseModel):
    path: str = ""
    name: str


class DeleteRequest(BaseModel):
    path: str


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="前端页面 static/index.html 不存在")
    return HTMLResponse(content=index_file.read_text(encoding="utf-8"))


@app.get("/api/network")
async def api_network() -> dict[str, Any]:
    return {
        "hostname": socket.gethostname(),
        "port": SERVER_PORT,
        "shared_dir": SHARED_DIR.name,
        "interfaces": get_lan_interfaces(SERVER_PORT),
    }


@app.get("/api/files")
async def api_files(path: str = Query(default="")) -> dict[str, Any]:
    target = resolve_safe_path(path)
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="目录不存在")

    items: list[dict[str, Any]] = []
    for entry in target.iterdir():
        try:
            stat = entry.stat()
        except OSError:
            continue
        is_dir = entry.is_dir()
        rel = entry.relative_to(SHARED_DIR).as_posix()
        mime_type, _ = mimetypes.guess_type(entry.name)
        items.append(
            {
                "name": entry.name,
                "path": rel,
                "is_dir": is_dir,
                "size": 0 if is_dir else stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "mtime": stat.st_mtime,
                "mime": "inode/directory" if is_dir else (mime_type or "application/octet-stream"),
            }
        )

    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    rel_current = "" if target == SHARED_DIR else target.relative_to(SHARED_DIR).as_posix()

    return {
        "current_path": rel_current,
        "root_name": SHARED_DIR.name,
        "items": items,
    }


@app.get("/api/download")
async def api_download(
    path: str = Query(...),
    preview: bool = Query(default=False),
) -> FileResponse:
    target = resolve_safe_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    mime_type, _ = mimetypes.guess_type(target.name)
    encoded_name = urllib.parse.quote(target.name)
    disposition_type = "inline" if preview else "attachment"
    headers = {
        "Content-Disposition": f"{disposition_type}; filename*=UTF-8''{encoded_name}"
    }
    return FileResponse(
        path=str(target),
        media_type=mime_type or "application/octet-stream",
        headers=headers,
    )


@app.post("/api/upload")
async def api_upload(
    path: str = Query(default=""),
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    target_dir = resolve_safe_path(path)
    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=404, detail="目标目录不存在")

    saved: list[dict[str, Any]] = []
    chunk_size = 1024 * 1024  # 1 MB 流式写入，避免大文件占满内存

    for upload in files:
        safe_name = sanitize_filename(upload.filename or "untitled")
        dest = unique_destination(target_dir / safe_name)
        total_bytes = 0
        try:
            with dest.open("wb") as out_file:
                while True:
                    chunk = await upload.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
                    total_bytes += len(chunk)
        finally:
            await upload.close()

        saved.append(
            {
                "name": dest.name,
                "path": dest.relative_to(SHARED_DIR).as_posix(),
                "size": total_bytes,
            }
        )

    return {"uploaded": saved, "count": len(saved)}


@app.post("/api/mkdir")
async def api_mkdir(req: MkdirRequest) -> dict[str, Any]:
    parent_dir = resolve_safe_path(req.path)
    if not parent_dir.exists() or not parent_dir.is_dir():
        raise HTTPException(status_code=404, detail="父目录不存在")

    folder_name = sanitize_filename(req.name)
    new_dir = parent_dir / folder_name
    if new_dir.exists():
        raise HTTPException(status_code=409, detail="同名文件夹已存在")

    new_dir.mkdir(parents=False, exist_ok=False)
    return {
        "name": new_dir.name,
        "path": new_dir.relative_to(SHARED_DIR).as_posix(),
    }


@app.post("/api/delete")
async def api_delete(req: DeleteRequest) -> dict[str, Any]:
    target = resolve_safe_path(req.path)
    if target == SHARED_DIR:
        raise HTTPException(status_code=403, detail="不能删除共享根目录")
    if not target.exists():
        raise HTTPException(status_code=404, detail="目标不存在")

    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()

    return {"deleted": req.path}


def main() -> None:
    global SHARED_DIR, SERVER_PORT
    parser = argparse.ArgumentParser(description="LAN Share 局域网文件传输服务端")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=SERVER_PORT, help="监听端口，默认 8000")
    parser.add_argument(
        "--dir",
        default=str(SHARED_DIR),
        help="共享文件夹路径，默认使用项目内的 shared/ 目录",
    )
    args = parser.parse_args()

    SERVER_PORT = args.port
    SHARED_DIR = Path(args.dir).resolve()
    SHARED_DIR.mkdir(parents=True, exist_ok=True)

    uvicorn.run(app, host=args.host, port=SERVER_PORT, log_level="info")


if __name__ == "__main__":
    main()
