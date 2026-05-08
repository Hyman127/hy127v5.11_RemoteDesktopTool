# 方案 A：自建 RustDesk 远程桌面方案 — 详细实施文档

## 复核修正摘要

本版基于 RustDesk 官方自托管、Docker 和客户端配置文档重新复核，修正重点如下：

| 问题 | 修正 |
|---|---|
| 端口表少了 `21114`，且把可选 Web 端口写得不够清楚 | 明确基础 OSS 最小开放 `21115-21117/TCP` + `21116/UDP`，Web Client 和 Pro 端口按需开放 |
| Docker Compose 示例含未使用的 network 配置 | 删除无效网络段，保留官方推荐的 Linux `network_mode: "host"` |
| Key 被描述成“私有网络访问控制” | 改为“客户端信任自建服务器的公钥”，访问控制仍靠密码、确认、白名单和权限策略 |
| `hbbr -k` 被误写成限速/防滥用手段 | 删除误导性示例，防滥用改靠最小端口、流量监控、Key 不公开和必要时轮换 |
| 客户端批量部署方式偏旧 | 改为官方仍维护的导入/导出配置、`rustdesk.exe --config`、Pro 自定义客户端生成器 |
| systemd 二进制部署默认 root 运行 | 增加独立 `rustdesk` 系统用户和 `network-online.target` |
| 带宽配置按固定档位估算，容易低估中继压力 | 改为按并发中继路数和单路码率计算，并说明 5 Mbps 只适合低并发自用 |
| Docker 使用 `latest`，升级不可回滚 | 改为固定版本标签；本文复核日期为 2026-05-07，示例使用当前 GitHub Release / Docker Hub latest 指向的 `1.1.15` |
| SSH/UFW 加固顺序可能导致远程锁死 | 改为先确认并放通最终 SSH 端口，再启用 UFW |
| 私钥备份只说明备份文件，未说明保护方式 | 增加 `umask 077`、加密/异地备份和恢复演练要求 |

## 一、方案概述

### 1.1 目标
搭建一套**完全自主可控**的轻量级远程桌面系统，满足以下需求：
- 远程屏幕控制（鼠标 + 键盘）
- 剪贴板文本同步、文件传输；文件级“复制粘贴”在不同平台表现不完全一致，第一版按独立文件传输能力验收
- 稳定的连接（不依赖任何第三方厂商服务器）
- 数据加密，保障隐私

### 1.2 技术选型
**RustDesk**（开源远程桌面，AGPL 协议）+ **自建中继服务器**

为什么选 RustDesk：
- Rust 编写，内存占用小、性能高、稳定
- 协议加密（NaCl 端到端加密）
- 跨平台：Windows / macOS / Linux / Android / iOS；iOS 通常只能作为控制端，Web 客户端需要额外端口、HTTPS 反向代理，先作为可选项
- 支持自建 ID 服务器和中继服务器，**数据不经过官方**
- 功能对标向日葵/ToDesk：远程控制、文件传输、剪贴板同步、多显示器、文字聊天

### 1.3 整体架构

```
                       +------------------+
                       |   ID 服务器       |
                       |   (hbbs:21116)   |
                       |   设备注册/发现    |
                       +------------------+
                              ^   ^
                              |   |
        +---------------------+   +---------------------+
        |                                               |
+---------------+                               +---------------+
|   被控端 A     |  <----- 直连(P2P) ----->     |   控制端 B     |
|  (家里电脑)    |                               |  (公司笔记本)  |
+---------------+                               +---------------+
        |                                               |
        |       直连失败时走中继                          |
        +--------------> +----------------+ <-----------+
                         |  中继服务器     |
                         |  (hbbr:21117)  |
                         |  转发加密流量    |
                         +----------------+
```

- **hbbs**：ID/Rendezvous 服务器，负责设备登记、连接撮合、NAT 穿透打洞
- **hbbr**：Relay 中继服务器，P2P 打洞失败时转发流量
- **客户端**：被控端 + 控制端使用同一份程序（互为主控/被控）

---

## 二、服务器准备

### 2.1 推荐配置

| 项目 | 最低 | 推荐 |
|---|---|---|
| CPU | 1 核 | 2 核 |
| 内存 | 1 GB | 2 GB |
| 带宽 | 3 Mbps（低码率、少量中继） | 5-10 Mbps 起步；多人并发按公式估算 |
| 存储 | 10 GB | 20 GB |
| 系统 | Ubuntu 20.04+ / Debian 11+ / CentOS 7+ | Ubuntu 22.04/24.04 LTS |

