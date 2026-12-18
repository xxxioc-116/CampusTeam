# 干净环境启动与双账号验收执行记录（Issue #56）

本文件记录一次**真实的干净检出启动**与**双账号业务链路冒烟**的本机执行过程，作为“附 CI 或本机执行记录”的验收证据。所有口令/ Token 均为临时值，未写入仓库。

- 执行日期：2026-12-18
- 环境：Windows，Python 3.13.14（新建 `.venv`），SQLite（独立演示库 `local-demo.sqlite3`），`DJANGO_DEBUG=true`
- 基线：`main`（合并 PR #51/#52 后），Issue #56
- 说明：执行前本机无 `.venv` 且系统 Python 未安装 Django，符合“干净环境”假设；依赖、迁移、演示数据均从零完成。

## 一、依赖安装（从零）

```
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
python -c "import django, rest_framework, dotenv; print(django.get_version())"
```

结果：

```
django 5.1.13 drf ok
```

> 记录：首次用默认 pip 源安装时报 “Could not find a version that satisfies Django==5.1.13 (from versions: none)”——系统代理拦截了默认源；改用清华镜像后成功。这是本机网络问题，非项目缺陷，已写入启动说明的“常见问题”。

## 二、迁移与演示数据

```
$env:DJANGO_DEBUG = 'true'
$env:DB_NAME = Join-Path (Get-Location) 'local-demo.sqlite3'
$env:CAMPUS_DEMO_PASSWORD = '<本机临时口令，≥12字符>'
python manage.py check
python manage.py migrate --noinput
python manage.py seed_recommendation_demo
```

结果（摘要）：

```
System check identified no issues (0 silenced).
Applying core.0002_recommendationprofile_recommendationrequirement... OK
Applying core.0003_recommendationrequirement_weights... OK
Applying sessions.0001_initial... OK
team_id=1; users=rec_leader,rec_candidate,rec_admin; no real student data used
```

## 三、启动后端

```powershell
python manage.py runserver 127.0.0.1:8000 --noreload
```

结果（`--noreload` 关闭自动重载，不走 autoreloader，故无 `Watching for file changes with StatReloader` 行）：

```
Performing system checks...

System check identified no issues (0 silenced).
Django version 5.1.13, using settings 'campusteam.settings'
Starting development server at http://127.0.0.1:8000/
Quit the server with CTRL-BREAK.
```

## 四、双账号冒烟（真实 HTTP，非 Mock / 非 test client）

```powershell
.\.venv\Scripts\python.exe scripts\smoke_clean_start.py `
  --base-url http://127.0.0.1:8000/api/v1 `
  --admin-user rec_admin `
  --admin-password '<本机临时口令>'
```

逐项输出（状态码即断言结果）：

| 步骤 | 接口 / 动作 | 结果 |
|---|---|---|
| 健康检查 | `GET /health` | HTTP 200 |
| 双账号注册 | `POST /auth/register` ×2 | HTTP 201 / 201 |
| 双账号登录 | `POST /auth/login` ×2 | HTTP 200 / 200 |
| 画像持久化 | `PATCH /profiles/me` ×3（leader / student / candidate） | HTTP 200 |
| 创建项目（自动成队长） | `POST /projects` | HTTP 201 |
| 读取本人资料取 team_id | `GET /profiles/me` | HTTP 200 |
| 配置团队需求 | `PATCH /teams/{id}/recommendation-requirements` | HTTP 200 |
| **权限边界：普通学生读管理员统计** | `GET /admin/analytics`（学生 Token） | **HTTP 403** |
| 申请 | `POST /projects/{id}/applications` | HTTP 201 |
| 审批入队 | `POST /applications/{id}/transition` `{action:accept}`（队长） | HTTP 200 |
| 预置候选资料（使其进入推荐池） | `POST /auth/register`、`PATCH /profiles/me`（候选） | 201 / 200 |
| **可解释推荐并从结果中取同一候选** | `GET /teams/{id}/recommendations?top_k=50`，断言结果非空、含带 `scores`/`contributions`/`reasons` 的该候选 | HTTP 200 |
| 邀请该推荐候选 | `POST /teams/{id}/invitations`（`invitee_id` 取自推荐结果） | HTTP 201 |
| 邀请收件箱 | `GET /invitations` | HTTP 200 |
| 被邀请人接受入队 | `POST /invitations/{id}/transition` `{action:accept}` | HTTP 200 |
| **重新读取团队成员确认入队** | `GET /teams/{id}/capability-matrix`，断言该候选 id 在 `members` 中 | HTTP 200 |
| 管理员登录 | `POST /auth/login`（rec_admin） | HTTP 200 |
| **管理员统计** | `GET /admin/analytics` | **HTTP 200** |
| **审计日志** | `GET /admin/audit-logs?page_size=5` | **HTTP 200** |

