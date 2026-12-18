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

```
python manage.py runserver 127.0.0.1:8000 --noreload
```

结果：

```
Starting development server at http://127.0.0.1:8000/
Watching for file changes with StatReloader
```

## 四、双账号冒烟（真实 HTTP，非 Mock / 非 test client）

```
python scripts/smoke_clean_start.py \
  --base-url http://127.0.0.1:8000/api/v1 \
  --admin-user rec_admin \
  --admin-password '<本机临时口令>'
```

逐项输出（状态码即断言结果）：

| 步骤 | 接口 / 动作 | 结果 |
|---|---|---|
| 健康检查 | `GET /health` | HTTP 200 |
| 双账号注册 | `POST /auth/register` ×2 | HTTP 201 / 201 |
| 双账号登录 | `POST /auth/login` ×2 | HTTP 200 / 200 |
| 画像持久化 | `PATCH /profiles/me` ×3 | HTTP 200 |
| 创建项目（自动成队长） | `POST /projects` | HTTP 201 |
| 读取本人资料取 team_id | `GET /profiles/me` | HTTP 200 |
| 配置团队需求 | `PATCH /teams/{id}/recommendation-requirements` | HTTP 200 |
| **权限边界：普通学生读管理员统计** | `GET /admin/analytics`（学生 Token） | **HTTP 403** |
| 申请 | `POST /projects/{id}/applications` | HTTP 201 |
| 审批入队 | `POST /applications/{id}/transition` `{action:accept}`（队长） | HTTP 200 |
| 可解释推荐 | `GET /teams/{id}/recommendations` | HTTP 200 |
| 注册并邀请候选 | `POST /auth/register`、`POST /teams/{id}/invitations` | 201 / 201 |
| 邀请收件箱 | `GET /invitations` | HTTP 200 |
| 被邀请人接受入队 | `POST /invitations/{id}/transition` `{action:accept}` | HTTP 200 |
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
| 跑通推荐邀请与入队 | 通过 | 推荐 200 → 邀请 201 → 收件箱 200 → 接受 200 |
| 普通用户不能打开管理员统计 | 通过 | 学生 `GET /admin/analytics` **403** |
| 管理员可打开统计/审计 | 通过 | 管理员 `GET /admin/analytics`、`/admin/audit-logs` **200** |
| 附本机执行记录 | 通过 | 本文 + `scripts/smoke_clean_start.py` 可复现 |

## 六、复现方式

按 [windows-clean-start.md](windows-clean-start.md) 第 0–5 节执行；冒烟脚本可重复运行（内部使用随机用户名，不会与演示数据冲突）。CI 侧等价门禁见 [ci-gate.md](ci-gate.md) 与 `.github/workflows/quality.yml`，可用 GitHub Actions 运行记录作为补充证据。
