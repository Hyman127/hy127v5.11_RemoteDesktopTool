#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RustDesk 自建服务器 一键部署工具
用法: python3 deploy.py
访问: 通过 SSH 隧道 -> http://localhost:8888
      ssh -L 8888:localhost:8888 ubuntu@<服务器IP>
"""

import os
import re
import json
import time
import subprocess
import urllib.request
from flask import Flask, request, jsonify, send_file, Response, stream_with_context

app = Flask(__name__)

# ── 常量 ──────────────────────────────────────────────────────────────────────
SERVER_VERSION  = "1.1.15"
CLIENT_VERSION  = "1.4.6"
CLIENT_FILENAME = f"rustdesk-{CLIENT_VERSION}-x86_64.exe"
CLIENT_URL      = (
    f"https://github.com/rustdesk/rustdesk/releases/download/"
    f"{CLIENT_VERSION}/{CLIENT_FILENAME}"
)
CLIENT_SAVE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), CLIENT_FILENAME)
KEY_PATH        = "/var/lib/rustdesk/id_ed25519.pub"
DATA_DIR        = "/var/lib/rustdesk"
HBBS_BIN        = "/usr/local/bin/hbbs"
HBBR_BIN        = "/usr/local/bin/hbbr"
SERVER_ZIP_URL  = (
    f"https://github.com/rustdesk/rustdesk-server/releases/download/"
    f"{SERVER_VERSION}/rustdesk-server-linux-amd64.zip"
)

# ── 工具函数 ──────────────────────────────────────────────────────────────────
def run_cmd(cmd, input_text=None, timeout=120):
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            input=input_text, timeout=timeout
        )
        return result.returncode == 0, (result.stdout + result.stderr).strip()
    except subprocess.TimeoutExpired:
        return False, "命令执行超时"
    except Exception as e:
        return False, str(e)

def get_status():
    _, h1 = run_cmd(["systemctl", "is-active", "hbbs"])
    _, h2 = run_cmd(["systemctl", "is-active", "hbbr"])
    pubkey = ""
    ok, key = run_cmd(["sudo", "cat", KEY_PATH])
    if ok:
        pubkey = key.strip()
    return {
        "hbbs":             h1.strip() == "active",
        "hbbr":             h2.strip() == "active",
        "pubkey":           pubkey,
        "server_installed": os.path.exists(HBBS_BIN) and os.path.exists(HBBR_BIN),
        "client_ready":     os.path.exists(CLIENT_SAVE_PATH),
    }

def get_public_ip():
    for url in ["https://ifconfig.me", "https://api.ipify.org"]:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                ip = r.read().decode().strip()
                if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
                    return ip
        except Exception:
            continue
    return ""

def validate_host(host):
    """只允许合法 IP 或域名，杜绝 shell 注入"""
    return bool(re.match(r"^[a-zA-Z0-9.\-]{1,253}$", host))

# ── SSE 安装/卸载生成器 ───────────────────────────────────────────────────────
def sse(msg, kind="log"):
    return f"data: {json.dumps({'kind': kind, 'msg': msg})}\n\n"

def install_stream(server_ip):
    yield sse("━━━ 开始安装 RustDesk Server ━━━", "info")
    time.sleep(0.2)

    # 1. 依赖
    yield sse("📦 [1/6] 安装系统依赖 wget / unzip …")
    ok, out = run_cmd(["sudo", "apt-get", "install", "-y", "wget", "unzip"])
    yield sse(out[:400] if out else "（无输出）")
    if not ok:
        yield sse("❌ 依赖安装失败，请检查网络或 sudo 权限", "error")
        yield sse("__DONE__", "done"); return
    yield sse("✅ 依赖就绪")

    # 2. 下载服务端
    zip_path = f"/tmp/rustdesk-server-{SERVER_VERSION}.zip"
    yield sse(f"⬇️  [2/6] 下载 RustDesk Server v{SERVER_VERSION} …")
    ok, out = run_cmd(["wget", "-q", "--show-progress", "-O", zip_path, SERVER_ZIP_URL], timeout=180)
    if not ok:
        yield sse(f"❌ 下载失败: {out[:300]}", "error")
        yield sse("__DONE__", "done"); return
    yield sse("✅ 下载完成")

    # 3. 解压 & 安装二进制
    yield sse("📂 [3/6] 解压并安装 hbbs / hbbr …")
    extract_dir = "/tmp/rustdesk-server-extract"
    run_cmd(["rm", "-rf", extract_dir])
    ok, out = run_cmd(["unzip", "-o", zip_path, "-d", extract_dir])
    if not ok:
        yield sse(f"❌ 解压失败: {out[:300]}", "error")
        yield sse("__DONE__", "done"); return
    for bin_name in ["hbbs", "hbbr"]:
        src = f"{extract_dir}/amd64/{bin_name}"
        dst = f"/usr/local/bin/{bin_name}"
        ok, out = run_cmd(["sudo", "mv", src, dst])
        if not ok:
            yield sse(f"❌ 安装 {bin_name} 失败: {out}", "error")
            yield sse("__DONE__", "done"); return
    run_cmd(["sudo", "chmod", "+x", HBBS_BIN, HBBR_BIN])
    yield sse("✅ 二进制安装完成")

    # 4. 创建系统用户 & 数据目录
    yield sse("👤 [4/6] 创建 rustdesk 系统用户与数据目录 …")
    run_cmd(["sudo", "useradd", "--system", "--home", DATA_DIR,
             "--shell", "/usr/sbin/nologin", "rustdesk"])
    run_cmd(["sudo", "install", "-d", "-o", "rustdesk", "-g", "rustdesk", "-m", "750", DATA_DIR])
    yield sse("✅ 用户与目录就绪")

    # 5. 写 systemd 服务文件
    yield sse("⚙️  [5/6] 写入 systemd 服务文件 …")
    hbbs_svc = f"""[Unit]
