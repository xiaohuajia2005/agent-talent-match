# 访问与部署：本机 · 局域网 · 公网隧道 · 云端 Demo

> 目标：`agent-talent-match` 不再只能在本机 `127.0.0.1:8502` 打开。四种访问方式按「临时性 → 永久性」排列，面试/评审按需选。

## 1. 地址从哪来（先看这张表）

前端代码里**没有任何写死的回环地址**，所有地址都从下面这几个变量读，优先级：进程环境变量 > Streamlit secrets > 本机兜底值。

| 变量 | 谁用 | 本机 | 局域网 | 隧道 / 云端 |
| --- | --- | --- | --- | --- |
| `ATM_API_BASE_URL` | Streamlit **进程**调 FastAPI | `http://localhost:8080` | `http://192.168.x.x:8080` | `https://api-xxx.trycloudflare.com` |
| `ATM_PUBLIC_API_BASE_URL` | **访客浏览器**调 FastAPI（简历 PDF 的 iframe） | 同上（可留空） | 同上 | 后端隧道地址 |
| `ATM_QDRANT_URL` / `ATM_OLLAMA_URL` | 仅「评测与设置」链路卡片展示 | `localhost:6333` / `11434` | 同左 | 云端地址或留空 |
| `ATM_API_HOST` / `ATM_API_PORT` | 上面两条的拼装兜底 | `127.0.0.1` / `8080` | 同左 | 不需要 |

为什么分两条：Streamlit 是服务端进程，它连 `localhost:8080` 没问题；但简历 PDF 预览是**访客浏览器**去请求 `iframe` 的 `src`，访客机器上的 `localhost` 是他自己。所以隧道/云端场景必须把浏览器侧地址单独指到公网后端。

前端监听：`.streamlit/config.toml` 里固定 `[server] address = "0.0.0.0"`、`port = 8502`、`headless = true`，`run_web.ps1` 也显式传 `--server.address 0.0.0.0`。云端平台会覆盖端口，不冲突。

## 2. 本机

```powershell
.\run_web.ps1
```

输出会直接打印【访问地址】三段（本机 / 局域网 / 公网命令），不必自己拼。

## 3. 局域网（同一 Wi-Fi 的手机 / 平板 / 另一台电脑）

1. 后端也要对局域网开放，否则岗位、人才库、匹配全是空的：
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8080
   ```
2. 前端照旧 `.\run_web.ps1`（监听 0.0.0.0，脚本会把 `ATM_PUBLIC_API_BASE_URL` 自动设成 `http://<局域网IP>:8080`）。
3. Windows 防火墙首次会弹「是否允许访问」，选**专用网络**放行；没弹就手动加：
   ```powershell
   New-NetFirewallRule -DisplayName "ATM 8502" -Direction Inbound -Protocol TCP -LocalPort 8502 -Action Allow -Profile Private
   New-NetFirewallRule -DisplayName "ATM 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private
   ```
4. 手机打开 `http://<本机局域网IP>:8502`。

查自己的局域网 IP：`ipconfig` 里「无线局域网适配器 WLAN」的 IPv4 地址；`run_web.ps1` 也会打印。

> 安全提醒：`--host 0.0.0.0` 等于把 FastAPI 暴露给同网段所有人，演示完改回 `127.0.0.1`（或直接关窗口）。

## 4. 公网临时链接（Cloudflare Quick Tunnel，免注册）

适用：发给面试官、远程演示、手机上给同学看。特点是**链接随机、关掉就失效**，不需要账号、不需要域名。

### 4.1 安装 cloudflared

```powershell
winget install --id Cloudflare.cloudflared      # 推荐
# 或 scoop install cloudflared
# 或下载 cloudflared-windows-amd64.exe → 改名 cloudflared.exe 放进 PATH
```

macOS / Linux：`brew install cloudflared`，或 Debian 系
`curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cf.deb && sudo dpkg -i cf.deb`。

### 4.2 一键起隧道

先按平常方式把后端跑起来（`uvicorn ... --port 8080`），然后：

```powershell
.\scripts\share_public.ps1
```

脚本做四件事：

