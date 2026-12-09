# 简历原件上云（对象存储：阿里云 OSS / Cloudflare R2 / S3）

一句话：**PDF 原件不再躺在本地 sqlite 的 BLOB 里，而是进对象存储；数据库只留 object_key，浏览器拿 302 直接去云端取。**

默认零配置可用：`S3_*` 没配齐就自动退回原来的本地 BLOB 行为，接口、前端、测试都不受影响。

## 1. 数据流

```
上传
  POST /resumes/ingest (multipart PDF)
        │
        ├─ 先算 sha256 → object_key = resumes/YYYY/MM/DD/<sha12>-<安全文件名>
        ├─ StorageClient.upload_file()  ──成功──► resume_files: storage_backend='s3', object_key=..., public_url=...
        │                              └─失败──► 打印 warning，落本地 BLOB（storage_backend='local'）
        └─ 解析 → Qdrant 入库（这一步完全没变）

查看原件
  GET /talent/{cid}/resume
        ├─ 有 object_key + 有 public_url  → 302 → https://<S3_PUBLIC_DOMAIN>/<object_key>
        ├─ 有 object_key + 无公开域      → 302 → 现签 15 分钟 presigned URL
        ├─ 无 object_key（老数据/降级）   → 200 后端 inline 流（与改造前一致）
        └─ 有 key 但签不出地址           → 503 STORAGE_UNAVAILABLE
```

为什么 `public_url` 和签名 URL 分开记：签名会过期，写进库里就是定时炸弹；只有配了 `S3_PUBLIC_DOMAIN`（永久可读）才写库，否则每次请求现签。

## 2. 配置

`.env`（或部署平台的 secrets）里加五项，缺任意一项即视为未配置：

```dotenv
# 二选一，下面两段任选其一整段替换
# 阿里云 OSS
S3_ENDPOINT_URL=https://oss-cn-hangzhou.aliyuncs.com
S3_ACCESS_KEY=...
S3_SECRET_KEY=...
S3_BUCKET_NAME=talent-match-resumes
S3_PUBLIC_DOMAIN=

# Cloudflare R2（示范公开域）
# S3_ENDPOINT_URL=https://<accountid>.r2.cloudflarestorage.com
# S3_PUBLIC_DOMAIN=https://files.example.com
```

可选（有默认值，一般不用动）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `STORAGE_BACKEND` | `auto` | `auto` 按 endpoint 判断（含 `aliyuncs.com` → OSS 原生签名，其余走 boto3）；也可写死 `s3` / `oss` |
| `S3_REGION` | `auto` | R2 固定 `auto`；AWS 填真实 region；MinIO 填 `us-east-1`；OSS 忽略 |
| `S3_KEY_PREFIX` | `resumes` | 对象键前缀，同一桶里还能放别的业务 |
| `S3_PRESIGN_EXPIRES` | `900` | 签名有效期（秒），默认 15 分钟 |
| `S3_TIMEOUT_SECONDS` | `10` | 上传/签名超时；超时 = 上传失败 = 降级落本地 |

改了 `.env` 要重启后端（`get_storage()` 是进程内单例）。

## 3. 云厂商配置

### 3.1 Cloudflare R2

1. R2 控制台 → **Create bucket**，名字填 `atm-resumes`，location 选 Automatic。
2. 桶 **Settings → Public access**：
   - 想省事：开 `r2.dev` 子域，把给出的 `https://pub-xxxx.r2.dev` 填进 `S3_PUBLIC_DOMAIN`（仅测试用，官方不建议生产）。
   - 想生产：绑自定义域（如 `files.example.com`），填这个域名。**两种都要求桶本身可公开读**。
3. **Manage R2 API Tokens → Create API token**，权限选 *Object Read & Write*，限定到 `atm-resumes`。拿到 Access Key ID / Secret Access Key（secret 只显示一次）。
4. `S3_ENDPOINT_URL` 用桶页面右上角的 S3 API 地址：`https://<accountid>.r2.cloudflarestorage.com`。
5. 配 CORS（关键，否则 iframe 里加载不出 PDF）。桶 **Settings → CORS Policy** 粘贴：

```json
[
  {
    "AllowedOrigins": [
      "http://localhost:8502",
      "http://127.0.0.1:8502",
      "https://<你的前端域名>"
    ],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["Content-Length", "Content-Range", "ETag", "Accept-Ranges"],
    "MaxAgeSeconds": 3600
  }
]
```

`samples/` 里的对象只读，不需要 `PUT/POST`；前端只发 `GET`，所以方法给 `GET, HEAD` 就够（给宽了也没用，反而扩大面）。

也可以让脚本下发（同样的规则）：

```powershell
.\.venv\Scripts\python.exe scripts\check_s3.py --set-cors --origin http://localhost:8502 --origin https://你的前端域名
```

### 3.2 阿里云 OSS

