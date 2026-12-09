"""页面路由：账号、日期工作台、旧日历与循环任务、管理员入口。"""

from datetime import date as date_type
from datetime import timedelta

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import (
    current_user,
    login_required,
    login_user,
    logout_user,
)

from extensions import db
from models import RecurringTask, Task, User
from services import tasks as task_service

bp = Blueprint("main", __name__)

WEEKDAY_CN = ("一", "二", "三", "四", "五", "六", "日")


def _today():
    return task_service.business_today()


def _safe_next(value):
    """只接受站内相对路径，避免登录后被带跳到外部地址。"""
    if not value:
        return None
    text = str(value).strip()
    if not text.startswith("/") or text.startswith("//"):
        return None
    if text.startswith("/login") or text.startswith("/logout"):
        return None
    return text.rstrip("?")


def _selected_date():
    """URL 中的日期优先，非法值回退到今天。"""
    raw = request.args.get("date")
    if not raw:
        return _today(), False
    errors = {}
    day = task_service.parse_date_value(raw, "date", errors)
    if errors or day is None:
        return _today(), True
    return day, False


@bp.get("/healthz")
def healthz():
    return jsonify({"status": "ok"})


# ---------------------------------------------------------------- 账号

@bp.route("/", endpoint="index")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("main.workbench"))
    return render_template("index.html")


@bp.route("/register", methods=["GET", "POST"], endpoint="register")
def register():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        if not username or not password:
            flash("用户名和密码不能为空")
            return redirect(url_for("main.register"))
        if len(username) > 80:
            flash("用户名最多 80 个字符")
            return redirect(url_for("main.register"))
        if User.query.filter_by(username=username).first():
            flash("用户名已存在")
            return redirect(url_for("main.register"))

        user = User(username=username)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash("注册成功，请登录")
        return redirect(url_for("main.login"))

    return render_template("register.html")


