# 鉴权与账号（P7 后端 / P8 前端 / P10 生命周期）

一套「小团队能用」的账号体系：JWT + bcrypt + 一次性邀请码。没有引入 OAuth、没有第三方登录，
也不依赖外部数据库——账号就存在报告库同目录的 sqlite 里（`users` + `invitation_codes` 两张表）。
P10 补上了改密、管理员重置、改显示名，以及「改密即作废旧 token」。

## 1. 数据模型

```sql
users(id, username UNIQUE, password_hash, role IN ('admin','user'), is_active,
      display_name, token_version, created_at)
invitation_codes(id, code UNIQUE, is_used, expires_at, created_by, created_at, used_by, used_at)
```

- 口令只存 bcrypt hash（`$2b$12$...`），任何接口都不会返回 `password_hash`；
- `role` 只有两级：`admin` 能发邀请码、看用户、停用账号、重置他人密码；`user` 只能用业务接口；
- `display_name` 是界面称呼（默认等于用户名），`username` 是登录凭据、不可改；
- `token_version` 是凭据版本：改密/被重置时 +1，JWT 里的 `tv` 与之不符即 401（见第 6 节）；
- 邀请码**一次性**：注册成功即 `is_used=1`，同一码第二次用返回 `INVITE_USED`；
- 建表用 `CREATE TABLE IF NOT EXISTS`；`display_name` / `token_version` 由 `_migrate_locked()`
  在老库上 `ALTER TABLE ADD COLUMN` 补齐，不需要单独迁移脚本。

默认管理员账号 `admin` 在**应用启动时**兜底创建（`app/main.py` 的 lifespan），口令**只**取环境变量 `AUTH_ADMIN_PASSWORD`：
已存在同名用户则只补齐 `role=admin`，绝不覆盖已经改过的密码。

P10.1 起 `app/config.py` 里没有任何默认口令——`auth_admin_password` 默认为空串，`Settings` 的
`_require_admin_password` 校验器在为空时直接抛 `ValidationError`，进程起不来（uvicorn 实测 exit 1）。
命中内置弱口令名单（含文档占位符 `change-me-before-deploy`）时放行但每次启动打 WARNING。
单测侧由 `tests/conftest.py` 用 `os.environ.setdefault("AUTH_ADMIN_PASSWORD", ...)` 注入，
用例一律读 `ADMIN_PASSWORD` 常量，不写字面量。

