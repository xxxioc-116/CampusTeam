# Windows 干净环境启动与双账号验收说明

适用对象：在**未安装任何项目依赖**的 Windows 机器上，从 `main` 的干净检出启动 CampusTeam，并用两个账号跑通核心业务链路。对应 Issue #56。

本文所有命令在仓库根目录的 **PowerShell** 中执行；路径均相对仓库根目录。全程不提交 `.env`、`db.sqlite3`、口令或 Token。

## 0. 前置要求

- Python 3.11+（CI 验证环境为 3.13；本文以 3.13 为例），安装时勾选 “Add Python to PATH”。
- Node.js 18+ 与 npm（仅在需要前端界面时安装；纯后端冒烟可跳过第 4 节）。
- 一个可用的网络（首次安装依赖）。若 pip 走代理，按本机网络设置 `--proxy` 或配置 `PIP_INDEX_URL`。

验证安装：

```powershell
python --version
node --version   # 仅前端需要
```

## 1. 干净检出

```powershell
git clone https://github.com/xxxioc-116/CampusTeam.git
cd CampusTeam
git checkout main
git pull origin main
```

确认工作区干净：

```powershell
git status -sb
```

## 2. 后端依赖（从零）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

说明：

- `requirements.txt` 是常规安装清单；CI/可复现环境用 `requirements-ci.txt`，它带 SHA-256 哈希锁，安装命令为
  `python -m pip install --only-binary=:all: --require-hashes -r requirements-ci.txt`。
- 若 `Activate.ps1` 被执行策略拦截，用 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` 后再激活。

验证：

```powershell
python -c "import django, rest_framework; print(django.get_version())"
```

## 3. 环境变量、迁移与演示数据

`.env.example` 提供模板。生产式启动必须设置 `DJANGO_SECRET_KEY`；本地演示用 `DJANGO_DEBUG=true` 即可。

```powershell
Copy-Item .env.example .env
# 用编辑器打开 .env，设置 DJANGO_SECRET_KEY 为随机值；本地演示可设 DJANGO_DEBUG=true
```

本文用**独立演示库**，避免覆盖开发数据；口令只存在于当前 PowerShell 进程：

```powershell
$env:DJANGO_DEBUG = 'true'
$env:DB_NAME = Join-Path (Get-Location) 'local-demo.sqlite3'
$env:CAMPUS_DEMO_PASSWORD = 'demo-' + [guid]::NewGuid().ToString('N')

python manage.py migrate --noinput
python manage.py seed_recommendation_demo
```

`seed_recommendation_demo` 创建三个演示账号：`rec_leader`（队长）、`rec_candidate`（学生）、`rec_admin`（管理员），口令均为上面的 `$env:CAMPUS_DEMO_PASSWORD`。记下该口令用于第 5 节验收（不要写进任何文件）。

自检（应无待迁移项、检查通过）：

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
```

## 4. 前端构建与启动（可选，界面验收需要）

```powershell
cd frontend
npm ci --ignore-scripts
npm run build
cd ..
```

只做后端冒烟可跳过本节。需要界面时，另开一个 PowerShell 终端并激活 `.venv`，按第 6 节启动前后端。

## 5. 启动与后端冒烟验收

保持第 3 节的环境变量在同一个 PowerShell 会话中，启动后端：

```powershell
python manage.py runserver 127.0.0.1:8000 --noreload
```

另开一个终端执行冒烟脚本（脚本只用标准库调用真实 HTTP 接口，覆盖验收标准全链路）：

```powershell
.\.venv\Scripts\python.exe scripts\smoke_clean_start.py `
  --base-url http://127.0.0.1:8000/api/v1 `
  --admin-user rec_admin `
  --admin-password '<第3节生成的 CAMPUS_DEMO_PASSWORD>'
```

脚本逐项验证并打印 `HTTP <状态>`，全部通过时输出 `SMOKE PASSED`，覆盖：

| 步骤 | 接口 / 动作 | 期望 |
|---|---|---|
| 健康检查 | `GET /health` | 200，status=ok |
| 双账号注册 | `POST /auth/register`（两名随机学生） | 201 |
| 登录 | `POST /auth/login` ×2 | 200，取得 Token |
| 画像持久化 | `PATCH /profiles/me` ×2 | 200 |
| 创建项目 | `POST /projects` | 201，自动成为队长 |
| 配置团队需求 | `PATCH /teams/{id}/recommendation-requirements` | 200 |
| **权限边界** | 普通学生 `GET /admin/analytics` | **403** |
| 申请审批 | `POST /projects/{id}/applications` → 队长 `transition accept` | 201 / 200 |
| 可解释推荐 | `GET /teams/{id}/recommendations` | 200 |
| 邀请入队 | `POST /teams/{id}/invitations` → 被邀请人 `transition accept` | 201 / 200 |
| **管理员统计** | 管理员 `GET /admin/analytics`、`GET /admin/audit-logs` | **200** |

任何一项失败，脚本打印 `SMOKE FAILED` 并以非零码退出；按提示定位对应接口。

## 6. 界面验收（可选）

后端保持运行，前端终端执行：

```powershell
$env:VITE_USE_MOCK = 'false'
$env:API_PROXY_TARGET = 'http://127.0.0.1:8000'
cd frontend
npm run dev
```

浏览器打开 `http://127.0.0.1:5173`，用 `rec_leader` / `rec_candidate` / `rec_admin` 与第 3 节口令登录，按 [演示脚本](demo-script.md) 走一遍界面链路。

一键启动/停止本地演示（会使用 `local-demo.sqlite3`，随机口令）：

```powershell
.\scripts\start-demo.ps1
.\scripts\stop-demo.ps1
```

## 7. 执行记录与证据

- 脚本标准输出即本机执行记录；可将输出重定向保存：
  `scripts\smoke_clean_start.py ... | Tee-Object -FilePath smoke.log`（`smoke.log` 不要提交）。
- CI 侧等价检查见 [.github/workflows/quality.yml](../.github/workflows/quality.yml) 与 [ci-gate.md](ci-gate.md)；
  CI 运行记录（Actions 页面）可作为“附 CI 或本机执行记录”的验收证据。
- 真实浏览器全链路 E2E 见 [e2e-defense-chain.md](e2e-defense-chain.md) 与 `scripts/test-real.ps1`。

## 8. 常见问题

| 现象 | 处理 |
|---|---|
| `python` 不是内部命令 | 重新安装 Python 并勾选 Add to PATH，或用绝对路径调用 |
| `Activate.ps1` 被拒绝 | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| pip 超时 | 配置国内镜像或网络代理；可复现环境用 `requirements-ci.txt` 哈希锁 |
| `DJANGO_SECRET_KEY must be set` | 设置 `.env` 或环境变量；本地演示设 `DJANGO_DEBUG=true` |
| `CAMPUS_DEMO_PASSWORD ... at least 12` | 口令长度需 ≥12，重新生成一个 |
| 端口 8000 被占用 | 关闭占用进程，或改用其他端口并在 `--base-url` 中同步 |
| 管理员统计返回 403 | 用 `rec_admin` 账号登录；普通学生账号必定被拒（这是验收项） |
| 提示已有待处理申请/邀请 | 冒烟脚本用随机用户名，重复运行不会冲突；初次失败可换新演示库重跑 |

## 9. 安全与清理

- 口令只放在进程环境变量中，验证结束关闭终端即失效；不要写入 `.env`、日志或提交。
- 演示库 `local-demo.sqlite3` 属本机临时数据，不提交。
- 停止后端：`Ctrl+C`；停止前端：`Ctrl+C`；一键演示用 `scripts\stop-demo.ps1`。