@bp.route("/login", methods=["GET", "POST"], endpoint="login")
def login():
    next_url = _safe_next(request.values.get("next"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            # 会话 60 分钟滑动过期；跨浏览器重启由 stay_token Cookie 恢复
            login_user(user)
            session.permanent = True
            return redirect(next_url or url_for("main.workbench"))

        flash("用户名或密码错误")
        if next_url:
            return redirect(url_for("main.login", next=next_url))
        return redirect(url_for("main.login"))

    if current_user.is_authenticated:
        return redirect(next_url or url_for("main.workbench"))

    return render_template("login.html", next_url=next_url or "")


@bp.get("/logout", endpoint="logout")
@login_required
def logout():
    logout_user()
    session.clear()
    response = redirect(url_for("main.index"))
    from staylogin import clear_stay_cookie

    clear_stay_cookie(response)
    return response


@bp.route("/change_password", methods=["GET", "POST"], endpoint="change_password")
@login_required
def change_password():
    if request.method == "POST":
        current_pass = request.form.get("current_password") or ""
        new_pass = request.form.get("new_password") or ""

        if not current_user.check_password(current_pass):
            flash("当前密码错误")
            return redirect(url_for("main.change_password"))
        if len(new_pass) < 4:
            flash("新密码至少 4 位")
            return redirect(url_for("main.change_password"))

        current_user.set_password(new_pass)
        db.session.commit()

        flash("密码修改成功")
        return redirect(url_for("main.dashboard"))

    return render_template("change_password.html")


@bp.get("/dashboard", endpoint="dashboard")
@login_required
def dashboard():
    today = _today()
    today_tasks = Task.query.filter_by(user_id=current_user.id, date=today).all()
    pending = len([t for t in today_tasks if not t.completed])
    completed = len(today_tasks) - pending

    recurring = current_user.recurring_tasks
    daily = [task for task in recurring if task.type == "daily"]
    weekly = [task for task in recurring if task.type == "weekly"]
    monthly = [task for task in recurring if task.type == "monthly"]
    routine_counts = {
        "daily": (
            len([t for t in daily if t.last_completed == today]),
            len(daily),
        ),
        "weekly": (
            len(
                [
                    t
                    for t in weekly
                    if t.last_completed
                    and t.last_completed.isocalendar()[:2] == today.isocalendar()[:2]
                ]
            ),
            len(weekly),
        ),
        "monthly": (
            len(
                [
                    t
                    for t in monthly
                    if t.last_completed
                    and (t.last_completed.year, t.last_completed.month)
                    == (today.year, today.month)
                ]
            ),
            len(monthly),
        ),
    }

    return render_template(
        "dashboard.html",
        date=date_type,
        today=today,
        today_pending=pending,
        today_completed=completed,
        today_total=len(today_tasks),
        today_weekday="一二三四五六日"[today.weekday()],
        routine_counts=routine_counts,
        user_count=User.query.count() if current_user.is_admin else 0,
    )


# ---------------------------------------------------------------- 日期工作台

@bp.get("/tasks", endpoint="workbench")
@login_required
def workbench():
    day, fallback = _selected_date()
    today = _today()
    if fallback:
        flash("日期参数不合法，已回到今天")

    week_start = day - timedelta(days=day.weekday())
    week_days = []
    for offset in range(7):
        current = week_start + timedelta(days=offset)
        week_days.append(
            {
                "date": current.isoformat(),
                "day": current.day,
                "weekday": WEEKDAY_CN[offset],
                "is_today": current == today,
                "is_selected": current == day,
            }
        )

    prev_week = (week_start - timedelta(days=7)).isoformat()
    next_week = (week_start + timedelta(days=7)).isoformat()

    return render_template(
        "workbench.html",
        selected_date=day.isoformat(),
        today=today.isoformat(),
        selected_label="%d月%d日 周%s" % (day.month, day.day, WEEKDAY_CN[day.weekday()]),
        selected_month=day.strftime("%Y-%m"),
        week_days=week_days,
        prev_week=prev_week,
        next_week=next_week,
        is_today=day == today,
    )


# ---------------------------------------------------------------- 旧日历入口

@bp.get("/calendar", endpoint="calendar_view")
@login_required
def calendar_view():
    import calendar as calendar_module

    today = _today()
    year = request.args.get("year", type=int, default=today.year)
    month = request.args.get("month", type=int, default=today.month)
    if not 1 <= month <= 12:
        month = today.month
    if not 1900 <= year <= 2999:
        year = today.year

    cal = calendar_module.monthcalendar(year, month)
    month_name = calendar_module.month_name[month]

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    return render_template(
        "calendar.html",
        cal=cal,
        year=year,
        month=month,
        month_name=month_name,
        prev_month=prev_month,
        prev_year=prev_year,
        next_month=next_month,
        next_year=next_year,
        date=date_type,
        today=today,
    )


@bp.post("/add_task", endpoint="add_task")
@login_required
def add_task():
    raw_date = request.form.get("date") or ""
    description = (request.form.get("description") or "").strip()

    if not raw_date or not description:
        flash("日期和任务描述不能为空")
        return redirect(url_for("main.calendar_view"))

    errors = {}
    date_obj = task_service.parse_date_value(raw_date, "date", errors)
    if errors or date_obj is None:
        flash("日期格式错误")
        return redirect(url_for("main.calendar_view"))

    task = Task(
        user_id=current_user.id,
        date=date_obj,
        description=description,
        title=description[: task_service.TITLE_MAX],
        completed=False,
        version=1,
    )
    db.session.add(task)
    db.session.commit()

    return redirect(url_for("main.calendar_view", year=date_obj.year, month=date_obj.month))


@bp.get("/get_tasks/<date_str>", endpoint="get_tasks")
@login_required
def get_tasks(date_str):
    errors = {}
    task_date = task_service.parse_date_value(date_str, "date", errors)
    if errors or task_date is None:
        return jsonify({"tasks": []})

    tasks = (
        Task.query.filter_by(user_id=current_user.id, date=task_date)
        .order_by(Task.id.asc())
        .all()
    )
    payload = [
        {
            "id": task.id,
            "description": task.display_title,
            "completed": bool(task.completed),
            "title": task.display_title,
            "version": int(task.version or 1),
        }
        for task in tasks
    ]
    return jsonify({"tasks": payload})


# ---------------------------------------------------------------- 循环任务

@bp.get("/recurring", endpoint="recurring_tasks")
@login_required
def recurring_tasks():
    tasks = (
        RecurringTask.query.filter_by(user_id=current_user.id)
        .order_by(RecurringTask.id.asc())
        .all()
    )
    return render_template("recurring.html", tasks=tasks, date=date_type, today=_today())


@bp.post("/add_recurring", endpoint="add_recurring")
@login_required
def add_recurring():
    task_type = request.form.get("type") or ""
    description = (request.form.get("description") or "").strip()

    if not task_type or not description:
        flash("任务类型和描述不能为空")
        return redirect(url_for("main.recurring_tasks"))

    if task_type not in ("daily", "weekly", "monthly"):
        flash("无效的任务类型")
        return redirect(url_for("main.recurring_tasks"))
    if len(description) > 200:
        flash("任务描述最多 200 个字符")
        return redirect(url_for("main.recurring_tasks"))

    task = RecurringTask(
        user_id=current_user.id, type=task_type, description=description
    )
    db.session.add(task)
    db.session.commit()

    return redirect(url_for("main.recurring_tasks"))


@bp.post("/complete_recurring/<int:task_id>", endpoint="complete_recurring")
@login_required
def complete_recurring(task_id):
    task = db.get_or_404(RecurringTask, task_id)
    if task.user_id != current_user.id:
        flash("您没有权限操作此任务")
        return redirect(url_for("main.recurring_tasks"))

    task.last_completed = _today()
    db.session.commit()

    return redirect(url_for("main.recurring_tasks"))


# ---------------------------------------------------------------- 管理员

@bp.get("/admin", endpoint="admin_panel")
@login_required
def admin_panel():
    if current_user.role != "admin":
        flash("您没有管理员权限")
        return redirect(url_for("main.dashboard"))

    users = User.query.order_by(User.id.asc()).all()
    return render_template("admin.html", users=users)


@bp.post("/admin/change_role/<int:user_id>", endpoint="change_role")
@login_required
def change_role(user_id):
    if current_user.role != "admin":
        flash("您没有管理员权限")
        return redirect(url_for("main.dashboard"))

    user = db.get_or_404(User, user_id)
    new_role = request.form.get("role")

    if user.id == current_user.id:
        flash("不能修改自己的角色")
        return redirect(url_for("main.admin_panel"))

    if new_role in ("user", "admin"):
        user.role = new_role
        db.session.commit()
        flash("用户角色已更新")
    else:
        flash("无效的角色值")

    return redirect(url_for("main.admin_panel"))