结论输出：

```
SMOKE PASSED: all acceptance checks succeeded
```

后端访问日志对应关键行（节选）：

```
"GET /api/v1/health HTTP/1.1" 200
"POST /api/v1/auth/register HTTP/1.1" 201
"GET /api/v1/admin/analytics HTTP/1.1" 403   <- 普通学生被拒
"GET /api/v1/admin/analytics HTTP/1.1" 200   <- 管理员放行
"GET /api/v1/admin/audit-logs?page_size=5 HTTP/1.1" 200
```

## 五、验收标准对照

| 验收项 | 是否通过 | 证据 |
|---|---|---|
| 从干净检出按说明启动成功 | 通过 | 第一节（新建 venv + 装依赖）、第二节（迁移/seed）、第三节（runserver） |
| 跑通注册 | 通过 | 双账号注册 201 |
| 跑通创建项目 | 通过 | `POST /projects` 201，自动成队长 |
| 跑通申请审批 | 通过 | 申请 201 → 队长 accept 200 |
| 跑通推荐→邀请→入队同一条链路 | 通过 | 预置候选 → 推荐结果含该候选（带五项分数/贡献/解释）→ 用其 id 邀请 → 接受 → 重读 `capability-matrix` 确认在 `members` 中 |
| 普通用户不能打开管理员统计 | 通过 | 学生 `GET /admin/analytics` **403** |
| 管理员可打开统计/审计 | 通过 | 管理员 `GET /admin/analytics`、`/admin/audit-logs` **200** |
| 前端构建可执行 | 通过 | 见第六节 `npm ci` + `npm run build` 本机输出 |
| 附本机执行记录 | 通过 | 本文 + `scripts/smoke_clean_start.py` 可复现 |

## 六、前端构建执行证据

同一检出（commit 见文末）上，在 `frontend/` 目录执行依赖安装与生产构建：

```powershell
cd frontend
npm ci --registry https://registry.npmmirror.com
npm run build
```

结果（本机实测摘要）：

```
added 308 packages in 5m

> campusteam-frontend@0.1.0 build
> vite build

vite v6.4.5 building for production...
✓ 2217 modules transformed.
dist/index.html                   0.37 kB │ gzip:   0.30 kB
dist/assets/index-DdZuRANv.css   366.87 kB │ gzip:  49.74 kB
dist/assets/Team-psYBucoe.js    461.50 kB │ gzip: 157.93 kB
dist/assets/index-CCdn4qj5.js  1072.59 kB │ gzip: 354.80 kB
✓ built in 29.83s
```

> 说明：构建成功产出 `dist/`；vite 对超过 500 kB 的 chunk 给出体积提示（warning），不影响构建成功，属非阻断优化项。`npm ci` 因本机网络使用 npmmirror 镜像，与项目文档口径一致。

## 七、复现方式

按 [windows-clean-start.md](windows-clean-start.md) 第 0–5 节执行；冒烟脚本可重复运行（内部使用随机用户名，不会与演示数据冲突）。CI 侧等价门禁见 [ci-gate.md](ci-gate.md) 与 `.github/workflows/quality.yml`，可用 GitHub Actions 运行记录作为补充证据。

---

**本次验证涉及的两个 commit（分别对应不同对象，勿混用）**：

- **服务端代码基线 SHA**：`cc8c4791d837206a31a3a7d3d7de2d6ee5c85319`（分支 `docs/clean-start-issue-56`）。后端服务代码、推荐算法、权限逻辑与审计日志接口均来自该基线；本次修正未改动任何后端逻辑，因此该 SHA 单独即可复现被验证的服务端行为。
- **本次冒烟脚本与执行记录对应的 PR head SHA**：`a42ec4280cc420b10df0d44ae4323fd562f66157`。强化后的 `scripts/smoke_clean_start.py`（真实推荐结果取同一用户 → 邀请 → 能力矩阵确认入队）与本执行记录均出自该 head；最新真实 HTTP 冒烟与前端构建均在该 head 对应的工作树上执行。

两个 SHA 的区别：前者是**被验证的后端代码版本**，后者是**执行验证的脚本/文档版本**。此前把两者合并表述为"均在该基线检出上执行"不够准确，特此拆开写明。
