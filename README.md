# 日程管理系统

一个以「今天」为中心的中文任务工作台：打开即看今天，切换日期即可排任务，点圆形勾选框完成任务，误操作可撤销。

本项目基于原有 Flask 单文件应用重构：保留账号、月历、循环任务与管理员入口，按 `docs/系统开发设计.md` 与 `docs/系统开发计划.md` 补齐任务接口、日期工作台、完成撤销、并发保护与版本化迁移。

## 功能

- **统一侧边导航**：四个模块共用一套侧栏，当前模块高亮；鼠标移到其它项时选中指示器平滑滑动，键盘焦点同样生效；移动端折叠为顶部横向导航。
- **持久登录**：关掉浏览器再打开不用重新登录；闲置 60 分钟（期间不操作也不刷新）才需要重新登录，期间每次访问自动续期。
- **日期工作台**：一周七天日期条、上下周切换、月历跳转、回到今天、当日完成进度。
- **任务卡片**：新增、编辑、改期、删除、完成、恢复；只填标题也能保存。
- **完成反馈**：勾选即时反馈，卡片过渡到「已完成」，约 5 秒内可撤销；已完成分组可折叠。
- **并发与幂等**：`version` 乐观锁防止多标签页互相覆盖；`request_id` 幂等避免连点重复创建。
- **旧数据兼容**：旧 `description` 原文保留并可展开查看，首次编辑前作为标题展示。
- **响应式**：手机单列 + 底部弹层 + 拇指区新增按钮；桌面日期导航与任务并排。
- **可访问性**：原生 `<dialog>`、可见焦点、aria-live 播报、44×44 触控目标、减少动态效果。

## 技术栈

Flask 2.3 · Jinja2 · Flask-Login · SQLAlchemy 2.0 / Flask-SQLAlchemy 3.0 · SQLite · 原生 CSS/JS（无前端框架）。

## 快速开始

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

打开 http://127.0.0.1:5000 ，注册账号并登录，会直接进入今天的工作台。

生产环境请设置 `SCHEDULE_ENV=production` 与 `SCHEDULE_SECRET_KEY`，详见[运行说明](docs/运行说明.md)。

## 启动脚本

双击 `启动.bat`（菜单）或 `静默启动.bat`（直接后台启动），也可以在该目录执行 `.\start.ps1`。脚本会先检测项目是否已在运行，再给出两个选择：

```
=== 日程管理系统 ===
目录  : D:\日程管理
地址  : http://127.0.0.1:5000
端口  : 5000
状态  : 未运行

  1) 启动项目
  2) 关闭项目      （当前未运行，不可用）
  Q) 退出
```

- **打开很快**：批处理用文件锁判断状态，`静默启动.bat` 返回约 20–30 ms，菜单首屏约 35 ms；解释器路径缓存在 `.run\pythonw.txt`，只有首次运行才做环境探测。服务本身约 0.5–1.2 s 就绪。
- **后台静默运行**：优先用 `pythonw.exe` 启动，没有控制台窗口；没有时退回 `python.exe` 并隐藏窗口。脚本窗口只用于选择操作，关掉它不会停止服务。
- **日志**：统一写 `logs\server-<端口>.log`，包含启动、请求与异常，5 MB 轮转保留 5 份；启动失败会直接显示日志末尾。
- 已在运行时选 1 会提示「无需重复启动」；未运行时选 2 会提示「当前没有运行中的实例」。
- 也支持参数方式：`.\start.ps1 -Action start|stop|status`，`-Port 5050` 换端口。
- 检测依据：端口监听 + PID 记录（`.run\server.json`）+ `/healthz` 健康检查；端口被其他程序占用时拒绝启动，也不会误杀别人的进程。

## 升级旧库

```bash
python manage.py backup     # 先备份到 backups/
python manage.py migrate    # 版本化迁移，可重复执行
python manage.py verify     # 表结构、索引、数量与旧数据预检
```

忘记密码或想清空数据：

```bash
python manage.py set-password <用户名>   # 只重置密码，保留数据
python manage.py reset --yes             # 清空账号与任务（自动备份到 backups/pre-reset-*.db）
```

## 目录

```
app.py  config.py  extensions.py  csrftoken.py  models.py  migrations.py  manage.py
start.ps1  启动.bat  静默启动.bat     检测状态并提供启动 / 关闭，服务后台静默运行
services/tasks.py        业务规则（校验、排序、版本、幂等、月度汇总）
api/tasks.py             任务接口
views/pages.py           页面路由
templates/workbench.html 日期工作台
static/nav.css|nav.js   统一侧栏导航与滑动指示器
static/workbench.css|js  工作台视觉与交互
static/favicon.*、icon-*.png、apple-touch-icon.png、site.webmanifest  站点图标与站点清单
scripts/                 HTTP 冒烟、浏览器验收、性能采样、图标生成（make_icons.py）
docs/                    设计、计划、运行说明、接口、验收记录、参考核对
```

## 接口速览

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/tasks?date=YYYY-MM-DD` | 按日读取（今天为默认） |
| `GET /api/tasks/summary?month=YYYY-MM` | 按月汇总每日待办/完成数 |
| `POST /api/tasks` | 新建，`request_id` 幂等 |
| `PATCH /api/tasks/{id}` | 编辑，带 `version` |
| `PUT /api/tasks/{id}/completion` | 完成/恢复 |
| `DELETE /api/tasks/{id}` | 删除，带 `If-Match` 版本 |

完整字段、错误码与示例见[接口说明](docs/接口说明.md)。

## 测试与验收

```bash
python -m pytest tests -q
python scripts/smoke_http.py http://127.0.0.1:5000
python scripts/browser_check.py http://127.0.0.1:5000
python scripts/perf_check.py http://127.0.0.1:5000
```

最近一次结果：64 项测试通过；HTTP 冒烟 16 项通过；浏览器验收 36 项通过；100 条单日任务勾选反馈 43.6 ms。详见[验收记录](docs/验收记录.md)。

## 文档

- [系统开发设计](docs/系统开发设计.md)
- [系统开发计划](docs/系统开发计划.md)
- [运行说明](docs/运行说明.md)
- [接口说明](docs/接口说明.md)
- [验收记录](docs/验收记录.md)
- [前端审视](docs/前端审视.md)
- [参考项目核对](docs/参考项目核对.md)

## 说明

- 本项目面向个人日常使用，首版业务时区为 Asia/Shanghai。
- 数据默认存放在 `instance/schedule.db`（已加入 `.gitignore`），备份输出在 `backups/`。
