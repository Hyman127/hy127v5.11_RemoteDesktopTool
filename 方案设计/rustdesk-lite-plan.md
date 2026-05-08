# RustDesk 自建远程桌面 — 个人轻量版方案

> 适用场景：个人/家庭，2-10 台设备互控，1-2 路并发。
> 主方案：二进制 + systemd（无需 Docker）。

---

## 一、原理速览

RustDesk 自建服务只有两个程序：

```
hbbs  —— ID 服务器：设备注册、互相发现、NAT 打洞
hbbr  —— 中继服务器：P2P 直连失败时转发加密流量
```

客户端连接流程：

```
两台设备 → 都向 hbbs 注册 → hbbs 撮合打洞
  └─ 打洞成功 → P2P 直连（服务器几乎不占流量）
  └─ 打洞失败 → 走 hbbr 中继（占服务器带宽）
```

OSS 版**没有设备数授权限制**，个人注册几十台设备没问题。
核心瓶颈是：**同时走中继的路数 × 单路码率 ≤ 服务器上行带宽**。

---

## 二、服务器选型

### 2.1 带宽参考（核心决策）

| 服务器带宽 | 个人实际体验 |
|---|---|
| 3–5 Mbps | 1 路中继基本可用，低画质/办公和低并发场景够用 |
| 5–10 Mbps | 1–2 路中继更稳，低画质/办公和低并发场景够用 |
| 20 Mbps+ | 多路中继或高画质需求 |

> 官方给出 1920×1080 中继流量范围约 30 KB/s–3 MB/s（即 0.24–24 Mbps），办公类场景约 100 KB/s（约 0.8 Mbps）。
> P2P 直连时服务器流量接近 0，只走信令心跳。
> 容量估算：并发中继路数 × 单路 Mbps × 1.3 ≤ 服务器出口 Mbps。

### 2.2 最低配置

| 项目 | 个人自用建议 |
|---|---|
| CPU | 1 核 |
| 内存 | 512 MB–1 GB |
| 带宽 | 5 Mbps 固定带宽（选包月，不选按流量） |
| 存储 | 5 GB |
| 系统 | Ubuntu 22.04 / 24.04 LTS |

### 2.3 端口开放（腾讯云/阿里云安全组）

个人自用只开这四条：

```
TCP  21115–21117   入方向
UDP  21116         入方向
SSH  22（或你改的端口）
```

不用 Web Client，21118/21119 不开。

---

## 三、部署（二进制 + systemd，主方案）

### 3.1 下载二进制

```bash
# 安装依赖
sudo apt update && sudo apt install -y wget unzip

# 确认架构（x86_64 → amd64；aarch64 → arm64v8）
uname -m

RUSTDESK_SERVER_VERSION=1.1.15
ARCH="amd64"          # aarch64 机器改为 arm64v8
wget https://github.com/rustdesk/rustdesk-server/releases/download/${RUSTDESK_SERVER_VERSION}/rustdesk-server-linux-${ARCH}.zip
unzip rustdesk-server-linux-${ARCH}.zip
sudo mv ${ARCH}/hbbs ${ARCH}/hbbr /usr/local/bin/
sudo chmod +x /usr/local/bin/hbbs /usr/local/bin/hbbr
```

