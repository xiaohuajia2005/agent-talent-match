# Runbook：从 git history 里清掉泄露的管理员口令（P10.1 实操记录）

> 这份文档只记录「怎么做的、怎么验证的」，**不记录被清理的那个口令本身**。
> 谁要是把口令再写回任何文件（代码、文档、示例配置、commit message），这次清理就白做了。

## 为什么做

P7 把演示用的管理员默认口令硬编码成 `Settings.auth_admin_password` 的兜底值，又抄进了 README 与
`.env.example`。仓库是公开的，于是这串口令等于公开发布：任何按文档起来、且没改过口令的实例，
管理员口令都长一个样。P10.1 做了两件事——

1. 代码层面断根：`app/config.py` 删除兜底值，缺 `AUTH_ADMIN_PASSWORD` 直接拒绝启动；
2. 历史层面清扫：用 `git filter-repo` 把历史提交里的这串口令替换成 `***REMOVED***`，再 force push。

## 备份（做任何历史改写之前）

```powershell
git clone --mirror "C:\Users\qianzhou\Desktop\atm" "C:\Users\qianzhou\Desktop\atm-backup-20261209"
git --git-dir="C:\Users\qianzhou\Desktop\atm-backup-20261209" log --oneline -1   # 确认 HEAD 对得上
```

2026-12-09 那次的实际备份：`C:\Users\qianzhou\Desktop\atm-backup-20261209`
（`master` = 清理前的 `2b8323b`，`refs/remotes/origin/master` = 清理前的远端 `3de6430`）。
镜像 clone 带全部分支与远端跟踪引用，出问题可以整体换回去。

## 执行

```powershell
# 1) 装工具（只是本机 venv，不进 requirements，CI 不需要）
.\.venv\Scripts\python.exe -m pip install git-filter-repo

# 2) 规则文件放仓库外，一行一条：只写字面量，命中即替换为 ***REMOVED***
"$env:TEMP\replace-password.txt"   # 内容就是那串口令，一行

# 3) 改写（会重建所有 commit，并删掉 origin remote）
.\.venv\Scripts\git-filter-repo.exe --force --replace-text "$env:TEMP\replace-password.txt"
```

注意：

- 改写后**所有 commit SHA 都变了**（本地 `2b8323b` → `03426cc`），旧 SHA 在远端立即失效；
- `filter-repo` 会顺手删掉 `origin`，推之前要 `git remote add` 回去；
- 它会重打包 `.git`，改写前的对象被清掉——所以第 0 步的备份不是可选项。

## 验证（别只看命令有没有报错）

```powershell
# 1) 每个 commit 的树里都不再有那串口令（应为 0 命中）
$hit = 0
foreach ($c in (git rev-list --all)) { if (git grep -l "<那串口令>" $c -- 2>$null) { $hit++ } }
$hit

# 2) 旧提交里的默认值应该已经变成占位符
git show <某旧提交>:app/config.py | Select-String "auth_admin_password"

# 3) 当前 HEAD 别提「REMOVED」也不该有口令字面量
git grep -n "REMOVED" HEAD -- .
```

2026-12-09 的结果：43 个 commit、0 命中；`5aef105:app/config.py` 显示
`auth_admin_password: str = "***REMOVED***"`；HEAD 干净。

## 推上去

```powershell
git remote add origin git@github.com:xiaohuajia2005/agent-talent-match.git
git push --force origin master
```

推完再验一遍远端（本地 remote-tracking 不算数）：

```powershell
git clone --mirror git@github.com:xiaohuajia2005/agent-talent-match.git "$env:TEMP\atm-remote-check.git"
# 在 clone 出来的裸库里重复上面「验证」的三步
```

## 副作用与残留（说清楚，不粉饰）

**实测（2026-12-09，force push 之后立刻查的）：**

| 旧 SHA | GitHub API 是否还能取到 | 说明 |
| --- | --- | --- |
| `3de6430` | **能**，且其 `app/config.py` 里仍读得到那串口令 | GitHub 不因为分支不指向就立刻 gc 悬空对象 |
| `2b8323b` | 404 | 这个提交从没推上去过（只存在于本地与备份里） |
| `41b3e03` | 能 | 同上，悬空对象仍可按 SHA 直接访问 |

结论：**`git filter-repo` + force push 只让分支不再指向旧提交，不能保证 GitHub 上的悬空对象立刻消失。**
要彻底清掉，三条路——① 联系 GitHub Support 清理缓存视图；② 删库重建（最彻底，代价是 issue/star 归零）；
③ 承认这串口令已经泄了，**把它在所有还活着的实例上换掉**，让旧值失效。

第三条是唯一"立刻生效"的一条，所以真正的收尾动作是改口令，不是改文档：

```powershell
# 登录后调 PATCH /auth/password（旧口令校验通过才会换，换完 token_version+1，所有旧 token 同时失效）
$body = @{ old_password = "<旧>"; new_password = "<新的随机长串>" } | ConvertTo-Json
Invoke-RestMethod -Method Patch -Uri "http://127.0.0.1:8080/auth/password" `
  -Headers @{ Authorization = "Bearer $token" } -ContentType "application/json" -Body $body
```

其余残留：

- **别人手上的 clone 全部对不上**：协作者必须重新 clone，否则下次 push 会把旧历史又推回来。
- **PR / issue 里的旧 commit 链接会失效**。
- **本机 `.env` 仍是旧口令**：它是未跟踪文件，清理历史不影响它；本地演示沿用旧口令，但**任何对外
  部署都必须换掉**，否则「历史清理」只是把公开答案从文档里挪进了部署现场。