**先说坑**：OSS 支持 S3 风格的部分接口，但**预签名不认 `X-Amz-Signature`**。boto3 签出来的下载地址在 OSS 上会 403 `SignatureDoesNotMatch`，签名 URL 也就无从谈起。所以本项目对 `*.aliyuncs.com` 的 endpoint 自动切到 OSS 原生 V1 签名（`?OSSAccessKeyId=&Expires=&Signature=`），由 `app/storage/oss.py` 实现，只用标准库 + `requests`，不需要装 `oss2`。

1. OSS 控制台 → **Bucket 列表 → 创建 Bucket**：
   - 名称 `talent-match-resumes`（全局唯一，被占用就加后缀，同步改 `.env`）
   - 地域选离你近的（如华东1 杭州），**记下地域**，endpoint 形如 `oss-cn-hangzhou.aliyuncs.com`
   - 读写权限：**私有**（推荐，走签名 URL）；如果想长期直链就选公共读
2. 右上角头像 → **AccessKey 管理** → 建议**创建 RAM 用户**的 AccessKey，只授 `AliyunOSSFullAccess` 或自定义只读写这一个桶的策略；拿到 AccessKey ID / Secret。
3. `.env` 填：

```dotenv
S3_ENDPOINT_URL=https://oss-cn-hangzhou.aliyuncs.com   # 只到地域域名，不带桶名、不带协议路径
S3_ACCESS_KEY=<AccessKey ID>
S3_SECRET_KEY=<AccessKey Secret>
S3_BUCKET_NAME=talent-match-resumes
S3_PUBLIC_DOMAIN=
STORAGE_BACKEND=auto        # 含 aliyuncs.com 会自动识别为 oss；也可写死 oss
```

4. 配 CORS（私有桶也必须有，否则 iframe 里加载被拦）。OSS 控制台 → 桶 → **数据安全 → 跨域设置**：
   - 来源：`http://localhost:8502`、`http://127.0.0.1:8502`、你的前端域名（一行一个，**不要**带路径）
   - 允许 Methods：`GET`、`HEAD`
   - 允许 Headers：`*`
   - 暴露 Headers：`ETag`、`Content-Length`、`Content-Range`
   - 缓存时间：`3600`

   或者让脚本下发（XML 规则，和上面等价）：

```powershell
.\.venv\Scripts\python.exe scripts\check_s3.py --set-cors --origin http://localhost:8502
```

5. 成本心里有数：标准存储约 0.12 元/GB/月，公网下行约 0.5 元/GB。3 份简历共 150 KB，下载 1000 次也就 150 MB，几分钱；新用户一般还有 40GB / 3 个月的免费额度。

OSS 侧注意两件事：**endpoint 别带桶名**（走 virtual-hosted，`<bucket>.<region>.aliyuncs.com`）；**私有桶必须配 CORS + 签名**，公开域留空是正常配置，不是漏填。

### 3.3 该配哪个

| 场景 | 推荐 | 理由 |
| --- | --- | --- |
| 已有阿里云账号、不想绑外卡 | **OSS 私有桶 + 签名 URL** | 支付宝/微信就能开通，RAM AK 权限可限到单桶 |
| 海外访问多、要 0 出口流量费 | R2 + 自定义域 | R2 不收下行流量费，但开卡要外卡 |
| 自己电脑/内网 | MinIO | `STORAGE_BACKEND=s3`，endpoint 指向 MinIO |


## 4. 体检

```powershell
# 只读：能不能连上、桶在不在、里面有啥
.\.venv\Scripts\python.exe scripts\check_s3.py

# 建桶（桶不存在时）
.\.venv\Scripts\python.exe scripts\check_s3.py --create-bucket

# 真写一个对象，看公开地址对不对
.\.venv\Scripts\python.exe scripts\check_s3.py --put samples\live\resume-cn-strong.pdf
```

`list_buckets` 在 R2 上会报 `AccessDenied`，这是 R2 不支持 ListBuckets，属正常，脚本会跳过继续查目标桶。没配置时脚本 `exit 2` 并直接告诉你缺哪几项。

## 5. 存量迁移

`data/app.sqlite` 里已有 3 条真实 PDF BLOB，用迁移脚本一次性搬上去：

```powershell
# 1) 先看清单，不上传不改库
.\.venv\Scripts\python.exe scripts\migrate_files_to_r2.py --dry-run

# 2) 先试 1 条，确认云端真的有东西
.\.venv\Scripts\python.exe scripts\migrate_files_to_r2.py --limit 1
.\.venv\Scripts\python.exe scripts\check_s3.py

# 3) 全量
.\.venv\Scripts\python.exe scripts\migrate_files_to_r2.py
```

行为说明：

- **幂等**：object_key 已经存在的行直接跳过，重复跑不会重复上传；
- **单条失败不中断**：失败行的 BLOB 原样保留，最后按失败数返回非 0；
- **成功后清空 BLOB 并 VACUUM**：`resume_files.content` 置成 0 字节并回收磁盘（实测 237,568 B → 77,824 B）；
- `--keep-local` 保留本地副本（云端 + 本地双写，适合过渡期）；
- 没配 `S3_*` 直接 `exit 2`，不会静默跳过。

## 6. 验收自测（本地）