## 2. 接口

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/auth/login` | 公开 | `{username,password}` → `{access_token, token_type, expires_in, user}` |
| POST | `/auth/register` | 公开 + 邀请码 | `{username,password,invite_code}` → 201；码作废 |
| GET | `/auth/me` | 登录 | 前端拿它验证 token 是否还有效 |
| PATCH | `/auth/password` | 登录 | `{old_password,new_password}`；旧口令错 → 400 `PASSWORD_MISMATCH`；成功后旧 token 全废 |
| PATCH | `/users/{id}/profile` | 登录（本人或 admin） | `{display_name}` 1–32 字；改不了 `username` |
| PATCH | `/users/{id}/reset_password` | admin | `{new_password?}`；不传就生成 8 位临时口令，明文只在响应里返回 |
| POST | `/invitations` | admin | `{expires_in_days?, count?}` → 明文 code |
| GET | `/invitations` | admin | 列出邀请码（排查「码给谁了」） |
| GET | `/users` | admin | 用户列表（不含 hash） |
| PATCH | `/users/{id}/status` | admin | `{is_active: bool}`；不能停用自己 |


业务端点（`/resumes/*`、`/jobs*`、`/talent*`、`/match/*`、`/evidence/verify`）统一挂在
`app/api/routes.py` 的 `protected` 路由组上，组级依赖就是 `get_current_user`；
`/healthz` 保持公开，方便探活与前端侧栏显示版本。

`GET /talent/{id}/resume` 是唯一例外：它挂在 `browser` 组上，因为 iframe / 下载按钮
由浏览器直接发起 GET，带不了自定义请求头，所以额外接受 `?token=<JWT>`。

```bash
# 登录拿 token
curl -s -X POST http://127.0.0.1:8080/auth/login \
  -H "Content-Type: application/json" \
  -d "{\"username\":\"admin\",\"password\":\"$ADMIN_PASSWORD\"}"

# 无 token → 401
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/talent

# 带 token → 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/talent \
  -H "Authorization: Bearer $TOKEN"

# 管理员发码 → 用码注册
curl -s -X POST http://127.0.0.1:8080/invitations -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"expires_in_days":7}'
curl -s -X POST http://127.0.0.1:8080/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"alice","password":"alice123","invite_code":"<上一步的 code>"}'
```

## 3. 错误码

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHORIZED` | 没带 token / token 签名不对 / 过期 / 用户已不存在 |
| 401 | `INVALID_CREDENTIALS` | 登录时用户名或密码错（两种情况同一个码，不泄露用户名是否存在） |
| 403 | `FORBIDDEN` | 已登录但角色不够；管理员试图停用自己 |
| 403 | `USER_DISABLED` | 账号被停用后仍拿旧 token 访问 / 再次登录 |
| 400 | `INVITE_INVALID` | 邀请码不存在或已过期 |
| 400 | `INVITE_USED` | 邀请码已被使用 |
| 400 | `PASSWORD_MISMATCH` | 改密时旧口令不对（**故意用 400 不用 401**：401 会被前端当成登录过期，把人莫名踢下线） |
| 409 | `USERNAME_TAKEN` | 注册/建号时用户名重复 |

401 会带 `WWW-Authenticate: Bearer`，方便标准客户端识别。

## 4. 三个关键设计

**角色以数据库为准，不信 token 里的 role。** token 里的 `role` 只是签发时的快照；
`get_current_user` 每次请求都会按 `sub` 回库读用户，所以管理员一停用某人，那人手里的
旧 token 立刻失效（403），不用等 12 小时过期。代价是每个请求多一次 sqlite 主键查询——量级可忽略。

**注册是「建号 + 作废码」一个事务。** 先 `check_invitation` 做只读校验给出明确错误，
再在同一个连接事务里 `INSERT users` + `UPDATE invitation_codes ... WHERE is_used=0`，
靠 `rowcount` 判断有没有被并发抢走；任何一步失败整体回滚，不会出现「码没了但人没建成」。

**口令校验不区分「用户不存在」和「密码错」。** 两种都返回 `INVALID_CREDENTIALS`，
避免用登录接口枚举用户名。bcrypt 的 `truncate_error=False` 让超长口令被截断而不是 500。

## 5. 前端怎么接（P8 已落地）

Streamlit 侧（`app/web/`）就三件事：**入口守门、请求带票、401 回登录页**。

- **会话键**：`jwt_token`（当前 token）、`auth_user`（登录返回的 user 快照）、`auth_flash`
  （跨 rerun 一次性提示）。`api_token` / `api_user` 仍兼容读，P7 的老会话不会被踢出去。
  读写都收在 `app/web/auth_state.py`，页面里不再散落字符串键名。
- **请求带票**：`MatchApi(token_provider=...)` 每次请求现读 `current_token()`，登录/退出后
  不用重建客户端；`cache.py` 里的 `@st.cache_data` 函数显式带 `token=` 参数，进缓存键，
  换账号不会命中上一个人的数据。
- **401 统一出口**：`api_client` 发现「这次请求带了 token 但返回 401」就调用处理器
  （`on_unauthorized`，缓存层用入口注册的全局处理器），处理器清会话 + 写 flash + `st.rerun()`；
  登录接口自身的 401（口令错）不带 token，所以照常把 `ApiError` 抛给表单显示，不会被当成过期。
- **无界面部署**可直接设 `ATM_API_TOKEN`（环境变量或 Streamlit secrets）跳过登录页。

## 6. 前端登录页、路由守卫与账号管理（P8）

**路由守卫**：`app.py::main` 先看 `current_token()`。没有 token 就把侧栏（含折叠把手和
左边缘热区）整块 CSS 隐藏，只渲染登录卡片，业务页一行都不执行——所以匿名打开既看不到菜单，
也不会满屏 401。

**双 Tab 登录卡片**：`_render_gate` 用 `st.tabs(["登录", "邀请码注册"])`：

- 登录 Tab 调 `POST /auth/login`，成功后 `sign_in(token, user)` 再 `st.rerun()`；
- 注册 Tab 收用户名、密码、确认密码、邀请码，前端先校验两次密码一致与必填，再调
  `POST /auth/register`；按需求**不自动登录**，只提示「注册成功，请切换到『登录』Tab 登录」，
  并把新用户名预填进登录框（`gate_prefill_username` → 固定 key `gate-username`），密码框清空。
- 提示条是自绘的 `.atm-gate__msg`（按 `TONE_COLORS` 上语义色），**不用 `st.error`**，界面里没有默认红字。

**侧栏账号区**：菜单下面一条分隔线 + 「欢迎，[用户名]」+ 角色胶囊 + 「退出登录」。
退出只清本地 token（`sign_out()`）、清 `st.cache_data`、留一条 flash 再回登录页。

**账号管理页**（`views/accounts.py`，入口 `nav-accounts`，仅 `role == "admin"` 渲染）：

- 用户列表：KPI（总数/在用/管理员）+ 每行用户名、角色、在用状态、`#id` 与创建时间；
  自己那行只显示「不可停用自己」，别人的行有停用/启用按钮；
- 生成邀请码：有效期 0–365 天（0 = 永不过期），成功后 `st.code()` 展示，并提示
  「让对方打开登录页 →『邀请码注册』粘贴」；
- 越权保护：普通用户即使手改 `session_state["page"]` / URL，也会被强制回「岗位管理」。

## 7. 账号生命周期（P10）：改密、重置、改名、旧 token 作废

**凭据版本 `token_version`**：JWT 的 payload 多一个 `tv` 声明。改密或被管理员重置时，
`users.token_version` 自增，`get_current_user` 发现 `payload.tv != user.token_version` 就 401。
所以「旧 token 还能不能用」不靠前端记性——服务端直接不认；前端只是同步把人送回登录页。

- **自助改密** `PATCH /auth/password`：先 `verify_password(old)`，错给 400（不是 401）；
  新口令长度 ≥6、不能与旧口令相同；成功后 `sign_out()` + flash「密码修改成功，请重新登录」+ rerun，
  用户回到登录卡片、密码框已清空。
- **管理员重置** `PATCH /users/{id}/reset_password`：不传 `new_password` 就生成 8 位临时口令
  （字符集排除 `0O1Il`，方便电话里念）；明文只在本次响应里返回，前端用 `st.code()` 展示一次。
  管理员不能重置自己（改自己走「个人中心」），否则等于绕开旧口令校验。
- **改显示名** `PATCH /users/{id}/profile`：本人可改自己，admin 可改任何人；
  `username` 是登录凭据，没有对应的写接口。
- **没有自助找回**：登录卡片底部固定一行「忘记密码？请联系系统管理员重置（登录后也可在
  「个人中心」自己改）」，把预期堵在这里，不做假入口。

前端入口：「侧栏 → 个人中心」（`nav-profile`，`views/profile.py`），左边账号信息 + 显示名，
右边修改密码表单；账号管理页每行（除自己）多一个「重置密码」按钮，显示名走行内「修改显示名」折叠块。

## 8. 已知取舍

- **token 放 query 只给简历原件这一个端点**：`?token=` 会进浏览器历史与后端访问日志。
  真要对外演示，应该改成「登录换一张一次性下载票据」。当前把风险写在这里，不假装没有。
- **没有刷新 token / 没有登出黑名单**：JWT 无状态，退出只是前端丢弃 token；
  要强制下线就停用账号（服务端读库，立刻生效）。P10 起「改密/被重置」会让该账号所有旧 token
  失效（`tv` 版本不匹配），但**主动退出登录**仍只清本地——退出不会把别的设备踢下线。
- **临时口令是一次性的弱口令**：8 位、人肉传递，只能算「把门打开」；正确姿势是管理员口头给出后
  要求员工登录即改。系统目前不强制首次登录改密（没有 `must_change_password` 标记）。
- **管理员口令没有默认值**：不配 `AUTH_ADMIN_PASSWORD` 就拒绝启动（P10.1）；仓库文档与 `.env.example`
  里都不再出现任何可用口令，`.env.example` 只有占位符 `change-me-before-deploy`。启动日志在没配 `JWT_SECRET` 时会告警。
- **注册后不自动登录**：按需求只提示切 Tab，多一步点击，换来「新账号确实能用」的确认。
- **前端守卫只管界面，权限仍在后端**：隐藏菜单只是不碍眼，越权请求照样 403；
  手改 URL 也只能进到「权限不足」面板。