Description=RustDesk hbbs
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=rustdesk
Group=rustdesk
WorkingDirectory={DATA_DIR}
ExecStart={HBBS_BIN} -r {server_ip}:21117
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"""
    hbbr_svc = f"""[Unit]
Description=RustDesk hbbr
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=rustdesk
Group=rustdesk
WorkingDirectory={DATA_DIR}
ExecStart={HBBR_BIN}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"""
    for svc_name, svc_content in [("hbbs", hbbs_svc), ("hbbr", hbbr_svc)]:
        proc = subprocess.run(
            ["sudo", "tee", f"/etc/systemd/system/{svc_name}.service"],
            input=svc_content, text=True, capture_output=True
        )
        if proc.returncode != 0:
            yield sse(f"❌ 写入 {svc_name}.service 失败", "error")
            yield sse("__DONE__", "done"); return
    yield sse("✅ 服务文件写入完成")

    # 6. 启动服务
    yield sse("▶️  [6/6] 启动并设为开机自启 …")
    run_cmd(["sudo", "systemctl", "daemon-reload"])
    ok, out = run_cmd(["sudo", "systemctl", "enable", "--now", "hbbs", "hbbr"])
    yield sse(out[:300] if out else "")
    time.sleep(2)

    _, s1 = run_cmd(["systemctl", "is-active", "hbbs"])
    _, s2 = run_cmd(["systemctl", "is-active", "hbbr"])
    if s1.strip() == "active" and s2.strip() == "active":
        yield sse("✅ hbbs 和 hbbr 均已运行")
    else:
        yield sse(f"⚠️  服务状态异常 — hbbs:{s1.strip()} hbbr:{s2.strip()}", "warn")

    # 读取公钥
    time.sleep(1)
    ok, pubkey = run_cmd(["sudo", "cat", KEY_PATH])
    if ok and pubkey.strip():
        yield sse(pubkey.strip(), "pubkey")

    yield sse("🎉 安装完成！", "success")
    yield sse("__DONE__", "done")


def uninstall_stream():
    yield sse("━━━ 开始卸载 RustDesk Server ━━━", "info")
    time.sleep(0.2)

    yield sse("⏹️  停止并禁用服务 …")
    run_cmd(["sudo", "systemctl", "disable", "--now", "hbbs", "hbbr"])
    yield sse("✅ 服务已停止")

    yield sse("🗑️  删除服务文件 …")
    for f in ["/etc/systemd/system/hbbs.service", "/etc/systemd/system/hbbr.service"]:
        run_cmd(["sudo", "rm", "-f", f])
    run_cmd(["sudo", "systemctl", "daemon-reload"])
    yield sse("✅ 服务文件已删除")

    yield sse("🗑️  删除二进制文件 …")
    run_cmd(["sudo", "rm", "-f", HBBS_BIN, HBBR_BIN])
    yield sse("✅ 二进制已删除")

    yield sse("⚠️  数据目录 /var/lib/rustdesk 已保留（含密钥，如需删除请手动执行）", "warn")
    yield sse("🏁 卸载完成", "success")
    yield sse("__DONE__", "done")


# ── API 路由 ──────────────────────────────────────────────────────────────────
@app.route("/api/status")
def api_status():
    return jsonify(get_status())

@app.route("/api/detect-ip")
def api_detect_ip():
    return jsonify({"ip": get_public_ip()})

@app.route("/api/install")
def api_install():
    server_ip = request.args.get("ip", "").strip()
    if not server_ip or not validate_host(server_ip):
        return Response("data: {\"kind\":\"error\",\"msg\":\"IP 格式不正确\"}\n\n",
                        mimetype="text/event-stream")
    return Response(
        stream_with_context(install_stream(server_ip)),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

@app.route("/api/uninstall")
def api_uninstall():
    return Response(
        stream_with_context(uninstall_stream()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

@app.route("/api/download-client")
def api_download_client():
    """在服务器端下载 Windows 客户端，返回进度 SSE"""
    def _stream():
        if os.path.exists(CLIENT_SAVE_PATH):
            yield sse(f"✅ 客户端已存在，无需重复下载", "success")
            yield sse("__DONE__", "done")
            return
        yield sse(f"⬇️  正在下载 RustDesk 客户端 v{CLIENT_VERSION} …")
        try:
            urllib.request.urlretrieve(CLIENT_URL, CLIENT_SAVE_PATH)
            size_mb = os.path.getsize(CLIENT_SAVE_PATH) / 1024 / 1024
            yield sse(f"✅ 下载完成（{size_mb:.1f} MB）", "success")
        except Exception as e:
            yield sse(f"❌ 下载失败: {e}", "error")
        yield sse("__DONE__", "done")
    return Response(
        stream_with_context(_stream()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

@app.route("/client/<filename>")
def serve_client(filename):
    if filename != CLIENT_FILENAME:
        return "Not found", 404
    if not os.path.exists(CLIENT_SAVE_PATH):
        return "客户端文件尚未下载，请先点击「下载客户端」", 404
    return send_file(CLIENT_SAVE_PATH, as_attachment=True, download_name=CLIENT_FILENAME)

# ── 前端页面（内嵌 HTML）────────────────────────────────────────────────────
PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RustDesk 自建服务器 — 一键部署</title>
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
<style>
  body{background:#f0f4f8;font-family:'Segoe UI',system-ui,sans-serif}
  .card{border:none;border-radius:16px;box-shadow:0 4px 24px rgba(0,0,0,.08)}
  .step-bar .step{flex:1;text-align:center;padding:10px 4px;font-size:.82rem;color:#aaa;border-bottom:3px solid #e0e0e0;cursor:default;transition:.2s}
  .step-bar .step.active{color:#0d6efd;border-color:#0d6efd;font-weight:600}
  .step-bar .step.done{color:#198754;border-color:#198754}
  .log-box{background:#0d1117;color:#c9d1d9;font-family:monospace;font-size:.82rem;
           border-radius:10px;padding:16px;height:280px;overflow-y:auto;white-space:pre-wrap}
  .log-box .l-info{color:#58a6ff}
  .log-box .l-success{color:#3fb950}
  .log-box .l-warn{color:#d29922}
  .log-box .l-error{color:#f85149}
  .log-box .l-pubkey{color:#ffa657;font-weight:bold}
  .key-box{background:#1e2329;color:#ffa657;font-family:monospace;font-size:.9rem;
           border-radius:8px;padding:12px 16px;word-break:break-all}
  .notice-box{background:#fff8e1;border-left:4px solid #ffc107;border-radius:8px;padding:16px}
  .badge-port{background:#e8f4fd;color:#0d6efd;border-radius:6px;padding:3px 10px;
              font-family:monospace;font-size:.88rem;margin:2px}
  #step-4{display:none}
</style>
</head>
<body>
<div class="container py-4" style="max-width:760px">

  <!-- 标题 -->
  <div class="text-center mb-4">
    <h3 class="fw-bold mb-1">🖥️ RustDesk 自建服务器</h3>
    <div class="text-muted small">一键部署工具 &nbsp;·&nbsp; Server v""" + SERVER_VERSION + r"""&nbsp;·&nbsp; Client v""" + CLIENT_VERSION + r"""</div>
  </div>

  <!-- 步骤条 -->
  <div class="d-flex step-bar mb-4 card p-0 overflow-hidden">
    <div class="step active" id="st1">① 用户须知</div>
    <div class="step" id="st2">② 服务器配置</div>
    <div class="step" id="st3">③ 执行安装</div>
    <div class="step" id="st4">④ 完成配置</div>
  </div>

  <!-- ── 步骤 1：用户须知 ── -->
  <div id="step-1" class="card p-4">
    <h5 class="fw-bold mb-3">📋 使用前须知</h5>
    <div class="notice-box mb-3">
      <p class="mb-2"><strong>本工具将在当前 Linux 服务器上自动完成以下操作：</strong></p>
      <ul class="mb-0 small">
        <li>安装 <code>hbbs</code>（ID 注册/信令服务）和 <code>hbbr</code>（中继服务）至 <code>/usr/local/bin/</code></li>
        <li>创建系统用户 <code>rustdesk</code> 及数据目录 <code>/var/lib/rustdesk/</code></li>
        <li>生成 Ed25519 服务端密钥对（用于客户端身份验证）</li>
        <li>注册并启用 systemd 服务，设置开机自启</li>
        <li>提供 RustDesk Windows 客户端下载（v""" + CLIENT_VERSION + r"""，官方 GitHub 来源）</li>
      </ul>
    </div>

    <div class="mb-3">
      <p class="fw-semibold mb-2">🔐 隐私与数据说明</p>
      <ul class="small text-muted">
        <li>所有远程连接数据经自建服务器中转，<strong>不经过 RustDesk 官方服务器</strong></li>
        <li>服务端私钥仅保存在本机 <code>/var/lib/rustdesk/id_ed25519</code>，请妥善保管</li>
        <li>本工具不收集任何用户信息，不发送任何遥测数据</li>
        <li>客户端访问控制依赖被控端设置的<strong>永久密码</strong>，请务必设置强密码</li>
      </ul>
    </div>

    <div class="mb-3">
      <p class="fw-semibold mb-2">⚙️ 运行要求</p>
      <ul class="small text-muted">
        <li>Linux x86_64（Ubuntu 20.04+ 推荐）</li>
        <li>当前用户具有 <code>sudo</code> 权限</li>
        <li>服务器可访问公网（用于下载二进制）</li>
        <li>腾讯云/阿里云安全组需开放：TCP 21115-21117、UDP 21116</li>
      </ul>
    </div>

    <div class="mb-3">
      <p class="fw-semibold mb-2">⚠️ 注意事项</p>
      <ul class="small text-muted">
        <li>安装完成后请<strong>立即停止</strong>本部署工具（Ctrl+C），不要长期暴露管理界面</li>
        <li>卸载操作会删除服务和二进制，但<strong>不会删除密钥</strong>，如需彻底清除请手动删除 <code>/var/lib/rustdesk/</code></li>
        <li>升级前务必备份 <code>/var/lib/rustdesk/id_ed25519</code>，丢失后所有客户端需重新配置</li>
      </ul>
    </div>

    <div class="form-check mb-4">
      <input class="form-check-input" type="checkbox" id="agree">
      <label class="form-check-label" for="agree">
        我已阅读以上说明，了解本工具的功能与风险，同意继续
      </label>
    </div>
    <button class="btn btn-primary px-4" id="btn-agree" disabled onclick="goStep(2)">
      下一步 →
    </button>
  </div>

  <!-- ── 步骤 2：配置 ── -->
  <div id="step-2" class="card p-4" style="display:none">
    <h5 class="fw-bold mb-3">⚙️ 服务器配置</h5>

    <div class="mb-4">
      <label class="form-label fw-semibold">服务器公网 IP / 域名</label>
      <div class="input-group">
        <input type="text" class="form-control font-monospace" id="server-ip"
               placeholder="例：170.106.136.229 或 rd.example.com">
        <button class="btn btn-outline-secondary" onclick="detectIp()">自动检测</button>
      </div>
      <div class="form-text">客户端将通过此地址连接到您的服务器</div>
    </div>

    <div class="mb-4">
      <p class="fw-semibold mb-2">📡 将开放的端口（需在云安全组中放通）</p>
      <div>
        <span class="badge-port">TCP 21115</span>
        <span class="badge-port">TCP 21116</span>
        <span class="badge-port">TCP 21117</span>
        <span class="badge-port">UDP 21116</span>
      </div>
      <div class="form-text mt-1">不使用 Web 客户端时，21118/21119 无需开放</div>
    </div>

    <div class="mb-4">
      <p class="fw-semibold mb-2">📦 将安装的版本</p>
      <div class="small text-muted">
        <div>服务端：RustDesk Server OSS <strong>v""" + SERVER_VERSION + r"""</strong></div>
        <div>客户端（可选下载）：RustDesk <strong>v""" + CLIENT_VERSION + r"""</strong> Windows x86_64</div>
      </div>
    </div>

    <div class="d-flex gap-2">
      <button class="btn btn-outline-secondary" onclick="goStep(1)">← 返回</button>
      <button class="btn btn-primary px-4" id="btn-install" onclick="startInstall()">
        🚀 开始安装
      </button>
    </div>
  </div>

  <!-- ── 步骤 3：安装中 ── -->
  <div id="step-3" class="card p-4" style="display:none">
    <h5 class="fw-bold mb-3">🔧 安装进行中…</h5>
    <div class="log-box" id="log-box">等待开始…</div>
    <div class="mt-3 d-flex align-items-center gap-3">
      <div class="spinner-border spinner-border-sm text-primary" id="spin" role="status"></div>
      <span id="install-status" class="small text-muted">正在执行，请稍候…</span>
    </div>
  </div>

  <!-- ── 步骤 4：完成 ── -->
  <div id="step-4" class="card p-4">
    <h5 class="fw-bold mb-3 text-success">🎉 安装完成！</h5>

    <!-- 服务状态 -->
    <div class="d-flex gap-3 mb-4">
      <span class="badge bg-success fs-6">hbbs ● 运行中</span>
      <span class="badge bg-success fs-6">hbbr ● 运行中</span>
    </div>

    <!-- 公钥 -->
    <div class="mb-4">
      <p class="fw-semibold mb-2">🔑 服务端 Key（客户端配置时粘贴此内容）</p>
      <div class="key-box" id="pubkey-display">读取中…</div>
      <button class="btn btn-sm btn-outline-secondary mt-2" onclick="copyKey()">📋 复制 Key</button>
    </div>

    <!-- 客户端配置说明 -->
    <div class="mb-4">
      <p class="fw-semibold mb-2">📱 客户端配置方法（两台 Windows 电脑都要做）</p>
      <ol class="small">
        <li>安装 RustDesk 客户端（见下方下载）</li>
        <li>点右上角 <code>≡</code> 三横线 → <strong>网络</strong> → 解锁</li>
        <li>填入：<br>
          &nbsp;&nbsp;• ID 服务器：<code id="id-server-display">-</code><br>
          &nbsp;&nbsp;• 中继服务器：<em>留空</em><br>
          &nbsp;&nbsp;• API 服务器：<em>留空</em><br>
          &nbsp;&nbsp;• Key：<em>上方公钥字符串</em>
        </li>
        <li>保存，主界面出现 <span class="text-success">●</span> <strong>就绪</strong> 即成功</li>
        <li><strong>被控端</strong>：设置 → 安全 → 设置永久密码（12位以上）</li>
        <li><strong>控制端</strong>：输入被控端 9 位 ID → 连接 → 输入密码</li>
      </ol>
    </div>

    <!-- 下载客户端 -->
    <div class="mb-4 p-3 bg-light rounded-3">
      <p class="fw-semibold mb-2">⬇️ 下载 Windows 客户端（v""" + CLIENT_VERSION + r"""）</p>
      <p class="small text-muted mb-3">先在服务器端下载，再通过本页面获取安装包</p>
      <div id="dl-log" class="log-box mb-2" style="height:100px;display:none"></div>
      <div class="d-flex gap-2 flex-wrap">
        <button class="btn btn-outline-primary btn-sm" id="btn-dl-server" onclick="downloadClient()">
          📥 服务器下载客户端
        </button>
        <a class="btn btn-success btn-sm" id="btn-dl-local" href="/client/""" + CLIENT_FILENAME + r"""" style="display:none">
          💾 保存到本地
        </a>
      </div>
    </div>

    <!-- 安全提示 -->
    <div class="alert alert-warning small mb-4">
      <strong>⚠️ 安全提示：</strong>安装完成后请关闭本工具（终端 Ctrl+C），
      不要长期开放 8888 端口。密钥备份：<code>sudo cp /var/lib/rustdesk/id_ed25519 ~/rustdesk-key.pem</code>
    </div>

    <!-- 卸载 -->
    <div class="border-top pt-3">
      <p class="text-muted small mb-2">如需卸载 RustDesk Server：</p>
      <button class="btn btn-outline-danger btn-sm" onclick="confirmUninstall()">🗑️ 卸载服务</button>
    </div>
  </div>

  <!-- 卸载确认弹窗 -->
  <div class="modal fade" id="modal-uninstall" tabindex="-1">
    <div class="modal-dialog modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h6 class="modal-title text-danger">⚠️ 确认卸载</h6>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body small">
          <p>将执行以下操作：</p>
          <ul>
            <li>停止并禁用 hbbs / hbbr 服务</li>
            <li>删除 <code>/usr/local/bin/hbbs</code> 和 <code>hbbr</code></li>
            <li>删除 systemd 服务文件</li>
          </ul>
          <p class="text-warning mb-0">⚠️ <strong>不会删除</strong> <code>/var/lib/rustdesk/</code> 目录（密钥保留）</p>
        </div>
        <div class="modal-footer">
          <button class="btn btn-secondary btn-sm" data-bs-dismiss="modal">取消</button>
          <button class="btn btn-danger btn-sm" onclick="startUninstall()">确认卸载</button>
        </div>
      </div>
    </div>
  </div>

</div><!-- /container -->

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
<script>
let serverIp = "";
let pubkey   = "";

// ── 步骤切换 ──────────────────────────────────────────────────────────────
function goStep(n) {
  [1,2,3,4].forEach(i => {
    document.getElementById(`step-${i}`).style.display = i===n ? "block" : "none";
    const el = document.getElementById(`st${i}`);
    el.className = "step" + (i===n ? " active" : i<n ? " done" : "");
  });
  if (n===2 && !serverIp) detectIp();
}

document.getElementById("agree").addEventListener("change", e => {
  document.getElementById("btn-agree").disabled = !e.target.checked;
});

// ── 自动检测 IP ───────────────────────────────────────────────────────────
function detectIp() {
  fetch("/api/detect-ip").then(r=>r.json()).then(d => {
    if (d.ip) document.getElementById("server-ip").value = d.ip;
  });
}

// ── 安装 ──────────────────────────────────────────────────────────────────
function startInstall() {
  serverIp = document.getElementById("server-ip").value.trim();
  if (!serverIp) { alert("请填写服务器 IP 或域名"); return; }
  goStep(3);
  const log = document.getElementById("log-box");
  log.textContent = "";
  const es = new EventSource(`/api/install?ip=${encodeURIComponent(serverIp)}`);
  es.onmessage = e => {
    const d = JSON.parse(e.data);
    if (d.kind === "done") {
      es.close();
      document.getElementById("spin").style.display = "none";
      document.getElementById("install-status").textContent = "安装结束，请查看上方日志";
      setTimeout(loadDone, 800);
      return;
    }
    if (d.kind === "pubkey") { pubkey = d.msg; return; }
    const line = document.createElement("div");
    line.className = {
      info:"l-info", success:"l-success", warn:"l-warn", error:"l-error"
    }[d.kind] || "";
    line.textContent = d.msg;
    log.appendChild(line);
    log.scrollTop = log.scrollHeight;
    if (d.kind === "success") document.getElementById("install-status").textContent = d.msg;
  };
  es.onerror = () => {
    es.close();
    document.getElementById("install-status").textContent = "连接中断，请刷新页面";
  };
}

// ── 完成页 ────────────────────────────────────────────────────────────────
function loadDone() {
  fetch("/api/status").then(r=>r.json()).then(d => {
    pubkey = d.pubkey || pubkey;
    document.getElementById("pubkey-display").textContent = pubkey || "（读取失败，请手动执行 sudo cat /var/lib/rustdesk/id_ed25519.pub）";
    document.getElementById("id-server-display").textContent = serverIp + ":21116";
    goStep(4);
    if (d.client_ready) {
      document.getElementById("btn-dl-local").style.display = "inline-flex";
    }
  });
}

function copyKey() {
  navigator.clipboard.writeText(pubkey).then(() => alert("Key 已复制到剪贴板"));
}

// ── 下载客户端 ────────────────────────────────────────────────────────────
function downloadClient() {
  const log = document.getElementById("dl-log");
  log.style.display = "block";
  log.textContent = "";
  document.getElementById("btn-dl-server").disabled = true;
  const es = new EventSource("/api/download-client");
  es.onmessage = e => {
    const d = JSON.parse(e.data);
    if (d.kind === "done") {
      es.close();
      document.getElementById("btn-dl-server").disabled = false;
      if (d.msg !== "__DONE__") return;
      fetch("/api/status").then(r=>r.json()).then(s => {
        if (s.client_ready) {
          document.getElementById("btn-dl-local").style.display = "inline-flex";
        }
      });
      return;
    }
    const line = document.createElement("div");
    line.className = {success:"l-success",error:"l-error",warn:"l-warn"}[d.kind]||"";
    line.textContent = d.msg;
    log.appendChild(line);
    log.scrollTop = log.scrollHeight;
  };
}

// ── 卸载 ──────────────────────────────────────────────────────────────────
function confirmUninstall() {
  new bootstrap.Modal(document.getElementById("modal-uninstall")).show();
}

function startUninstall() {
  bootstrap.Modal.getInstance(document.getElementById("modal-uninstall")).hide();
  goStep(3);
  const log = document.getElementById("log-box");
  log.textContent = "";
  document.getElementById("install-status").textContent = "正在卸载…";
  document.getElementById("spin").style.display = "";
  const es = new EventSource("/api/uninstall");
  es.onmessage = e => {
    const d = JSON.parse(e.data);
    if (d.kind === "done") { es.close(); return; }
    const line = document.createElement("div");
    line.className = {success:"l-success",error:"l-error",warn:"l-warn",info:"l-info"}[d.kind]||"";
    line.textContent = d.msg;
    log.appendChild(line);
    log.scrollTop = log.scrollHeight;
  };
}

// 初始加载：检查是否已安装
fetch("/api/status").then(r=>r.json()).then(d => {
  if (d.server_installed && d.hbbs && d.hbbr && d.pubkey) {
    pubkey = d.pubkey;
    serverIp = "（已检测到运行中的服务）";
    document.getElementById("id-server-display").textContent = "（请填写你的服务器IP）:21116";
    document.getElementById("pubkey-display").textContent = pubkey;
    if (d.client_ready) document.getElementById("btn-dl-local").style.display = "inline-flex";
  }
});
</script>
</body>
</html>"""

@app.route("/")
def index():
    return PAGE

# ── 启动 ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("  RustDesk 一键部署工具")
    print("=" * 60)
    print()
    print("  本工具仅监听 localhost，请通过 SSH 隧道访问：")
    print()
    print("  ssh -L 8888:localhost:8888 ubuntu@<服务器IP>")
    print("  然后浏览器打开 http://localhost:8888")
    print()
    print("  安装完成后请按 Ctrl+C 关闭本工具")
    print("=" * 60)
    app.run(host="127.0.0.1", port=8888, debug=False, threaded=True)