> **注意**：中继流量按云厂商出口带宽计费。5 Mbps 只能支撑少量低/中画质中继，并不等于能稳定承载多人同时远控。容量估算建议按：
>
> ```text
> 服务器公网出口带宽 >= 并发中继路数 × 单路实际码率 × 1.3
> ```
>
> 例如单路 1080P 中等画质常见为 4-8 Mbps，画面变化剧烈或高质量设置时可能更高；如果预计 2 路同时走中继，应按 10-20 Mbps 级别规划。经常跑中继时，每月流量可能达几十到数百 GB，建议选**包月固定带宽**而非按流量计费。

### 2.2 网络与端口

| 端口 | 协议 | 用途 | 基础 OSS 是否必须对外 |
|---|---|---|---|
| 21114 | TCP | Pro API / Web 控制台 | 否，OSS 不需要 |
| 21115 | TCP | NAT 类型测试 | 是 |
| 21116 | TCP | hbbs TCP 打洞/连接服务 | 是 |
| 21116 | UDP | hbbs ID 注册与心跳 | 是 |
| 21117 | TCP | hbbr 中继 | 是 |
| 21118 | TCP | Web Client WebSocket | 否，不用 Web 客户端可关闭 |
| 21119 | TCP | Web Client WebSocket | 否，不用 Web 客户端可关闭 |

**腾讯云安全组入方向推荐**：

```text
基础自用 OSS:
    TCP 21115-21117
    UDP 21116

需要 Web Client:
    额外开放 TCP 21118-21119，并配置 HTTPS 反向代理

RustDesk Server Pro:
    额外开放 TCP 21114，或通过 HTTPS 反向代理走 443
```

不要为了省事默认放通 `21114-21119` 全部端口；按实际功能最小开放即可。

### 2.3 域名（可选但推荐）
建议绑定一个域名指向服务器 IP，比如 `rd.example.com`，后续客户端配置和证书更新更方便。

### 2.4 部署前检查清单

```bash
# 确认系统与架构
cat /etc/os-release
uname -m

# 确认服务器公网 IP
curl -4 ifconfig.me

# 确认本机防火墙状态
sudo ufw status verbose || true

# 确认端口尚未被占用
sudo ss -tulnp | grep -E "2111[4-9]" || true
```

腾讯云控制台还要同步确认：

```text
1. 安全组入方向已开放基础 OSS 端口。
2. 服务器带宽是固定带宽还是按流量计费。
3. 如果使用域名，A 记录已解析到当前公网 IP。
4. SSH 最终管理端口已确认，安全组和 UFW 都会同步放通。
```

---

## 三、部署步骤

### 3.1 方式一：Docker Compose（推荐）

#### 3.1.1 安装 Docker
```bash
# Ubuntu/Debian
curl -fsSL https://get.docker.com | bash
sudo systemctl enable --now docker
sudo usermod -aG docker $USER  # 重新登录生效
docker compose version          # 确认 Compose 插件可用
```

#### 3.1.2 创建部署目录
```bash
mkdir -p ~/rustdesk-server && cd ~/rustdesk-server
mkdir -p data
```

