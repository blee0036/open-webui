# Open WebUI 团队版部署指南

本指南带你在一台 Linux 服务器上从零部署团队版 Open WebUI。部署完成后：

- 员工用飞书／Lark 企业账号登录，直接使用管理员接入的模型；
- 员工在项目里上传资料、对话，让 Agent 运行 Python、生成图表和 Excel；
- 管理员给每个人分配套餐，按请求次数或按 Token 金额控制模型用量。

本指南面向**全新部署**。已经在用 Open WebUI 的部署，请按[现有部署升级](TEAM_WORKSPACES.md#upgrade)操作。

整个流程分 9 步：

1. [准备服务器](#prepare)
2. [填写配置并启动](#start)
3. [配置 HTTPS 并创建管理员](#https)
4. [接入模型](#models)
5. [设置套餐和额度](#quota)
6. [接入飞书／Lark 企业登录](#sso)
7. [用普通成员账号试用](#trial)
8. [日常维护](#operations)
9. [常见问题](#troubleshooting)

更细的规则（价格表达式、权限、备份恢复）见[配置与运维参考](TEAM_WORKSPACES.md)。

## 系统由哪些部分组成

| 服务         | 作用                                                                   |
| ------------ | ---------------------------------------------------------------------- |
| `open-webui` | 网页界面和后端：账号、项目、对话、模型连接、额度                       |
| `postgres`   | 数据库：账号、对话、额度账本，以及知识库向量（pgvector）               |
| `sandbox`    | 沙盒控制器：按需为每个“用户 × 项目”创建独立的 Linux 容器，用来运行代码 |
| `egress`     | 出网代理：用户开启公网访问后，沙盒通过它访问外网                       |
| `searxng`    | 自托管搜索引擎，DuckDuckGo 搜不到时的备用搜索                          |

三个自研镜像（WebUI、沙盒控制器、沙盒运行环境）由 GitHub Actions 预编译好，发布在 `ghcr.io/blee0036/`，支持 amd64 和 arm64。服务器只需要拉取，不用自己构建。

<a id="prepare"></a>

## 1. 准备服务器

### 服务器配置

推荐 **8 核 CPU、32 GB 内存**。内存大致这样分配：

| 用途                     | 内存                                              |
| ------------------------ | ------------------------------------------------- |
| 沙盒                     | 每个最多 2 GiB，默认最多同时运行 10 个，约 20 GiB |
| WebUI                    | 1–2 GB                                            |
| 本地 Embedding（bge-m3） | 2–3 GB                                            |
| 数据库和系统             | 剩余部分                                          |

内存更小的机器，按“每个沙盒 2 GiB”调低同时运行的沙盒数 `SANDBOX_MAX_RUNNING`，例如 16 GB 的机器设为 2–4。

### 需要准备的东西

- **软件**：Docker Engine、Docker Compose v2、`openssl`、`git`。
- **域名和证书**：一个员工能访问的 HTTPS 域名，例如 `https://ai.example.com`，以及反向代理（Nginx、Caddy 或公司已有网关）。
- **模型 API**：向网关管理员要三样东西：API 地址（如 `https://gateway.example.com/v1`）、API Key、可用的模型 ID。推荐先接公司已有的 New-API 或其他 OpenAI 兼容网关。

### 下载部署文件

```bash
git clone https://github.com/blee0036/open-webui.git
cd open-webui

# 确认工具都已安装
docker version
docker compose version
openssl version
```

后面所有命令都在这个 `open-webui` 目录下执行。

<a id="start"></a>

## 2. 填写配置并启动

### 2.1 创建配置文件

```bash
cp deploy/team/.env.example .env.team
chmod 600 .env.team
```

运行下面的命令 4 次，得到 4 个不同的随机值：

```bash
openssl rand -hex 32
```

打开 `.env.team`，按下表填写：

| 配置项                       | 填什么                                                                        |
| ---------------------------- | ----------------------------------------------------------------------------- |
| `WEBUI_URL`                  | 员工访问的完整地址，如 `https://ai.example.com`（末尾不加 `/`）               |
| `POSTGRES_PASSWORD`          | 第 1 个随机值，数据库密码                                                     |
| `WEBUI_SECRET_KEY`           | 第 2 个随机值，平台主密钥，也用来加密 SSO 和 MCP 凭据                         |
| `SANDBOX_CONTROLLER_KEY`     | 第 3 个随机值，WebUI 调用沙盒控制器时用的密钥                                 |
| `SEARXNG_SECRET`             | 第 4 个随机值，搜索服务密钥                                                   |
| `SANDBOX_EGRESS_DENY_HOSTS`  | 员工访问平台用的域名，多个用逗号分隔，如 `ai.example.com`                     |
| `SANDBOX_EGRESS_DENY_CIDRS`  | 一般留空。见下方说明                                                          |
| `SANDBOX_MAX_RUNNING`        | 最多同时运行的沙盒数，默认 `10`                                               |
| `SANDBOX_MEMORY`             | 每个沙盒的内存上限，默认 `2g`                                                 |
| `SANDBOX_SWAP`               | 每个沙盒在内存之外还能用多少 swap，默认 `0`（不用）。需要先在宿主机开 swap    |
| `SANDBOX_CPUS`               | 每个沙盒的 CPU 核数，默认 `1`                                                 |
| `SANDBOX_IDLE_SECONDS`       | 沙盒空闲多久后自动停止，默认 `600`（10 分钟）                                 |
| `SANDBOX_AGENT_WAIT_SECONDS` | 模型执行命令时最多排队多久，默认 `60` 秒，超时直接告诉模型沙盒忙              |
| `SANDBOX_EXECUTION_SECONDS`  | 模型单次执行命令最长多久，默认 `1800`（30 分钟）                              |
| `SANDBOX_ENABLE_BROWSER`     | 工作区自带浏览器（模型的浏览器工具和界面上的浏览器标签页），默认 `false` 关闭 |
| `SANDBOX_DISK_SCAN_SECONDS`  | 多久统计一次沙盒家目录占用（用于套餐里的沙盒存储上限），默认 `300` 秒         |
| `SANDBOX_SUBNET_POOL`        | 沙盒网络用的地址段，默认 `10.213.0.0/16`。见下方说明                          |
| `TEAM_IMAGE_TAG`             | 镜像版本，默认 `latest`。正式环境建议固定为 `sha-<提交号>` 或 `vX.Y.Z`        |
| `TEAM_BILLING_API_KEY`       | 一般留空。财务系统读取按月账单用的专用密钥，见 [5.4](#billing-api)            |
| `TEAM_BILLING_TIMEZONE`      | 按月账单按哪个时区分月、分日，默认 `Asia/Singapore`                           |

其余配置项保持默认即可：

- `OPEN_WEBUI_PORT=3000`：WebUI 在服务器本机 `127.0.0.1:3000` 上监听，供反向代理连接。
- `TEAM_DEPLOYMENT_NAME`、`SANDBOX_NAMESPACE`：部署名称，只有同一台机器部署多套时才需要改成不同的值。部署后不要再改，数据卷名称依赖它们。
- `PERSONAL_MCP_ALLOWED_PRIVATE_ORIGINS`：留空，员工的个人 MCP 只能连接公网地址。

**关于 `SANDBOX_SUBNET_POOL`**：每个运行中的沙盒占一个独立网络（`/28`，16 个地址），停止后归还。默认的 `10.213.0.0/16` 能分出 4096 个，同时运行再多沙盒也够用。Docker 自己的默认地址池只能分出大约 30 个网络，所以这里不用它。只有服务器所在内网或 VPN 已经用了 `10.213.x.x` 时才需要改，换成一段没人用的私有地址即可，例如 `10.214.0.0/16`。

**关于两个 `SANDBOX_EGRESS_DENY_*`**：沙盒里运行的是用户代码，它们决定这些代码不能访问哪些地址。沙盒默认已经无法访问所有内网地址（`10.x`、`172.16–31.x`、`192.168.x`、`127.x`、云厂商元数据地址等），也只能访问 80 和 443 端口。所以：

- `SANDBOX_EGRESS_DENY_HOSTS` 填平台自己的域名，防止沙盒绕回来访问平台。
- `SANDBOX_EGRESS_DENY_CIDRS` 只在平台有**公网 IP** 时才需要填，写成 `203.0.113.10/32` 这样的格式（`/32` 表示单个 IP），多个用逗号分隔。服务器只有内网 IP、通过 NAT 出网时留空。
- 如果有外部服务按公司出口 IP 设了白名单（比如云 API、合作方接口），沙盒的流量也来自同一个出口 IP，会被放行。把这些服务的域名也加进 `SANDBOX_EGRESS_DENY_HOSTS`。

填好后，把 `.env.team` 备份到安全的地方。以后重启和升级都继续用这份文件，里面的密钥一旦生成就固定下来，不能重新生成。

### 2.2 启动

```bash
# 检查配置。没有输出就是正确的；报错时按提示补齐配置项。
docker compose --env-file .env.team -f docker-compose.team.yaml config --quiet

# 拉取镜像
docker compose --env-file .env.team -f docker-compose.team.yaml pull

# 启动
docker compose --env-file .env.team -f docker-compose.team.yaml up -d

# 查看状态
docker compose --env-file .env.team -f docker-compose.team.yaml ps
```

正常状态：`postgres` 显示 `healthy`，其他 4 个服务显示 `running`。`runtime-image` 只负责拉取沙盒运行镜像，启动后立即退出，所以不在列表里（`ps -a` 中显示为 `Exited (0)`）。用户的沙盒容器在用户第一次运行代码时才创建。

在服务器上确认 WebUI 已经就绪：

```bash
curl -fsS http://127.0.0.1:3000/health   # 返回 {"status":true}
curl -fsS http://127.0.0.1:3000/ready    # 返回 HTTP 200
```

首次启动需要初始化数据库，可能要等一两分钟。一直没有就绪时，看日志找原因：

```bash
docker compose --env-file .env.team -f docker-compose.team.yaml logs --tail=100 open-webui
```

<a id="https"></a>

## 3. 配置 HTTPS 并创建管理员

### 3.1 配置反向代理

员工通过 HTTPS 域名访问平台，反向代理把请求转发到 `127.0.0.1:3000`。登录 Cookie 只在 HTTPS 下生效，所以必须走 HTTPS。

反向代理需要做到三点：转发 WebSocket、关闭响应缓冲（否则对话不会逐字输出）、设置较长的超时。下面是 Nginx 和 WebUI 在同一台机器上的配置示例，替换域名和证书路径即可：

```nginx
# 例如保存为 /etc/nginx/conf.d/open-webui.conf
map $http_upgrade $owui_connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80;
    server_name ai.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name ai.example.com;

    ssl_certificate     /etc/letsencrypt/live/ai.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ai.example.com/privkey.pem;

    # 允许上传的最大文件大小
    client_max_body_size 100m;

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $owui_connection_upgrade;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Nginx 如果运行在容器里，`127.0.0.1` 指的是 Nginx 容器自己，需要改成宿主机的地址。只需要开放 HTTPS 入口，数据库、沙盒控制器等端口都保持在内网。

### 3.2 创建管理员

**新数据库里第一个注册的账号自动成为管理员。** 所以在创建管理员之前，先把域名限制为只有你能访问（例如只对你的 IP 开放），创建完再开放给员工。

1. 浏览器打开 `https://ai.example.com`，看到首次设置页。
2. 填写姓名、邮箱、密码，点击 **创建管理员账号**。
3. 点击左下角头像，进入 **管理员面板**。

这个账号是应急入口，请妥善保管，并保留本地账号密码登录方式。

<a id="models"></a>

## 4. 接入模型

### 4.1 添加模型连接

进入 **管理员面板 → 设置 → 连接**，在 **OpenAI 接口连接** 中添加：

- **URL**：网关的 API 地址，以 `/v1` 结尾，例如 `https://gateway.example.com/v1`。
- **API 密钥**：网关给你的 Key。

点击 **验证连接**，通过后保存。

这里要填网关的最终地址：开启额度控制后，WebUI 不会跟随 HTTP 重定向。

验证一下：回到 **新对话**，选一个模型，发送“请只回复：连接成功”，收到回复就说明接通了。

### 4.2 成员可用的模型

接入的模型**自动对所有登录用户开放**，不需要逐个授权；新对话默认开启联网搜索，由模型自己判断什么时候搜索，成员可以在对话里关掉。代码执行、终端等能力也默认开启，工具调用默认使用原生模式，不需要逐个配置。

需要限制某个模型时（比如只给某个部门用），进入 **资源中心 → 模型**，在该模型的菜单里点 **访问**，改成指定用户或用户组。改过之后系统会保留你的设置，不会再自动改回公开。

想关闭“自动公开”，在 `docker-compose.team.yaml` 的 `open-webui` 服务里加上 `TEAM_PUBLIC_BASE_MODELS: 'false'`，之后新接入的模型只有管理员能用，需要手动授权。

### 4.3 设置默认模型和排序

模型列表默认按名称排序。要指定新对话默认使用的模型，进入 **管理员面板 → 设置 → 模型**，在该模型的菜单里点 **设为新对话默认模型**。在同一页拖动模型可以调整所有人看到的顺序。

### 4.4 联网搜索

联网搜索默认先用 **DuckDuckGo**，不需要 API Key。DuckDuckGo 出错、被限流或者没搜到结果时，会自动改用一起部署的 **SearXNG** 再搜一次，用户感觉不到切换。新对话默认开启搜索，模型自己决定什么时候搜；另有读取网页正文的工具（fetch），用于总结用户贴的链接。

主搜索引擎可以在 **管理员面板 → 设置 → 联网搜索** 里换；备用引擎由 `docker-compose.team.yaml` 里的 `WEB_SEARCH_FALLBACK_ENGINE` 决定，留空表示不回退。

### 4.5 画图和改图

成员在聊天里用一句话画图或改图，也可以从侧栏的 **图片** 页开始。支持 gpt-image 2.5、2.6 系列和 nano-banana 系列。

**添加连接**

进入 **管理员面板 → 设置 → 图像和视频**，打开 **图像生成** 和 **图片编辑**。

**管理图像连接** 可以先空着：一个都没加时，系统直接用聊天连接里的画图模型，所有成员都能用。只要加了一个，就改为只用这里的连接，聊天连接里的不再算。下面几种情况要单独添加：画图走另一个网关或另一把密钥、nano-banana 的上游是 Google 官方、想限制谁能画图。

| 系列        | 连接类型    | URL                                  |
| ----------- | ----------- | ------------------------------------ |
| gpt-image   | 兼容 OpenAI | `https://gateway.example.com/v1`     |
| nano-banana | Gemini      | `https://gateway.example.com/v1beta` |

nano-banana 走哪种连接，看 New-API 里它的渠道：

- **上游是 Google 官方**（Gemini 或 Vertex 类型的渠道）：按上表加 Gemini 连接。New-API 在这类渠道上的图片接口不接受 nano-banana。
- **上游是中转站**（高级自定义渠道，路由选 **全部路由**）：只加一个兼容 OpenAI 的连接，两个系列都在里面，不要再加 Gemini 连接。很多中转站的 Gemini 接口会把图片变成文字或链接，画幅也会丢，图片接口才是正常的。

两种连接都加了时，nano-banana 只走 Gemini 连接。画图报错 `The gateway sent the image as text`，就是该改用兼容 OpenAI 的连接。

模型 ID 留空即可，系统会自动列出这两个系列的模型，每个模型能选的画幅、清晰度和画质已经内置。默认模型在同一页选，不选就用列表里的第一个。

New-API 那边还要注意两点：没配价格的模型不会出现在列表里；`nano-banana-pro`、`nano-banana-2`、`gpt-image-2.5` 这类简称可以直接用，但上游是官方接口时，要在渠道里用模型重定向指到官方名。

新加的连接默认所有成员都能用，想限制就在连接弹窗里点 **访问** 修改。以前加的连接保持原来的权限，只有管理员能用的要手动改成公开。画图模型不会聊天，所以不出现在聊天模型列表里，管理员也看不到，只在图片菜单里选。

**让成员不用手动打开**

进入 **管理员面板 → 设置 → 模型**，展开 **模型默认设置 → 模型能力**，在 **默认功能** 里勾上 **图像生成**，对之后新接入的聊天模型生效。已经接入的聊天模型各有自己的默认功能，要在 **资源中心 → 模型** 里逐个编辑勾选。聊天模型需要支持工具调用；要改图还得支持识图。

**先配价格**

按金额计费时，没有价格的图片模型会拒绝请求。下面是官方价（2026 年 12 月，美元／百万 Token），网关价格不同时按比例改：

| 模型                                             | 价格表达式                                                            |
| ------------------------------------------------ | --------------------------------------------------------------------- |
| `gpt-image-2.5-*`、`gpt-image-2.6-*`             | `tier("standard", p * 5 + cr * 1.25 + img * 8 + img_cr * 2 + c * 30)` |
| `gemini-nano-banana-3`、`gemini-nano-banana-2.1` | `tier("standard", p * 1.5 + c * 7.5 + img_o * 30)`                    |
| `gemini-3-pro-image`                             | `tier("standard", p * 2 + c * 12 + img_o * 120)`                      |
| `gemini-3.1-flash-image`                         | `tier("standard", p * 0.5 + c * 3 + img_o * 60)`                      |
| `gemini-3.1-flash-lite-image`                    | `tier("standard", p * 0.25 + c * 1.5 + img_o * 30)`                   |

中转站常常不返回图片的 Token 数，按 Token 计价会几乎不扣钱。画一张后看一眼扣费，明显偏低就改成按张计价，New-API 和这里都要改。按官方 4K 价取上限，每张是：nano-banana-pro $0.25、nano-banana-2 $0.16、nano-banana-3 $0.12、nano-banana-2.1 $0.08，写法是 `tier("image", fixed(0.12)) * image_count`。

参考：nano-banana 3 一张 1K 图约 $0.034，4K 约 $0.113。一次出多张按张数计费；nano-banana 一次只能出一张，多张会拆成多次请求，按次套餐也就扣多次。

验证一下：新对话里打开图片，发送“画一只戴帽子的猫，16:9”，出图后点图上的 **改这张**，再发送“帽子改成红色”。

<a id="quota"></a>

## 5. 设置套餐和额度

额度有两种计量方式：

- **按请求次数**：每次调用模型扣 1 次。配置简单，适合先跑通。
- **按 Token 金额**：按每个模型的价格换算成美元扣费，计费规则与 New-API 完全一致（包括缓存读写）。需要先配置模型价格。

### 5.1 创建默认套餐

进入 **管理员面板 → 团队与额度 → 套餐管理**：

1. 在 **新建套餐** 中填写：
   - 名称：`标准套餐`
   - 计量方式：**模型 API 请求次数**
   - 基础额度：`1000`
   - 重置规则：**自然月**
   - 时区：`Asia/Singapore`
2. 点击 **保存套餐**。
3. 在 **默认套餐** 中选择 `标准套餐`，勾选 **启用团队工作区模式** 和 **启用模型额度控制**，点击 **保存配置**。

所有用户自动使用默认套餐。单独给某人指定过套餐后，他就不再跟随默认套餐的变化。

### 5.2 调整个人额度

**套餐管理** 页上方是全局设置（团队工作区开关、模型额度开关、默认套餐），下方是套餐列表，能看到每个套餐的计量方式、额度、重置周期和使用人数，可以直接编辑、设为默认、归档或恢复。计量方式和重置规则创建后不能改，需要时新建一个套餐再把成员换过去。

**成员额度** 页是所有成员的列表，可以按名称、邮箱或企业 ID 搜索，按套餐筛选，分页查看。每行显示成员的套餐、本周期用量进度条、剩余额度（超额标红）、本周期请求数和重置时间。每行有两个操作：

- **调整额度**：增加或扣减本周期额度，弹窗里能看到调整后的剩余和最近几次调整记录。只在本周期有效，下次重置时清零；扣减不能超过本周期总额。
- **更换套餐**：单独指定一个套餐，或者选“使用默认套餐”改回默认。计量方式或重置规则不同时，新套餐在当前周期结束后生效。

成员在侧栏的 **我的额度** 里能看到自己的剩余额度、重置时间和每次请求的明细。明细保留 90 天，过期自动删除，不影响余额；天数可用环境变量 `QUOTA_ENTRY_RETENTION_DAYS` 调整（`0` 表示永久保留）。

一次发送可能产生多次模型请求，例如工具调用后模型继续回答、自动生成标题，每次都会计量。运行 Python、调用 MCP、联网搜索和本地 Embedding 不消耗模型额度。

**免费保底模型**：价格为 0 的模型（例如表达式 `0`、`p * 0 + c * 0`、`tier("free", fixed(0))`，或倍率填 `0`）不受余额限制，余额为 0 甚至为负时也能用，按次套餐也不扣次数；用量照常记入统计，花销为 0。成员在付费模型上额度用完时，聊天界面会弹窗列出免费模型，点一下就切换并重新发送。

开启额度后，成员在模型选择列表里能看到每个模型的倍率，按 new-api 的习惯以 1× = 每百万输入 token $2 计：例如 `p * 3 + c * 15` 显示为 `输入×1.5 输出×7.5`；按上下文分档的价格（如 `len <= 200000 ? ... : ...`）在后面加 `+`，悬停显示“超过 200K 上下文”的倍率；按次价格显示为 `$0.04/次`；免费模型显示“免费”；按额度计费但没定价的模型显示“未定价”。列表里只显示倍率，不暴露价格表达式。

上游出错时会自动重试，默认最多再试 3 次（环境变量 `MODEL_REQUEST_RETRIES`，`0` 关闭），间隔 1、2、4 秒；上游给了 `Retry-After` 就按它等，超过 30 秒则不再重试，直接把错误交给调用方。会重试的情况：

- 返回 408、429 或 5xx 错误码（501、505 除外）；
- 连接失败，或者还没收到响应就断开；
- 空返回：没有任何内容就结束，或者返回体里只有错误；
- 流式输出在第一个字之前就断开。

为了能判断，流式回复会先等到第一段内容再开始转发。失败的那次请求按 0 结算，不扣额度，明细里能看到失败原因。已经开始输出之后再断开的，前半段已经发出去了，没法无缝重试，回复末尾会追加一条“回复不完整”的错误，由成员手动重新生成。连接超时不重试，以免等待时间成倍增加。上传文件的请求（例如语音转文字）也不重试。

**思考强度**：下面这些模型在输入框旁自动出现“思考强度”菜单，不用在模型里配置。默认是“默认”，即不传参数，由模型自己决定；选了某一档就发送 `reasoning_effort`（Responses 连接会转成 `reasoning.effort`）。

| 模型                                           | 档位                                                         |
| ---------------------------------------------- | ------------------------------------------------------------ |
| `gpt-5`、`gpt-5-mini`、`gpt-5-nano`            | 最低、低、中、高                                             |
| `gpt-5-codex`、`gpt-5.1`                       | 低、中、高                                                   |
| `gpt-5.1-codex-max`、`gpt-5.2` 至 `gpt-5.5`    | 低、中、高、超高                                             |
| `gpt-5.2-pro` 及以后的 `-pro`                  | 中、高、超高                                                 |
| `gpt-5.6` 及以后、`gpt-6*`                     | 低、中、高、超高、最大                                       |
| `claude-*-5*`、`claude-*-6*`                   | 低、中、高、超高、最大（new-api 换成该模型支持的最接近档位） |
| `gemini-3*`、`gemini-4*`（图片、语音模型除外） | 低、中、高（new-api 换成该模型的 thinking level）            |
| `deepseek-v4*`、`deepseek-flash`               | 低、高、最大                                                 |
| `glm-5.2`                                      | 高、最大                                                     |
| `glm-5.3` 及以后                               | 低、高、最大                                                 |
| `grok-4.5`                                     | 低、中、高                                                   |
| `grok-4.6`、`grok-4.7`                         | 低、中、高、超高                                             |

档位取自各家官方文档（OpenAI 模型页和 reasoning 指南、DeepSeek API 文档、智谱深度思考文档、xAI reasoning 文档）。`gpt-5-pro`（只能用 high）、GPT-5 的 `-chat` 模型、`glm-5` 和 `glm-5.1`（只支持开关思考，不支持 `reasoning_effort`）不显示菜单。在模型编辑页配置了“模型控制”的模型以自己的配置为准，档位不合适时可以在那里改。设 `ENABLE_REASONING_PRESETS=false` 可整体关闭。

### 5.3 改用按 Token 计费

1. 进入 **模型价格**，给每个模型配置价格。左上角 **未定价的模型** 列出还没配的聊天和画图模型，点一个就能填。也可以用 **从上游同步价格**，从 New-API 实例、New-API 官方预设、models.dev 或 OpenRouter 导入价格，勾选后应用。
2. 新建一个计量方式为 **按 Token 金额（美元）** 的套餐，基础额度直接填美元金额（例如 `20` 表示每周期 20 美元），分配给用户。

使用按金额计费的套餐时，每个会被调用的模型都必须有价格，没有价格的模型会拒绝请求。免费模型的价格填 `0`。价格表达式的写法见[套餐与价格](TEAM_WORKSPACES.md#quota-pricing)。

<a id="billing-api"></a>

### 5.4 对接财务系统（按月账单 API）

财务系统、成本分摊脚本可以按自然月拉取每位成员每天的美元花销：`GET /api/v1/team/admin/usage/monthly-billing?month=2026-12`。返回格式与 sub2api 的按月账单接口相同。

给外部系统用时，建议生成一个只能读这个接口的专用密钥，不要把管理员的 API 密钥交出去：

1. 运行 `openssl rand -hex 32`，把输出填进环境文件的 `TEAM_BILLING_API_KEY`。
2. 重启服务：`docker compose --env-file .env.team -f docker-compose.team.yaml up -d open-webui`。
3. 财务系统请求时带上请求头 `x-api-key: <这个值>`。

日期按 `TEAM_BILLING_TIMEZONE`（默认 `Asia/Singapore`）划分。字段、统计口径和错误码见 [按月账单 API 文档](ADMIN_MONTHLY_BILLING_API.md)。

<a id="sso"></a>

## 6. 接入飞书／Lark 企业登录

每个企业对应一个飞书（或 Lark）**企业自建应用**，平台里对应一条“企业连接”。多个企业就重复多次。员工没有企业邮箱也能登录。

整体顺序：先在平台里决定连接 ID → 在飞书开放平台建应用 → 回到平台填写 → 用测试登录拿到 tenant_key → 补上 tenant_key。

### 6.1 先决定连接 ID 和回调地址

连接 ID 由你命名，只能用字母、数字、`_`、`-`，保存后不能修改，例如 `company-cn`。回调地址由它决定：

```
https://<你的域名>/api/v1/enterprise/<连接 ID>/callback
例：https://ai.example.com/api/v1/enterprise/company-cn/callback
```

### 6.2 在飞书开放平台创建应用

以下操作由该企业里**有应用开发权限的成员**完成，发布时需要企业管理员审核。菜单名称以开放平台当前界面为准。

1. **打开开发者后台**：中国飞书访问 `https://open.feishu.cn/app`，国际 Lark 访问 `https://open.larksuite.com/app`，用该企业的账号登录。
2. **创建应用**：点击 **创建企业自建应用**，填写应用名称（如“AI 工作台”）、描述和图标，点击创建。
3. **记下凭证**：进入应用的 **凭证与基础信息** 页，复制 **App ID** 和 **App Secret**。App Secret 等同密码，只发给平台管理员。
4. **添加回调地址**：进入 **安全设置 → 重定向 URL**，点击添加，粘贴 6.1 的回调地址，保存。必须和平台里的完全一致，包括 `https`、域名和连接 ID。
5. **开通权限**：进入 **权限管理**，搜索 `contact:user.base:readonly`（中文名一般为“获取用户基本信息”），点击开通。平台只读取员工的姓名、头像和账号标识，不需要其他权限。
6. **发布应用**：进入 **版本管理与发布 → 创建版本**，填写版本号和更新说明；**可用范围** 选择需要使用平台的员工（全员或指定部门），然后 **申请发布**。
7. **管理员审核**：企业管理员在飞书管理后台的 **工作台 → 应用审核** 中通过。审核通过后应用才能登录；以后修改权限或可用范围，需要重新发布版本。

只有在“可用范围”内的员工才能用这个应用登录。

### 6.3 在平台添加企业连接

进入 **管理员面板 → 团队与额度 → 企业登录 → 添加企业连接**：

| 字段              | 填什么                                                   |
| ----------------- | -------------------------------------------------------- |
| 企业名称          | 管理页里显示的名字，如“示例科技 · 中国”（登录页不显示）  |
| 连接 ID           | 6.1 决定的 ID，如 `company-cn`；填写后回调地址自动生成   |
| 平台              | 中国飞书选 **飞书 / Feishu**，国际版选 **Lark**          |
| App ID / Secret   | 6.2 第 3 步复制的值                                      |
| 允许的 tenant_key | 第一次先随便填一个占位值，如 `pending`，下一步换成真实值 |
| 授权范围          | 保持默认 `contact:user.base:readonly`                    |
| 回调地址          | 自动生成，确认和 6.2 第 4 步填的一致                     |

勾选 **已启用**，点击 **保存企业连接**。

### 6.4 获取 tenant_key 并测试登录

tenant_key 是飞书给每个企业分配的标识，管理后台里不直接显示，用一次测试登录获取最方便：

1. 用浏览器无痕窗口打开这个企业的登录链接 `https://ai.example.com/connect/<连接 ID>`，点击 **使用企业账号登录**，用该企业的账号扫码授权。
2. 因为 tenant_key 还是占位值，登录会被拒绝，提示里会显示 `tenant_key: xxxxxxxx`。
3. 把这个值复制到企业连接的 **允许的 tenant_key** 里（替换 `pending`），保存。
4. 再登录一次，这次应能直接进入平台。

**允许的 tenant_key** 是登录的准入名单：只有名单里的企业的员工能登录。同一个应用如果被其他企业安装，那些企业的员工会被拒绝。

### 6.5 把登录链接发给员工

登录页不会列出有哪些企业，员工需要知道自己的**企业 ID**（就是连接 ID）。最方便的是把登录链接发给他们：

```
https://ai.example.com/connect/company-cn
```

在 **企业登录** 页每个企业下面都有这个链接，点 **复制登录链接** 即可。员工打开后会跳到登录页，企业 ID 已经填好，浏览器也会记住它，以后直接打开 `https://ai.example.com` 也会自动带上。员工也可以在登录页的 **企业 ID** 输入框里手动填写，大小写不敏感。

添加了企业连接之后，登录页默认显示 **企业 SSO 登录**；管理员等本地账号切到 **账号密码登录** 页签登录。还没有企业连接时，登录页只有账号密码表单。

员工第一次登录时，系统自动为他创建账号，角色和套餐使用默认设置，登录后就能直接使用模型。修改或停用连接后，这个企业已登录的用户需要重新登录。

不同企业的员工可以在同一个项目里协作。邮箱相同的两个账号会保持独立；需要把企业登录绑定到已有账号时，见[身份与旧账号绑定](TEAM_WORKSPACES.md#enterprise-sso)。

<a id="trial"></a>

## 7. 用普通成员账号试用

用第 4 步创建的试点账号（或一个企业登录账号）登录，把下面的流程走一遍。

### 7.1 对话和额度

1. 选择一个模型，正常对话。
2. 打开 **我的额度**，能看到套餐、剩余额度和刚才那次请求。
3. 进入 **项目 → 新建项目**，创建“销售数据分析”，在项目上下文里写一段任务背景。之后在项目里点 **新对话**。

### 7.2 让 Agent 生成图表和 Excel

在电脑上新建 `sales.csv`：

```csv
month,revenue
Jan,120
Feb,180
Mar,240
```

1. 在项目里打开 **我的执行工作区 ↗**，连接选择 **我的托管工作区**，点击启动。首次启动需要等待一会儿。
2. 在 **文件** 面板上传 `sales.csv`，它会出现在沙盒的 `/home/user` 目录。
3. 回到项目对话，选择一个支持工具调用的模型（主流模型都支持），终端连接选择 **我的托管工作区**。
4. 发送：

```text
请实际运行 Python，读取 /home/user/sales.csv，计算 revenue 总额。
生成柱状图 /home/user/revenue.png，以及 Excel /home/user/sales-report.xlsx。
完成后告诉我总额和生成的文件名。
```

模型应回答总额 **540**。在工作区文件面板里能预览和下载 `revenue.png`、`sales-report.xlsx`。刷新页面或在同一项目开新对话，文件都还在。

关于工作区：

- 每个人在每个项目里有自己的工作区，文件只有自己能看到。要给项目成员使用，选中文件后点 **发布所选文件到项目**。
- 项目的 **参考文件** 用于资料问答和检索；**工作区文件** 用于代码执行。Python 只能读到工作区里的文件。
- 工作区默认不能上网。需要下载资料时，点击 **启用公网访问**，此后可以访问公网 HTTP(S) 网站。
- 想自己在终端里操作时，点击 **手动接管**；操作完恢复 Agent 队列。

### 7.3 资料问答、搜索和个人工具

- **资料问答**：在项目的 **参考文件** 上传 PDF 或 Word，处理完成后提问。系统用本地 bge-m3 模型把文档转成向量存入数据库，回答时检索相关段落。图片、音视频和压缩包可以作为文件分享，但不会被识别内容。
- **联网搜索**：问一个需要实时信息的问题（比如今天的新闻），模型会自己搜索，回答里附带来源。
- **个人工具**：在 **资源中心** 创建自己的提示词等资源；在 **设置 → 扩展功能** 添加个人 MCP、OpenAPI 工具和终端连接。
- **全员共用的工具**：管理员在 **管理员面板 → 设置 → 扩展功能 → 外部工具服务器** 添加 MCP 服务，并设置访问权限。

最后用第二个成员账号登录，确认看不到第一个人的私有对话和工作区文件，只能看到共享到项目里的内容。全部通过后，就可以开放给更多员工。

<a id="operations"></a>

## 8. 日常维护

```bash
# 查看状态
docker compose --env-file .env.team -f docker-compose.team.yaml ps

# 查看 WebUI 和沙盒控制器日志
docker compose --env-file .env.team -f docker-compose.team.yaml logs --tail=100 open-webui sandbox

# 修改 .env.team 后让配置生效（restart 不会读取新配置，要用 up -d）
docker compose --env-file .env.team -f docker-compose.team.yaml up -d

# 升级：先备份，再拉取新镜像并重建容器，数据会保留
docker compose --env-file .env.team -f docker-compose.team.yaml pull
docker compose --env-file .env.team -f docker-compose.team.yaml up -d
```

### 配置保存在哪里

- `.env.team`：部署相关的配置（密钥、域名、沙盒参数）。
- 数据库：在管理员面板里保存的配置（模型连接、套餐、价格、企业登录）。这些以数据库为准，修改请在管理员面板中进行。

### 数据和备份

所有数据都在 Docker 数据卷里，删除或重建容器不影响数据。需要备份的有：

- 数据库卷
- WebUI 数据卷
- 沙盒控制器状态卷
- 每个用户工作区的 `*-home` 卷
- `.env.team`

备份和恢复的具体步骤见[备份与恢复](TEAM_WORKSPACES.md#backup-restore)。

**注意**：`docker compose down -v` 会删除所有数据卷，排查问题时只用 `down`（不带 `-v`）或 `restart`。

### 沙盒资源

- 每个沙盒默认最多使用 1 CPU（`SANDBOX_CPUS`）、2 GiB 内存（`SANDBOX_MEMORY`）、128 个进程，默认不用 swap。
- 模型单次执行命令最长 30 分钟（`SANDBOX_EXECUTION_SECONDS`，默认 `1800`），超时后终止该命令，文件保留。执行期间不会被空闲停止。
- 沙盒空闲 10 分钟（`SANDBOX_IDLE_SECONDS`）后自动停止，文件保留，下次使用时自动启动。
- 最多同时运行 10 个沙盒（`SANDBOX_MAX_RUNNING`），超出的请求排队等待。模型执行的命令最多排队 60 秒（`SANDBOX_AGENT_WAIT_SECONDS`），等不到名额，或者同一工作区上一条命令还没跑完，就直接返回"沙盒忙"，不会一直卡着。
- 用户打开终端时，模型的命令会暂停，等最后一个终端关闭后自动恢复。在工作环境页点"手动接管"则会一直暂停，直到点"恢复 Agent 队列"或沙盒停止。暂停期间模型的命令会立即返回"已被手动接管"，不会一直卡着。
- WebUI 调用工具最多等 35 分钟（`AIOHTTP_CLIENT_TIMEOUT_TOOL_SERVER`，默认 `2100` 秒），比命令上限多留出排队和启动的时间。不设置时会一直等。改大 `SANDBOX_EXECUTION_SECONDS` 时要同时改大它。
- 存储上限在「管理后台 → 团队与配额 → 套餐」里按套餐设置，留空表示不限，管理员不受限制，只在开启额度控制时生效：
  - **文件存储**：用户上传的文件（聊天附件、知识库、笔记）合计。超过上限的上传会被直接拒绝，删除文件后立即释放。AI 生成的图片和视频计入用量，但不会被拒绝。
  - **沙盒存储**：一个人名下所有工作区（个人加各项目）的家目录合计。Docker 本地卷没有内核级限额，所以这是软限制：控制器每 `SANDBOX_DISK_SCAN_SECONDS` 统计一次，超过上限后模型的命令会暂停并提示用户清理，终端和文件面板仍可使用。两次统计之间可能写超一些。
  - 用户在侧边栏额度卡、「我的额度」页、工作环境页和对话输入框上方都能看到占用和超额提示。
- 「管理后台 → 系统」可以查看 WebUI 服务器和沙盒主机的内存、磁盘，每位成员的存储占用，以及所有沙盒的状态、内存和磁盘；还可以停止、重建或清空任意沙盒（清空需要输入 CLEAR 确认），被操作的成员会收到站内通知。
- 沙盒控制器启动时会在后台预先拉取沙盒镜像，避免镜像更新后的第一次启动临时拉镜像，拖慢所有人。
- 沙盒按需启动。登录、打开对话、选中工作区、普通聊天都不会启动沙盒，也不占名额。模型第一次执行命令、读写文件，或者用户打开终端、浏览工作区文件时才会启动。唯一的例外是镜像更新后的第一次对话：需要启动一次沙盒读取工具列表，之后就不再需要。

#### 给沙盒加 swap

内存不够又想多跑几个沙盒时，可以让沙盒在内存用满后使用 swap。容器本身没有独立的 swap 设备，用的是宿主机的 swap，所以先在宿主机上建 swap 文件，放在哪块盘由 swap 文件的路径决定。下面以挂在 `/data` 的数据盘为例，建一个 32 GB 的 swap：

```bash
sudo fallocate -l 32G /data/swapfile
sudo chmod 600 /data/swapfile
sudo mkswap /data/swapfile
sudo swapon /data/swapfile
echo '/data/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab   # 开机自动启用
swapon --show                                                     # 确认已启用
```

然后在 `.env.team` 里设置每个沙盒能用多少 swap，并重启沙盒控制器：

```bash
SANDBOX_MEMORY=2g
SANDBOX_SWAP=4g          # 每个沙盒最多 2 GiB 内存 + 4 GiB swap
SANDBOX_MAX_RUNNING=16   # 可以按需调大
```

```bash
docker compose --env-file .env.team -f docker-compose.team.yaml up -d sandbox
```

说明：

- 已经停止的沙盒下次启动时会按新设置重建容器，工作区文件保留。正在运行的沙盒要等它空闲停止后才生效。
- 所有沙盒加起来用的 swap 不会超过宿主机 swap 的总大小，宿主机 swap 用完后沙盒还是会因内存不足被终止。宿主机 swap 建议不小于 `SANDBOX_SWAP × SANDBOX_MAX_RUNNING` 的一半。
- swap 在磁盘上，用到 swap 时程序会明显变慢。云盘建议用 ESSD 这类高性能盘。
- 运行 `docker info`，如果输出里有 `WARNING: No swap limit support`，说明内核没开 swap 限制，`SANDBOX_SWAP` 不会生效。Alibaba Cloud Linux 3、Ubuntu 22.04 及以上默认都支持。

### 升级建议

- 正式环境把 `TEAM_IMAGE_TAG` 固定到一个具体版本，升级时改成新版本号。
- 把 `.env.team` 里的 `SEARXNG_IMAGE` 固定为验证过的版本（不设置时使用 `latest`）。
- 升级前先备份。涉及知识库向量模型变更的升级，按[升级流程](TEAM_WORKSPACES.md#upgrade)操作。

<a id="troubleshooting"></a>

## 9. 常见问题

| 现象                           | 处理方法                                                                                                                 |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| Compose 提示某个变量为空       | 检查 `.env.team` 里的 4 个随机值、`WEBUI_URL` 和 `SANDBOX_EGRESS_DENY_HOSTS` 是否已填；命令里要带 `--env-file .env.team` |
| 浏览器打不开页面               | 先在服务器上运行 `ps` 和 `curl /ready` 确认服务正常，再检查域名解析、证书和反向代理端口                                  |
| 登录后又跳回登录页             | 用 `WEBUI_URL` 里的 HTTPS 地址访问；检查反向代理是否设置了 `X-Forwarded-Proto`                                           |
| 回复不是逐字输出，或终端连不上 | 检查反向代理的 WebSocket 转发（`Upgrade`、`Connection`）、`proxy_buffering off` 和超时设置                               |
| 成员看不到某个模型             | 该模型的 **访问** 设置被改成了指定用户或组，在 **资源中心 → 模型 → 访问** 里调整                                         |
| 模型返回 401 或 404            | 核对 API Key、API 地址（以 `/v1` 结尾）和模型 ID                                                                         |
| 提示额度不足                   | 在 **我的额度** 查看剩余和重置时间；管理员可在 **成员额度** 追加临时额度                                                 |
| 提示缺少模型价格               | 在 **模型价格** 里给该模型配置价格，免费模型填 `0`                                                                       |
| 飞书／Lark 登录失败            | 核对平台类型、App ID／Secret、tenant_key，确认两边的回调地址完全一致、应用已发布并开通权限                               |
| 工作区一直排队                 | 同时运行的沙盒已达上限。等待其他沙盒空闲停止，或在内存允许时调大 `SANDBOX_MAX_RUNNING`                                   |
| 工作区启动失败                 | 查看 `sandbox` 服务日志，确认沙盒运行镜像已拉取、Docker 正常                                                             |
| Agent 只输出代码，没有生成文件 | 确认模型支持工具调用、对话中选择了 **我的托管工作区**、文件已上传到工作区                                                |
| Python 无法联网                | 工作区默认离线，在工作区点击 **启用公网访问**                                                                            |
| 上传的文档处理失败             | 查看 `open-webui` 日志，确认 Embedding 模型已加载、内存充足                                                              |