```powershell
# 上传一份
curl.exe -X POST http://127.0.0.1:8080/resumes/ingest -F "file=@samples/live/resume-cn-strong.pdf;type=application/pdf"

# 看跳转（应是 302 + location 指向云端）
curl.exe -s -o NUL -D - http://127.0.0.1:8080/talent/cand-5cfeab0456/resume

# 跟到底（应是 200 + 字节数 = 原文件）
curl.exe -s -L -o from-cloud.pdf -w "%{http_code} %{size_download}`n" http://127.0.0.1:8080/talent/cand-5cfeab0456/resume
```

没真实 R2 凭据时，用 moto 的 S3 服务器顶替同一套协议：

```powershell
.\.venv\Scripts\python.exe -m moto.server -p 5000
# 另开一个窗口，S3_ENDPOINT_URL=http://127.0.0.1:5000，密钥随便填，桶名 atm-resumes
# 然后用 check_s3.py --create-bucket --set-cors 建桶配 CORS
```

## 7. 排错

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `GET /talent/{id}/resume` 返回 503 `STORAGE_UNAVAILABLE` | 记录里有 object_key，但进程内没有可用存储（未配 `S3_*` 或签名异常） | 补齐 `S3_*` 后重启；日志里有 `简历原件签名失败` |
| 302 跟过去 403 `SignatureDoesNotMatch` | 系统时钟偏差 / 密钥填错 / endpoint 里多带了桶名 | 校准时间；`S3_ENDPOINT_URL` 只写到域名，不带 `/桶名` |
| 浏览器 iframe 空白，Network 里请求 `blocked by CORS` | 桶没配 CORS，或 `AllowedOrigins` 没含前端地址 | 按 §3 第 5 步补 CORS，注意 `http` 与 `https`、端口都要精确 |
| 302 后 404 | `S3_PUBLIC_DOMAIN` 配了但桶没开公开访问 | 开 Public access，或干脆不填 `S3_PUBLIC_DOMAIN` 走签名 URL |
| 日志 `上传对象失败 ...` 但接口 200 | 预期降级：上云失败落本地 BLOB | 查网络/密钥；这条简历的 `storage_backend` 是 `local`，重跑迁移脚本即可补上 |
| 控制台看不到对象 | 上传其实走了降级（`storage_backend='local'`） | `check_s3.py` 先验通道，再看后端日志里的 warning |
| OSS：`SignatureDoesNotMatch` | 时钟偏差超 15 分钟 / Secret 错 / endpoint 带桶名 / 用 boto3 直连 OSS 预签名 | 校准系统时间；`S3_ENDPOINT_URL` 只到 `oss-cn-*.aliyuncs.com`；确认 `STORAGE_BACKEND=auto` 且被识别成 `oss` |
| OSS：`AccessDenied` 但 AK 看着没错 | RAM 用户没有该桶权限，或桶名写错地域 | 给 RAM 用户 `AliyunOSSFullAccess` 或按桶授权的自定义策略；桶名与 endpoint 的地域必须一致 |
| OSS：图片/PDF 在 iframe 里空白 | 私有桶没配 CORS，或 CORS 来源少了端口 | OSS 控制台 → 数据安全 → 跨域设置，来源精确到 `http://localhost:8502`（含协议与端口） |

## 8. 与改造前的行为差异

| 项 | 改造前 | 改造后（配了 S3） |
| --- | --- | --- |
| PDF 存放 | `resume_files.content` BLOB | 云端对象；本地 `content` 为 0 字节 |
| DB 体积 | 每份简历 +50–60 KB | 与份数无关 |
| 查看原件 | 后端 `Response(content=...)` 流 | 302 到云端（公开址或 15 分钟签名） |
| 多端/多机 | 只有本机库有原件 | 任何能连云的实例都能看 |
| `talent_profile.source_file` | 原始文件名 | **仍是原始文件名**（UI 当"来源文件"展示用），权威落点是 `resume_files.object_key` |

## 9. 代码位置

- `app/storage/base.py`：`StorageClient` 抽象、`StorageError`、`StoredObject`、`build_object_key`、`safe_filename`
- `app/storage/s3.py`：`S3StorageClient`（boto3，R2 / AWS / MinIO）
- `app/storage/oss.py`：`OssStorageClient`（阿里云 OSS 原生 V1 签名，含建桶/CORS/列表）
- `app/storage/factory.py`：`build_storage`（四项缺一返回 `None`）、`resolve_provider`（auto/s3/oss）、`get_storage` 单例
- `app/config.py`：`s3_*` 配置、`storage_backend` 与 `s3_enabled`
- `app/talent/store.py`：`_MIGRATIONS` 四列、`save_resume_ref` / `get_resume` / `local_resume_rows` / `update_resume_storage`
- `app/api/routes.py`：`_persist_resume`（云端优先 → 失败降级）、`GET /talent/{cid}/resume` 的 302 分支
- `tests/test_storage.py`：moto 离线单测（S3 路径，18 条）
- `tests/test_storage_oss.py`：OSS 签名与请求装配单测（17 条，不打网络）