#### 3.1.3 编写 docker-compose.yml
```yaml
services:
  hbbs:
    container_name: hbbs
    image: rustdesk/rustdesk-server:1.1.15
    command: hbbs -r <你的服务器公网IP或域名>:21117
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

说明：
- 把 `<你的服务器公网IP或域名>` 替换为实际值，不要保留尖括号。
- `network_mode: "host"` 适合 Linux 云服务器，官方也推荐作为 Docker Compose 的简单可靠方案。
- `hbbs -r ...:21117` 显式告诉客户端中继服务器地址；如果 hbbr 不在同一台机器、端口不是默认值，必须这样配置。
- 官方 OSS Docker 示例中 `hbbr` 不需要额外参数；两项服务共享同一个 `./data:/root`，会使用同一套服务端密钥。
- `./data` 必须持久化，里面的 `id_ed25519` 和 `id_ed25519.pub` 丢失后客户端需要重新配置 Key。
- 不建议长期使用 `rustdesk/rustdesk-server:latest`。本文复核日期为 2026-05-07，GitHub Release 和 Docker Hub 的 `latest` 当前指向 `1.1.15`。实际部署前可到官方 Release/Docker Hub 再确认最新稳定版本，并固定到明确标签。

#### 3.1.4 启动
```bash
docker compose up -d
docker compose ps
docker compose logs --tail 80 hbbs
docker compose logs --tail 80 hbbr
```

#### 3.1.5 获取公钥
启动后 hbbs 会自动生成密钥对：
```bash
cat ~/rustdesk-server/data/id_ed25519.pub
```
记下输出的字符串（形如 `xxxxxxxxxxxxxxxx=`），客户端配置要用。

### 3.2 方式二：二进制直接部署

```bash
# 下载固定版本（以 x86_64 为例，arm 用户换成 armv7/arm64v8）
RUSTDESK_SERVER_VERSION=1.1.15
wget https://github.com/rustdesk/rustdesk-server/releases/download/${RUSTDESK_SERVER_VERSION}/rustdesk-server-linux-amd64.zip
unzip rustdesk-server-linux-amd64.zip
sudo mv amd64/hbbs amd64/hbbr /usr/local/bin/
sudo chmod +x /usr/local/bin/hbbs /usr/local/bin/hbbr
```

说明：不要在长期运行环境里直接使用 `releases/latest`。升级前先确认目标版本、备份 `/var/lib/rustdesk/id_ed25519*`，并保留上一版二进制用于回滚。

创建 systemd 服务：

```bash
sudo useradd --system --home /var/lib/rustdesk --shell /usr/sbin/nologin rustdesk 2>/dev/null || true
sudo install -d -o rustdesk -g rustdesk -m 750 /var/lib/rustdesk

# /etc/systemd/system/hbbs.service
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
ExecStart=/usr/local/bin/hbbs -r <服务器IP>:21117
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# /etc/systemd/system/hbbr.service
sudo tee /etc/systemd/system/hbbr.service > /dev/null <<EOF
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

sudo systemctl daemon-reload
sudo systemctl enable --now hbbs hbbr
sudo systemctl status hbbs hbbr
```

公钥位置：`/var/lib/rustdesk/id_ed25519.pub`

---

## 四、客户端配置

### 4.1 下载客户端
官方下载页：https://rustdesk.com/

各平台都有原生客户端，安装后**首次启动**进入设置。

### 4.2 设置自建服务器
打开 RustDesk → 右上角三点菜单 → **网络** → 解锁（输入系统密码）：

| 字段 | 填入 |
|---|---|
| ID 服务器 | `<服务器IP>:21116` 或域名 |
| 中继服务器 | 留空（hbbs 启动参数已指定，自动下发）|
| API 服务器 | 留空，OSS 不需要；Pro 才需要 |
| Key | 第三步获取的公钥字符串 |

保存后回到主界面，左上角 ID 下方应显示 **就绪** 状态（绿色圆点）。

### 4.3 多端部署
所有要互联的设备都按 4.2 配置同样的 ID 服务器和 Key。

注意：Key 的作用是让客户端信任并使用你的自建 RustDesk Server，不等于访问控制名单。真正决定能否控制某台设备的，仍然是被控端的密码、确认弹窗、白名单、权限设置和无人值守策略。

### 4.4 批量部署（多台机器）
优先使用官方文档仍在维护的方式：

1. 先在一台客户端手动配置服务器。
2. 在客户端「设置 → 网络」导出服务器配置。
3. 在其它客户端「设置 → 网络」导入配置，或用命令行导入：

```powershell
rustdesk.exe --config "<导出的配置字符串>"
```

Windows 静默安装后可继续设置无人值守密码：

```powershell
rustdesk.exe --silent-install
rustdesk.exe --install-service
rustdesk.exe --config "<导出的配置字符串>"
rustdesk.exe --password "<强密码>"
```

`rustdesk-host=...,key=...,.exe` 这类通过文件名预置配置的方式在社区中出现过，但当前官方客户端部署文档主推 Pro 自定义客户端生成器和 `--config`。自用 OSS 部署不要把文件名预置作为唯一方案，实际使用前必须在目标版本上验证。

---

## 五、安全加固

### 5.1 启用密码（必做）
被控端 → 设置 → **安全** → 设置「永久密码」（强密码 12 位以上）。

如果是无人值守远控，建议关闭「允许使用一次性密码」并启用永久密码；如果是临时协助他人，保留一次性密码和人工确认会更安全。

### 5.2 限制访问 IP
被控端 → 设置 → 安全 → **白名单 IP**，只允许已知的控制端 IP 接入。

如果控制端经常使用手机热点、异地宽带或动态公网 IP，白名单可能导致自己连不上。自用场景可以先不启用 IP 白名单，改用强密码、设备确认和最小权限；等控制端网络稳定后再收紧。

### 5.3 服务器端防火墙
启用 UFW 前，先确认当前 SSH 连接不会被切断。原则是：**先放通最终 SSH 管理端口，再启用防火墙**。

```bash
# 仅允许必要端口
sudo ufw allow 21115:21117/tcp
sudo ufw allow 21116/udp

