# 简历原件上云（对象存储 / S3 兼容）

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
S3_ENDPOINT_URL=https://<accountid>.r2.cloudflarestorage.com
S3_ACCESS_KEY=...
S3_SECRET_KEY=...
S3_BUCKET_NAME=atm-resumes
S3_PUBLIC_DOMAIN=https://files.example.com
```

可选（有默认值，一般不用动）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `S3_REGION` | `auto` | R2 固定 `auto`；AWS 填真实 region；MinIO 填 `us-east-1` |
| `S3_KEY_PREFIX` | `resumes` | 对象键前缀，同一桶里还能放别的业务 |
| `S3_PRESIGN_EXPIRES` | `900` | 签名有效期（秒），默认 15 分钟 |
| `S3_TIMEOUT_SECONDS` | `10` | 上传/签名超时；超时 = 上传失败 = 降级落本地 |

改了 `.env` 要重启后端（`get_storage()` 是进程内单例）。

## 3. Cloudflare R2 一步一步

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
| R2 控制台看不到对象 | 上传其实走了降级（`storage_backend='local'`） | `check_s3.py` 先验通道，再看后端日志里的 warning |

## 8. 与改造前的行为差异

| 项 | 改造前 | 改造后（配了 S3） |
| --- | --- | --- |
| PDF 存放 | `resume_files.content` BLOB | 云端对象；本地 `content` 为 0 字节 |
| DB 体积 | 每份简历 +50–60 KB | 与份数无关 |
| 查看原件 | 后端 `Response(content=...)` 流 | 302 到云端（公开址或 15 分钟签名） |
| 多端/多机 | 只有本机库有原件 | 任何能连云的实例都能看 |
| `talent_profile.source_file` | 原始文件名 | **仍是原始文件名**（UI 当"来源文件"展示用），权威落点是 `resume_files.object_key` |

## 9. 代码位置

- `app/storage/base.py`：`StorageClient` 抽象、`StorageError`、`StoredObject`、`build_object_key`
- `app/storage/s3.py`：`S3StorageClient`、`build_storage`（四项缺一返回 `None`）、`get_storage`（单例）
- `app/config.py`：`s3_*` 配置与 `s3_enabled`
- `app/talent/store.py`：`_MIGRATIONS` 四列、`save_resume_ref` / `get_resume` / `local_resume_rows` / `update_resume_storage`
- `app/api/routes.py`：`_persist_resume`（云端优先 → 失败降级）、`GET /talent/{cid}/resume` 的 302 分支
- `tests/test_storage.py`：moto 离线单测（18 条，不连真实云端）