1. 为 `http://localhost:8080` 起一条隧道 → 得到 `https://api-xxx.trycloudflare.com`；
2. 把它写进 `ATM_API_BASE_URL` 和 `ATM_PUBLIC_API_BASE_URL`；
3. 8502 还没起前端就带着这两个变量把 Streamlit 拉起来（已在跑会提示「旧地址，PDF 预览可能失效」）；
4. 再为 `http://localhost:8502` 起第二条隧道 → 打印 `https://xxx.trycloudflare.com`，写进 `.share-urls.txt`。

```powershell
.\scripts\share_public.ps1 -Stop        # 收工：结束上次起的隧道与前端
.\scripts\share_public.ps1 -LocalOnly   # 后端已有公网地址，只暴露前端
.\scripts\share_public.ps1 -Protocol quic   # 默认 http2；UDP 没被封时可换回 quic
```

macOS / Linux / WSL 用同构脚本：`./scripts/share_public.sh`（`--stop` / `--local-only` / `--protocol` 同名参数）。

### 4.3 只用一条命令的时候

只要前端、不介意简历 PDF 预览可能打不开，最省事的还是原始命令：

```powershell
cloudflared tunnel --url http://localhost:8502 --protocol http2
```

终端里会出现 `https://xxx.trycloudflare.com`，直接复制给面试官即可。加 `--protocol http2` 是因为国内不少网络封 UDP 7844，默认 QUIC 会一直卡在「Requesting new quick Tunnel」，走 TCP 反而秒出。

### 4.4 关于 429（实测踩过）

免注册 quick tunnel 按**出口 IP** 限流：短时间内反复起隧道（调试时很容易），会直接返回
`quick tunnel provisioning failed with status 429`，然后进程退出、日志里连域名都没有。两条脚本都做了退避（30s / 60s / 90s 重试三次）。仍然失败就只有两条路：等 10 分钟再试，或者用有账号的命名隧道（`cloudflared tunnel login` + `cloudflared tunnel create`）。

### 4.5 这套方案的边界（提前知道，别现场翻车）

- **链接是临时的**：进程结束、电脑休眠、断网就 404，重新跑会换一个新域名。
- **电脑必须开着**：Quick Tunnel 只做转发，不托管服务；合上盖子（睡眠）就等于下线。
- **带宽与并发**：免费隧道够 1–3 人看演示，不适合多人同时压测。
- **别放真实简历**：演示数据用 `samples/` 里的脱敏样例；公网链接等于任何人拿到就能看。
- **`XSRF` 已关**：`config.toml` 里 `enableCors` / `enableXsrfProtection` 关掉是为了隧道域名不同源时不被拦，这只在演示场景可接受。

## 5. 永久在线（Streamlit Community Cloud 免费层）

Cloud 只跑 Streamlit 前端，**不跑 uvicorn**。所以「永久链接」有两种落地方式，按目的选：

### A. 简历里挂一条永久界面链接（推荐先做这个）