# 如果 SSH 仍使用 22 端口
sudo ufw allow 22/tcp

# 如果已改成其它 SSH 端口，例如 22222，则改为：
# sudo ufw allow 22222/tcp

sudo ufw enable
```

如果启用 Web Client，再额外开放：

```bash
sudo ufw allow 21118:21119/tcp
```

### 5.4 SSH 加固
- 禁用 root 密码登录
- 如需改默认 22 端口，必须先在云安全组和 UFW 同步放通新端口，再重启 SSH
- 仅密钥登录

### 5.5 Key 与私钥边界
`id_ed25519.pub` 是客户端要填写的公钥，不是传统意义上的私钥。它泄露后，第三方并不能直接控制你的客户端；控制权限仍取决于被控端密码、确认弹窗、白名单和权限策略。

但公钥和服务器地址组合起来，等同于暴露了你的自建 RustDesk 服务入口。第三方可能尝试把客户端接入你的 hbbs/hbbr，造成中继流量消耗或日志噪声。因此不要把服务器地址和 Key 公开发布到网页、群聊或安装包下载页。

真正必须严格保护的是：

```text
data/id_ed25519
```

它是服务端私钥。丢失会导致你的服务身份泄露；删除或覆盖会导致所有客户端 Key 失效，需要重新配置。

### 5.6 版本升级与回滚
不要无人值守自动拉取 `latest`。稳定使用时采用“固定版本、先备份、再升级、可回滚”的流程。

```bash
cd ~/rustdesk-server

# 升级前备份密钥，备份文件按敏感文件处理
umask 077
tar czf rustdesk-key-backup-$(date +%F).tar.gz data/id_ed25519 data/id_ed25519.pub

# 手动把 docker-compose.yml 中 image 标签改成目标版本后再执行
docker compose pull && docker compose up -d
docker compose ps
docker compose logs --tail 80 hbbs
docker compose logs --tail 80 hbbr
```

如果升级后客户端大量未就绪或中继失败，立即把 `docker-compose.yml` 的镜像标签改回上一版本，再执行 `docker compose up -d` 回滚。升级窗口建议安排在无人使用远控的时间段。

---

## 六、稳定性优化

### 6.1 P2P 连接率提升
- 服务器选**国内多线 BGP** 节点，主要改善 hbbs/hbbr 的可达性和中继链路质量；它不能改变两端 NAT 类型
- IPv6 能提升直连机会，但需要两端网络、系统防火墙和 RustDesk 客户端都支持。自建服务器场景下，如需 IPv6 打洞，应在客户端高级设置确认 `enable-ipv6-punch = Y`，并做实测
- 双方网络都在对称型 NAT 时必走中继，无解，靠中继带宽兜底

### 6.2 中继性能调优
hbbr 是中继转发瓶颈，画面卡顿时优先看服务器出口带宽和跨运营商链路质量。

不要把 hbbr 启动参数理解成“限速”或“访问控制”。基础 OSS 防滥用主要靠：

```text
1. 不公开服务器地址和 Key，降低陌生客户端接入概率；这不是强访问控制。
2. 云安全组只开放 RustDesk 必要端口；条件允许时，用源 IP 白名单或 VPN 进一步收紧入口。
3. 每台被控端必须启用强密码、确认策略、权限限制和必要的 IP 白名单。
4. 监控出口流量和 hbbs/hbbr 日志；异常时轮换服务端 Key 并重新分发客户端配置。
5. 如果需要集中账号、设备分组、审计日志和权限下发，应评估 RustDesk Server Pro 或把访问入口放进 VPN。
6. 需要强制所有连接走中继时，再在 hbbs 中配置 ALWAYS_USE_RELAY=Y；这会显著增加服务器带宽消耗，且应先确认当前服务端镜像版本支持该环境变量。
```

### 6.3 监控
```bash
# 查看连接数
docker logs hbbs --tail 50

