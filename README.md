# LAN Share · 局域网文件快传

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Frontend](https://img.shields.io/badge/Frontend-Zero--Dependency_HTML%2FCSS%2FJS-2E7D32)
![License](https://img.shields.io/badge/License-MIT-blue)

轻量级、零前端依赖的 Python 局域网文件传输与在线浏览工具。在电脑上启动服务后，自动探测本机活跃局域网 IP 并生成离线二维码，同一局域网内的手机、平板或其他电脑打开浏览器即可**直接在线预览文件**、高速上传与下载。

---

## 界面预览

![LAN Share 界面预览](docs/images/preview.png)

---

## 核心优点

- **开箱即用的文件在线预览（无需下载）**：浏览器弹窗内即可直接在线预览多种常见文件，省去反复下载占空间的麻烦：
  - **视频 / 音频**：支持 `.mp4`、`.webm`、`.mp3`、`.wav` 借助 HTTP `Range` 断点请求实现流式在线播放与进度拖拽。
  - **图片**：支持 `.png`、`.jpg`、`.jpeg`、`.gif`、`.webp`、`.svg` 高清原图直览。
  - **文档与代码**：支持 `.txt`、`.md`、`.json`、`.csv`、`.log`、`.py`、`.js`、`.html`、`.css` 等纯文本与源码直接阅读，预览窗口内也可一键下载。
- **零外部依赖，纯离线可用**：前端为单文件原生 HTML/CSS/JS，内置轻量级 SVG 二维码生成器，不依赖任何外部 CDN；即使在完全断网的纯内网环境也能正常打开并扫码连接。
- **多网卡智能识别，告别手动查 IP**：自动枚举本机全部活跃 IPv4 网卡，智能区分物理网卡（Wi-Fi / 有线网络）与虚拟网卡（WSL / VMware / Docker / VPN / Tailscale 等），优先推荐可用局域网地址并支持一键复制或切换二维码。
- **大文件低内存流式传输**：服务端上传采用 `1 MB` 分块流式落盘，传输 GB 级大文件也不易占满内存；同名文件自动追加 `(1)` 等后缀防止误覆盖。
- **现代极简体验，全端自适应**：支持明/暗双主题自动适配与切换、列表/网格双视图、实时筛选、多维排序、拖拽上传与文件夹层级管理，桌面端与手机浏览器体验同样顺手。
- **轻量易部署与基础安全防护**：仅需少量 Python 依赖，提供 `control.py` 交互式菜单与后台启停命令；内置共享目录沙箱，严格拦截路径穿越并清洗非法文件名。

---

## 目录结构

```text
lan-file-share/
├── control.py             # 后台服务启停 / 重启 / 状态查看与交互式控制台
├── server.py              # FastAPI 后端服务与网卡探测逻辑
├── requirements.txt       # Python 依赖清单
├── static/
│   └── index.html         # 零依赖响应式网页前端（含内置离线二维码与在线预览）
├── shared/                # 默认共享文件夹（个人上传文件默认被 Git 忽略）
│   └── 欢迎使用.txt
└── docs/
    └── images/
        └── preview.png    # 脱敏网页预览图
```

---

## 快速开始

### 环境要求

- Python `3.10` 及以上版本

### 1. 克隆项目并安装依赖

```bash
git clone https://github.com/w965/lan-file-share.git
cd lan-file-share
pip install -r requirements.txt
```

### 2. 启动与管理服务

#### 方式一：使用控制脚本（推荐，支持后台运行）

直接启动交互式控制台（Windows 下也可双击运行 `control.py`）：

```bash
python control.py
```

或使用命令行子命令管理后台服务：

```bash
python control.py start              # 后台启动服务（默认端口 8000）
python control.py start --port 9000  # 指定端口后台启动
python control.py status             # 查看服务运行状态与所有局域网 IP
python control.py restart            # 重启服务
python control.py stop               # 停止后台服务
```

#### 方式二：直接运行服务端（支持自定义共享目录）

如需在前台运行或指定其他本地目录作为共享根目录，可直接运行 `server.py`：

```bash
python server.py --host 0.0.0.0 --port 8000 --dir /path/to/your/folder
```

也可以通过环境变量配置：

- `LAN_SHARE_DIR`：共享文件夹路径（默认 `./shared`）
- `LAN_SHARE_PORT`：服务监听端口（默认 `8000`）

---

## API 概览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/` | 返回 Web 前端页面 |
| `GET` | `/api/network` | 获取主机名、端口、共享目录名及本机活跃 IPv4 网卡列表 |
| `GET` | `/api/files?path=` | 列出指定子目录下的文件与文件夹 |
| `GET` | `/api/download?path=&preview=0` | 下载或在线预览指定文件（`preview=1` 内联预览，支持 Range 播放） |
| `POST` | `/api/upload?path=` | 流式上传一个或多个文件至目标目录 |
| `POST` | `/api/mkdir` | 在指定目录下新建文件夹 |
| `POST` | `/api/delete` | 删除指定文件或文件夹 |

---

## 局域网连接与安全提示

1. **同一局域网**：确保手机/其他设备与运行服务的电脑连接在同一个路由器或 Wi-Fi 下。
2. **防火墙放行**：首次在 Windows 上运行时，请在防火墙弹窗中点击 **允许访问**，并将当前网络设为 **专用网络**；Linux / macOS 如开启防火墙请放行对应端口（默认 `8000`）。
3. **仅限受信任局域网使用**：本工具面向个人/家庭/办公局域网的快速互传场景，**默认不包含账号密码鉴权，且允许删除共享目录内的文件**，请勿将其直接暴露在公网或不可信的公共 Wi-Fi 环境中。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