1. 代码推到 GitHub（已有 `master`）。
2. 打开 [share.streamlit.io](https://share.streamlit.io) → **New app** → 选仓库 `xiaohuajia2005/agent-talent-match`、分支 `master`。
3. **Main file path** 填 `app/web/app.py`（不是仓库根，也不是 `app.py`）。
4. **Advanced settings** → Python 选 **3.11**（与 CI 一致，别选 3.12+）；**Secrets** 贴 `.streamlit/secrets.toml.example` 的内容并把 `ATM_API_BASE_URL` 改成一个公网后端地址（见 B，或临时用本机隧道地址）。
5. Deploy，等 2–5 分钟构建完成，得到 `https://<app-name>.streamlit.app`。

行为预期：后端不可达时界面照常渲染，侧栏显示「后端离线」，岗位 / 人才库为空并给错误提示——链接可以长期挂，但**只有后端在线时才是完整 Demo**。这属于降级而不是假数据，页面上不会编造岗位。

依赖不用另建文件：根目录 `requirements.txt` 已是运行期全集（`streamlit[pdf]`、`requests`、`pypinyin` 都在），Cloud 直接装。首次构建慢是因为多装了 fastapi / langgraph / qdrant-client，这些在 Cloud 上不跑，但不影响前端。

### B. 后端也上公网（前端才有数据）

任选一个免费层把 `uvicorn app.main:app --host 0.0.0.0 --port $PORT` 跑起来（Render Web Service、Fly.io、Railway 均可），再把它的地址填到 Cloud 的 `ATM_API_BASE_URL` / `ATM_PUBLIC_API_BASE_URL`。免费层的限制要认：

- Render 免费实例 15 分钟无流量会休眠，首次打开要等 30–60s 冷启动（面试前先自己点一下唤醒）。
- 容器磁盘是临时的，`data/app.sqlite`（报告库、人才档案、简历 BLOB）重启即丢——演示前用 `samples/` 重新灌一遍，或接受「每次重启是干净环境」。
- 内存 512MB：真实 LLM 精判 + CPU embedding 容易 OOM，云端建议走 B 方案下面的 Qdrant Cloud + API embedding。

## 6. 从本地 Qdrant 切到 Qdrant Cloud

本地 `qdrant.exe` 只在你自己电脑上；云端/隧道后端要连托管库时，只改两行环境变量，集合名与 1024 维不用动：

```dotenv
QDRANT_URL=https://<cluster-id>.<region>.aws.cloud.qdrant.io:6333
QDRANT_API_KEY=<在 Qdrant Cloud 控制台生成的 API Key>
```

切换后要做一次建库 + 灌数据（集合维度写死 1024，方向不能变）：

```powershell
.\.venv\Scripts\python.exe scripts\init_qdrant.py          # 建 candidates_v1 / jobs_v1 / chunks_v1
.\.venv\Scripts\python.exe scripts\live_ingest.py           # 或逐份调 /resumes/ingest、/jobs/ingest
```

**Embedding 也要跟着走公网**：云端没有你的 Ollama。把 bge-m3 换成 OpenAI 兼容的 1024 维 embedding 服务，例如：

```dotenv
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_API_KEY=<key>
EMBEDDING_MODEL=text-embedding-v3
EMBEDDING_DIM=1024
MOCK_EMBEDDING=false
```

维度必须仍是 1024，否则写入会报 `EMBEDDING_DIM_MISMATCH`（那时只能重建集合）。本地演示想零成本就保持 `MOCK_EMBEDDING=true` + `MOCK_LLM=true`：链路通、界面全，指标不参与真实评测。

## 7. 排错速查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 手机打开一片白 / 一直转圈 | 防火墙拦了 8502，或仍监听 127.0.0.1 | 加防火墙规则；确认启动日志里是 `0.0.0.0:8502` |
| 页面能开但岗位、人才库报错 | 前端连不到后端（`ATM_API_BASE_URL` 写错 / 后端没起） | 浏览器开 `<API 地址>/healthz` 应回 200；本地先 `uvicorn --host 0.0.0.0` |
| 隧道链接 502 | 隧道起了但 8502 没起，或前端刚启动 | 等 3–5 秒刷新；看 `%TEMP%\atm-tunnel\tunnel-web.log` |
| 隧道日志只剩「Requesting new quick Tunnel」就退出 | 出口 IP 被 quick tunnel 限流（429），或 UDP 被墙 | 脚本默认 `--protocol http2` 且自动退避重试；仍不行等 10 分钟，或改用命名隧道 |
| `cloudflared.exe` 报「不是有效的应用程序」 | 下载被截断（正常 55MB 左右，截断的只有几百 KB） | 重新下载 `cloudflared-windows-amd64.exe` 覆盖同名文件，`cloudflared --version` 能出版本号才算装好 |
| 简历 PDF 区域空白 | iframe 用的是服务端地址（访客打不开） | 设 `ATM_PUBLIC_API_BASE_URL` 为公网后端地址后重启前端 |
| 点侧栏跳不动 / 开新标签 | 老版本 `st.markdown` 链接被强制 `target=_blank` | 本仓库已改 `st.button` 导航，确认拉的是最新代码 |
| Cloud 上一直 Building | 依赖安装超时 | 重试一次；仍失败就在 Advanced settings 固定 Python 3.11 |

## 8. 演示汇报格式（固定）

每次前端或接口改动交付时，末尾单独给一段，三段地址一次说清：

```
【访问地址】
本机    http://localhost:8502
局域网  http://<本机局域网IP>:8502
公网    cloudflared tunnel --url http://localhost:8502   （或 .\scripts\share_public.ps1）
```