# 流量监控
sudo apt install vnstat
vnstat -i eth0 -d   # 按天统计
```

生产使用建议至少设置两类告警：
- 出口流量/带宽突增，避免中继被异常占用或按流量计费超支
- hbbs/hbbr 进程异常重启，避免客户端长时间显示未就绪

### 6.4 自动重启
systemd 已配置 `Restart=always`，崩溃 5 秒内自动拉起。Docker 同理 `restart: unless-stopped`。

### 6.5 备份
关键文件：`data/id_ed25519` 和 `data/id_ed25519.pub`。**丢失则所有客户端要重新配置 Key**。
```bash
# 定期备份到对象存储或本地，备份文件按敏感文件处理
cd ~/rustdesk-server
umask 077
tar czf rustdesk-backup-$(date +%F).tar.gz ~/rustdesk-server/data
```

备份要求：
- 至少保留一份异地备份，避免服务器磁盘损坏后连同密钥一起丢失
- 备份文件如上传对象存储，应启用私有读写和服务端加密，必要时再做客户端侧加密
- 每次升级前做一次临时备份；每季度至少做一次恢复演练
- 恢复时先停止 hbbs/hbbr，把旧的 `data/` 目录恢复到原路径，再启动服务并确认客户端 Key 不需要重配

---

## 七、验证测试

### 7.1 服务器侧检查
```bash
# 端口监听
sudo ss -tlnp | grep -E "2111[5-9]"
sudo ss -ulnp | grep 21116

# 进程
docker ps | grep hbb

# 日志无报错
docker logs hbbs --tail 30
docker logs hbbr --tail 30
```

### 7.2 客户端侧检查
- 主界面显示 **就绪**（绿点）= ID 服务器连通
- 双方 ID 都显示 9 位数字
- 首次连接输入对方 ID + 永久密码，应能 5 秒内进入桌面

### 7.3 性能基线
| 场景 | 期望 |
|---|---|
| 局域网直连 | 延迟通常 < 30ms，帧率取决于被控端硬件编码、分辨率和客户端设置 |
| 跨地域 P2P | 延迟通常 50-150ms，画质随网络自动适应 |
| 走中继 | 延迟和码率受服务器出口带宽、跨运营商质量和并发路数限制 |
| 剪贴板文本 | < 1 秒 |
| 文件传输 | 受双方带宽决定 |

---

## 八、运维与维护

### 8.1 日常命令速查
```bash
# 查看状态
docker compose ps

# 重启
docker compose restart

# 升级
# 先改 docker-compose.yml 的 image 固定版本标签，再执行
docker compose pull && docker compose up -d

# 查看实时日志
docker compose logs -f

# 完全停止
docker compose down
```

### 8.2 故障排查

| 现象 | 可能原因 | 排查 |
|---|---|---|
| 客户端显示「未就绪」 | 端口未通 | `Test-NetConnection 服务器IP -Port 21116` 或 `nc -zv 服务器IP 21116` |
| 能连但画面卡顿 | 中继带宽瓶颈 | 监控服务器出口带宽 |
| 提示 Key 不匹配 | 公钥粘贴错误 | 重新复制 `id_ed25519.pub` 内容 |
| 偶尔断线 | NAT 表项过期 | 客户端开启「保活」 |
| 连接超时 | 安全组拦截 | 检查腾讯云安全组规则 |

### 8.3 升级 RustDesk Server
```bash
cd ~/rustdesk-server
umask 077
tar czf rustdesk-key-backup-$(date +%F).tar.gz data/id_ed25519 data/id_ed25519.pub