> 部署前在 [GitHub Releases](https://github.com/rustdesk/rustdesk-server/releases) 确认最新稳定版本，替换上面的版本号。

### 3.2 创建专用用户和数据目录

```bash
sudo useradd --system --home /var/lib/rustdesk --shell /usr/sbin/nologin rustdesk
sudo install -d -o rustdesk -g rustdesk -m 750 /var/lib/rustdesk
```

> 用独立用户跑服务：万一 hbbs/hbbr 有漏洞，影响范围限制在这个用户内，不会直接拿到 root。

### 3.3 创建 systemd 服务

**第一步：设置服务器地址变量（替换引号内的值，再执行后续命令）**

```bash
# 查询公网 IP
curl -4 ifconfig.me

# 设置变量（替换为实际 IP 或域名，不保留引号内的示例文字）
SERVER_HOST="你的公网IP或域名"   # 例：SERVER_HOST="170.106.136.229"

echo "将使用：$SERVER_HOST"      # 确认变量正确再继续
```

**hbbs.service**

```bash
sudo tee /etc/systemd/system/hbbs.service > /dev/null <<EOF
[Unit]
Description=RustDesk hbbs
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=rustdesk
Group=rustdesk
WorkingDirectory=/var/lib/rustdesk
ExecStart=/usr/local/bin/hbbs -r ${SERVER_HOST}:21117
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
```

**hbbr.service**

```bash
sudo tee /etc/systemd/system/hbbr.service > /dev/null <<'EOF'
[Unit]
Description=RustDesk hbbr
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=rustdesk
Group=rustdesk
WorkingDirectory=/var/lib/rustdesk
ExecStart=/usr/local/bin/hbbr
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
```

### 3.4 启动并设为开机自启

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hbbs hbbr
sudo systemctl status hbbs hbbr
```

### 3.5 获取公钥（客户端配置用）

```bash
sudo cat /var/lib/rustdesk/id_ed25519.pub
```

记下输出字符串（形如 `xxxxxxxxxxxxxxxx=`），客户端填 Key 时用。

---

## 四、防火墙（UFW）

**原则：先放通 SSH，再启用 UFW，避免把自己锁在外面。**

```bash
sudo ufw allow 22/tcp          # 如已改 SSH 端口，改为实际端口
sudo ufw allow 21115:21117/tcp
sudo ufw allow 21116/udp
sudo ufw enable
sudo ufw status
```

---

## 五、客户端配置

### 5.1 下载客户端

各平台原生客户端：https://rustdesk.com/

### 5.2 填写自建服务器

打开 RustDesk → 右上角三点菜单 → **网络** → 解锁：

| 字段 | 填入 |
|---|---|
| ID 服务器 | `<服务器公网IP>:21116` |
| 中继服务器 | 留空（hbbs 启动参数已指定，自动下发）|
| API 服务器 | 留空（OSS 不需要）|
| Key | 第 3.5 步获取的公钥字符串 |

保存后主界面显示绿点「就绪」= 配置成功。

### 5.3 被控端设置永久密码

被控端 → 设置 → **安全** → 设置「永久密码」（12 位以上，字母+数字+符号）。

无人值守远控：关闭「允许一次性密码」，只用永久密码。

### 5.4 多台设备

所有设备都按 5.2 填同样的 ID 服务器 + Key，互相输入对方 ID 即可连接。

> **Key 说明**：Key 是服务端公钥，用于让客户端信任并加密连接到你自建的服务器，不是访问控制名单。真正决定能否控制某台设备的是：被控端的永久密码、确认弹窗、白名单和权限设置。

---

## 六、三个必要保障（轻量版）

### 6.1 备份私钥（防止重配所有客户端）

```bash
# 备份到本地，妥善保存这个文件
sudo install -m 600 -o "$USER" -g "$USER" /var/lib/rustdesk/id_ed25519 ~/rustdesk-key-backup.pem
sudo install -m 644 -o "$USER" -g "$USER" /var/lib/rustdesk/id_ed25519.pub ~/rustdesk-key-backup.pub
```

> 丢了私钥 = 服务器身份变了 = 所有客户端 Key 失效，需逐台重配。
> 只需备份一次，把文件拷到本地电脑保存即可。

### 6.2 保留旧版本（防止升级翻车）

```bash
# 升级前：先停服务，再备份旧版二进制
sudo systemctl stop hbbs hbbr
sudo cp /usr/local/bin/hbbs /usr/local/bin/hbbs.bak
sudo cp /usr/local/bin/hbbr /usr/local/bin/hbbr.bak
# 下载新版 zip，解压，mv 覆盖 /usr/local/bin/hbbs hbbr
sudo systemctl start hbbs hbbr
sudo systemctl status hbbs hbbr    # 确认启动成功再离开
```

升级后服务异常时，直接换回去：

```bash
sudo systemctl stop hbbs hbbr
sudo cp /usr/local/bin/hbbs.bak /usr/local/bin/hbbs
sudo cp /usr/local/bin/hbbr.bak /usr/local/bin/hbbr
sudo systemctl start hbbs hbbr
sudo systemctl status hbbs hbbr
```

> 人在外面时远控入口断了才是最麻烦的情况，保留旧版 5 分钟能恢复。

### 6.3 专用用户运行（已在 3.2 完成）

hbbs/hbbr 用 `rustdesk` 用户运行，不用 root。出问题影响范围只在该用户。

---

## 七、日常运维（速查）

```bash
# 查看状态
sudo systemctl status hbbs hbbr

# 查看日志
sudo journalctl -u hbbs -n 50
sudo journalctl -u hbbr -n 50

# 重启
sudo systemctl restart hbbs hbbr

# 升级流程（先停服务，再替换，再启动）
sudo systemctl stop hbbs hbbr
sudo cp /usr/local/bin/hbbs /usr/local/bin/hbbs.bak   # 备份旧版
sudo cp /usr/local/bin/hbbr /usr/local/bin/hbbr.bak
# 下载新版 zip，解压，mv 覆盖 /usr/local/bin/hbbs hbbr
sudo systemctl start hbbs hbbr
sudo systemctl status hbbs hbbr                         # 确认启动成功再离开
```

---

## 八、验证连通性

### 服务器端

```bash
# 端口监听
sudo ss -tlnp | grep -E "2111[5-7]"
sudo ss -ulnp | grep 21116

# 服务在运行
sudo systemctl is-active hbbs hbbr

# 日志无报错
sudo journalctl -u hbbs --since "5 minutes ago"
```

### 客户端

- 主界面显示绿点「就绪」= ID 服务器连通
- 输入对方 ID + 永久密码，5 秒内进入桌面 = 全链路正常

### 故障速查

| 现象 | 原因 | 排查 |
|---|---|---|
| 客户端「未就绪」 | 端口未通/安全组未开 | `nc -zv <服务器IP> 21116` |
| Key 不匹配 | 公钥粘贴有误 | 重新 `cat /var/lib/rustdesk/id_ed25519.pub` |
| 能连但画面卡 | 中继带宽不足 | 检查服务器出口带宽使用率 |
| 偶尔断线 | NAT 表项过期 | 客户端开启「保活」 |

---

## 九、可选：Docker Compose 部署

如果你后续有容器化管理需求，可改用 Docker：

```yaml
# ~/rustdesk-server/docker-compose.yml
services:
  hbbs:
    container_name: hbbs
    image: rustdesk/rustdesk-server:1.1.15
    command: hbbs -r <服务器公网IP>:21117
    volumes:
      - ./data:/root
    network_mode: "host"
    depends_on:
      - hbbr
    restart: unless-stopped

  hbbr:
    container_name: hbbr
    image: rustdesk/rustdesk-server:1.1.15
    command: hbbr
    volumes:
      - ./data:/root
    network_mode: "host"
    restart: unless-stopped
```

```bash
docker compose up -d
cat ~/rustdesk-server/data/id_ed25519.pub   # 获取公钥
```

---

## 十、参考链接

- 官方自建文档：https://rustdesk.com/docs/en/self-host/
- Server OSS 安装：https://rustdesk.com/docs/en/self-host/rustdesk-server-oss/install/
- 客户端下载：https://rustdesk.com/
- 服务端 Release：https://github.com/rustdesk/rustdesk-server/releases