# 修改 docker-compose.yml 中 image 标签到目标版本，例如从 1.1.15 改到新稳定版
docker compose pull
docker compose up -d
# 数据卷 ./data 不会丢，密钥保留
```

---

## 九、成本估算

### 9.1 服务器成本（腾讯云为例）

| 配置 | 月费 | 适用场景 |
|---|---|---|
| 轻量应用 2核2G 4Mbps | ¥40 左右 | 1-3 人自用，少量中继 |
| 轻量应用 2核4G 5Mbps | ¥70 左右 | 5-10 人账号量，但只适合低并发中继 |
| CVM 2核2G 5Mbps（按量） | ¥60-100 | 灵活伸缩，价格以云厂商实时计费为准 |

### 9.2 流量成本
- 直连 P2P：服务器只走少量信令，流量几乎为 0
- 官方安装文档给出的 1920x1080 中继流量范围约为 30 K/s 到 3 M/s，具体取决于分辨率设置和画面更新频率
- 中继场景：1080P 中等画质常见约 0.5-1 MB/s，1 小时 = 1.8-3.6 GB；高动态画面或高画质设置会更高
- 建议选**包月固定带宽**套餐，避免按流量超支

### 9.3 隐形成本
- 域名（可选）：约 ¥50/年
- 备案（中国大陆服务器，部分运营商要求）：免费但耗时
- 备份存储（COS）：忽略不计

**总计：每月 ¥40 起，年成本 ¥500 左右**，性价比远超向日葵企业版。

---

## 十、扩展功能（可选）

完成基础部署后，可按需添加：

### 10.1 Web 客户端
RustDesk 支持浏览器访问被控端（实验性），需要额外开放 21118/21119 端口并使用 https。

### 10.2 Pro 版功能
官方 Pro 版（付费）提供：
- 设备管理后台
- 用户/权限分组
- 审计日志
- 地址簿同步

自用版基本用不上。

### 10.3 二次开发
源码：https://github.com/rustdesk/rustdesk

可改造方向：
- 自定义 LOGO/启动页
- 内嵌固定服务器配置（编译时写死）
- 增加水印、操作录制
- 集成自家认证系统

参考项目：https://github.com/rustdesk/rustdesk/wiki

---

## 十一、实施时间表

| 阶段 | 工作内容 | 耗时 |
|---|---|---|
| Day 1 | 购买服务器、配置安全组、部署 hbbs/hbbr | 1-2 小时 |
| Day 1 | 客户端安装与配置，连通性测试 | 30 分钟 |
| Day 2 | 安全加固（防火墙、密码、白名单）| 1 小时 |
| Day 3 | 稳定性观察、流量监控、备份脚本 | 1 小时 |
| 之后 | 按需运维，每月一次升级检查 | 10 分钟/次 |

**首次部署到稳定使用：累计约半天工作量。**

---

## 十二、附录

### 12.1 相关链接
- 官方网站：https://rustdesk.com/
- 服务端仓库：https://github.com/rustdesk/rustdesk-server
- 客户端仓库：https://github.com/rustdesk/rustdesk
- 部署文档：https://rustdesk.com/docs/zh-cn/self-host/
- RustDesk Server OSS Docker 文档：https://rustdesk.com/docs/en/self-host/rustdesk-server-oss/docker/
- RustDesk Docker Hub Tags：https://hub.docker.com/r/rustdesk/rustdesk-server/tags
- RustDesk 客户端配置文档：https://rustdesk.com/docs/en/self-host/client-configuration/
- RustDesk 客户端部署文档：https://rustdesk.com/docs/en/self-host/client-deployment/
- RustDesk Client 文档：https://rustdesk.com/docs/en/client/
- 中文社区：https://github.com/rustdesk/rustdesk/discussions

### 12.2 常见命令清单
```bash
# === 服务器端 ===
# 查看公钥
cat ~/rustdesk-server/data/id_ed25519.pub

# 查看服务状态
docker compose ps

# 查看日志
docker compose logs -f hbbs
docker compose logs -f hbbr

# 重启
docker compose restart

# 升级
# 先改 docker-compose.yml 的 image 固定版本标签，再执行
docker compose pull && docker compose up -d

# 备份
umask 077
tar czf backup-$(date +%F).tar.gz ~/rustdesk-server/data

# === 客户端端口测试（在控制端执行）===
Test-NetConnection <服务器IP> -Port 21116   # Windows PowerShell
nc -zv <服务器IP> 21116                    # Linux/macOS
nc -zv <服务器IP> 21117
```

### 12.3 客户端配置参数表（高级）
位于客户端配置文件：
- Windows: `%AppData%\RustDesk\config\RustDesk2.toml`
- macOS: `~/Library/Preferences/com.carriez.RustDesk/RustDesk2.toml`
- Linux: `~/.config/rustdesk/RustDesk2.toml`

关键字段：
```toml
rendezvous_server = "rd.example.com:21116"
relay-server = ""
api-server = ""
key = "xxxxxxxxxxxxxxxx="
enable-ipv6-punch = "Y"  # 只有在两端网络和客户端版本都支持 IPv6 打洞时再启用并实测
```

---

**文档结束**

部署中遇到具体问题，可按第八节故障排查表逐项检查；如需进一步定制（自动化部署脚本、监控告警、批量分发客户端），可在该文档基础上扩展。
