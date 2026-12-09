"""任务领域服务。

集中处理输入校验、排序规则、版本冲突、完成时间、创建幂等与月度汇总，
接口层只负责解析请求和返回 JSON。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date as date_type
from datetime import datetime, time as time_type, timedelta, timezone

from flask import current_app
from sqlalchemy import case, delete, func, update
from sqlalchemy.exc import IntegrityError

from extensions import db
from models import IdempotencyRecord, Task

TITLE_MAX = 120
NOTES_MAX = 2000

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
TIME_RE = re.compile(r"^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?$")
IF_MATCH_RE = re.compile(r'^(?:W/)?"?(\d+)"?$')

_TZ_FALLBACK = timezone(timedelta(hours=8), "UTC+08:00")
_tz_cache = {}


class ApiError(Exception):
    """带状态码的业务异常，接口层统一转 JSON。"""

    def __init__(self, status, code, message, fields=None, task=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or {}
        self.task = task

    def to_dict(self):
        payload = {"error": self.code, "message": self.message}
        if self.fields:
            payload["fields"] = self.fields
        if self.task is not None:
            payload["task"] = serialize_task(self.task)
        return payload


# ---------------------------------------------------------------- 时间

def business_tz():
    name = "Asia/Shanghai"
    try:
        name = current_app.config.get("BUSINESS_TZ", name)
    except RuntimeError:  # 无应用上下文时使用默认业务时区
        pass
    if name not in _tz_cache:
        try:
            from zoneinfo import ZoneInfo

            _tz_cache[name] = ZoneInfo(name)
        except Exception:
            _tz_cache[name] = _TZ_FALLBACK
    return _tz_cache[name]


def business_today():
    """业务时区下的今天，跨午夜后自然变化。"""
    return datetime.now(business_tz()).date()


def utc_now():
    """UTC 当前时间（秒级精度，便于比较与序列化）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _iso_z(value):
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(microsecond=0).isoformat() + "Z"


# ---------------------------------------------------------------- 校验

def _validate_title(raw, errors):
    if not isinstance(raw, str):
        errors["title"] = "标题必须是文本"
        return None
    title = raw.strip()
    if not title:
        errors["title"] = "标题不能为空"
    elif len(title) > TITLE_MAX:
        errors["title"] = "标题最多 %d 个字" % TITLE_MAX
    return title


def _validate_notes(raw, errors):
    if raw is None:
        return None
    if not isinstance(raw, str):
        errors["notes"] = "备注必须是文本"
        return None
    notes = raw.strip()
    if not notes:
        return None
    if len(notes) > NOTES_MAX:
        errors["notes"] = "备注最多 %d 个字" % NOTES_MAX
    return notes


def parse_date_value(raw, field="date", errors=None):
    errors = errors if errors is not None else {}
    if not isinstance(raw, str) or not DATE_RE.match(raw.strip()):
        errors[field] = "日期格式应为 YYYY-MM-DD"
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        errors[field] = "日期不存在"
        return None


def parse_month_value(raw, errors=None):
    errors = errors if errors is not None else {}
    if not isinstance(raw, str) or not MONTH_RE.match(raw.strip()):
        errors["month"] = "月份格式应为 YYYY-MM"
        return None
    try:
        year, month = (int(part) for part in raw.strip().split("-"))
        return date_type(year, month, 1)
    except ValueError:
        errors["month"] = "月份不存在"
        return None


def parse_time_value(raw, errors):
    if raw is None:
        return None
    if not isinstance(raw, str):
        errors["scheduled_time"] = "时间格式应为 HH:mm"
        return None
    text = raw.strip()
    if not text:
        return None
    match = TIME_RE.match(text)
    if not match:
        errors["scheduled_time"] = "时间格式应为 HH:mm"
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23:
        errors["scheduled_time"] = "时间不存在"
        return None
    return time_type(hour, minute)


def parse_request_id(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return str(uuid.UUID(raw.strip()))
    except (ValueError, AttributeError, TypeError):
        return None


def parse_if_match(header_value):
    if not header_value:
        return None
    match = IF_MATCH_RE.match(header_value.strip())
    if not match:
        return None
    return int(match.group(1))


# ---------------------------------------------------------------- 序列化

def serialize_task(task):
    display = task.display_title
    description = task.description or ""
    legacy_text = None
    if description and (task.is_legacy or description != display):
        # 旧任务原文：旧记录（无标题）与编辑后仍保留原描述的任务都需要可展开查看
        legacy_text = description
    return {
        "id": task.id,
        "date": task.date.isoformat() if task.date else None,
        "title": display,
        "notes": task.notes or None,
        "scheduled_time": (
            task.scheduled_time.strftime("%H:%M") if task.scheduled_time else None
        ),
        "completed": bool(task.completed),
        "completed_at": _iso_z(task.completed_at),
        "version": int(task.version or 1),
        "is_legacy": task.is_legacy,
        "legacy_text": legacy_text,
    }


# ---------------------------------------------------------------- 排序

def _pending_sort_key(task):
    has_time = task.scheduled_time is not None
    return (
        0 if has_time else 1,
        task.scheduled_time or time_type(0, 0),
        task.id or 0,
    )


def _epoch(value):
    return (value - datetime(1970, 1, 1)).total_seconds()


def _completed_sort_key(task):
    if task.completed_at is None:
        return (1, 0.0, -(task.id or 0))
    return (0, -_epoch(task.completed_at), -(task.id or 0))


def split_and_sort(tasks):
    pending = sorted([t for t in tasks if not t.completed], key=_pending_sort_key)
    completed = sorted([t for t in tasks if t.completed], key=_completed_sort_key)
    return pending, completed


# ---------------------------------------------------------------- 查询

def get_owned_task(user, task_id):
    task = db.session.get(Task, task_id)
    if task is None or task.user_id != user.id:
        raise ApiError(404, "not_found", "任务不存在")
    return task


def day_payload(user, day):
    tasks = Task.query.filter_by(user_id=user.id, date=day).all()
    pending, completed = split_and_sort(tasks)
    return {
        "today": business_today().isoformat(),
        "date": day.isoformat(),
        "counts": {
            "pending": len(pending),
            "completed": len(completed),
            "total": len(tasks),
        },
        "tasks": [serialize_task(t) for t in pending]
        + [serialize_task(t) for t in completed],
    }


def month_summary(user, first_day):
    if first_day.month == 12:
        next_first = date_type(first_day.year + 1, 1, 1)
    else:
        next_first = date_type(first_day.year, first_day.month + 1, 1)

    rows = (
        db.session.query(
            Task.date,
            func.sum(case((Task.completed.is_(True), 0), else_=1)),
            func.sum(case((Task.completed.is_(True), 1), else_=0)),
        )
        .filter(
            Task.user_id == user.id,
            Task.date >= first_day,
            Task.date < next_first,
        )
        .group_by(Task.date)
        .all()
    )

    days = {}
    total_pending = 0
    total_completed = 0
    for day, pending, completed in rows:
        pending = int(pending or 0)
        completed = int(completed or 0)
        days[day.isoformat()] = {"pending": pending, "completed": completed}
        total_pending += pending
        total_completed += completed

    return {
        "month": first_day.strftime("%Y-%m"),
        "today": business_today().isoformat(),
        "days": days,
        "totals": {"pending": total_pending, "completed": total_completed},
    }


# ---------------------------------------------------------------- 写入

def _payload_hash(kind, data):
    raw = json.dumps(
        {"kind": kind, "data": data},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _retention_hours():
    try:
        value = int(current_app.config.get("IDEMPOTENCY_RETENTION_HOURS", 48))
    except (RuntimeError, TypeError, ValueError):
        value = 48
    return max(value, 24)


def _purge_expired_records():
    now = utc_now()
    db.session.execute(
        delete(IdempotencyRecord).where(IdempotencyRecord.expires_at < now)
    )


def _replay(record, digest):
    if record.payload_hash != digest:
        raise ApiError(409, "request_conflict", "同一请求标识提交了不同内容")
    if record.status == "deleted":
        raise ApiError(410, "task_deleted", "该请求对应的任务已删除")
    task = db.session.get(Task, record.task_id) if record.task_id else None
    if task is None:
        raise ApiError(410, "task_deleted", "该请求对应的任务已删除")
    return task, False


def create_task(user, payload):
    errors = {}
    title = _validate_title(payload.get("title"), errors)
    day = parse_date_value(payload.get("date"), "date", errors)
    notes = _validate_notes(payload.get("notes"), errors)
    scheduled_time = parse_time_value(payload.get("scheduled_time"), errors)
    request_id = parse_request_id(payload.get("request_id"))
    if not request_id:
        errors["request_id"] = "缺少有效的请求标识"
    if errors:
        raise ApiError(422, "validation_error", "参数不合法", fields=errors)

    digest = _payload_hash(
        "task",
        {
            "title": title,
            "date": day.isoformat(),
            "notes": notes,
            "scheduled_time": scheduled_time.strftime("%H:%M") if scheduled_time else None,
        },
    )

    existing = IdempotencyRecord.query.filter_by(
        user_id=user.id, request_id=request_id
    ).first()
    if existing is not None:
        return _replay(existing, digest)

    _purge_expired_records()

    task = Task(
        user_id=user.id,
        date=day,
        title=title,
        description=title,
        notes=notes,
        scheduled_time=scheduled_time,
        completed=False,
        completed_at=None,
        version=1,
    )
    db.session.add(task)
    db.session.flush()

    now = utc_now()
    record = IdempotencyRecord(
        user_id=user.id,
        request_id=request_id,
        payload_hash=digest,
        task_id=task.id,
        status="created",
        created_at=now,
        expires_at=now + timedelta(hours=_retention_hours()),
    )
    db.session.add(record)
    try:
        db.session.commit()
    except IntegrityError:
        # 并发下同一请求标识重复提交：以先写入的记录为准
        db.session.rollback()
        record = IdempotencyRecord.query.filter_by(
            user_id=user.id, request_id=request_id
        ).first()
        if record is None:
            raise ApiError(503, "retry_later", "写入繁忙，请稍后重试")
        return _replay(record, digest)
    return task, True


def update_task(user, task_id, payload):
    task = get_owned_task(user, task_id)
    version = payload.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ApiError(
            422, "validation_error", "参数不合法", fields={"version": "需要正整数版本号"}
        )

    errors = {}
    updates = {}
    if "title" in payload:
        updates["title"] = _validate_title(payload.get("title"), errors)
    if "date" in payload:
        updates["date"] = parse_date_value(payload.get("date"), "date", errors)
    if "notes" in payload:
        updates["notes"] = _validate_notes(payload.get("notes"), errors)
    if "scheduled_time" in payload:
        updates["scheduled_time"] = parse_time_value(
            payload.get("scheduled_time"), errors
        )
    if errors:
        raise ApiError(422, "validation_error", "参数不合法", fields=errors)

    changed = {
        key: value
        for key, value in updates.items()
        if getattr(task, key) != value
    }
    if not changed:
        return task

    if task.version != version:
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=task
        )

    values = dict(changed)
    values["version"] = Task.version + 1
    result = db.session.execute(
        update(Task)
        .where(
            Task.id == task.id,
            Task.user_id == user.id,
            Task.version == version,
        )
        .values(**values)
    )
    if result.rowcount != 1:
        db.session.rollback()
        current = get_owned_task(user, task_id)
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=current
        )
    db.session.commit()
    return db.session.get(Task, task.id)


def set_completion(user, task_id, payload):
    target = payload.get("completed")
    if not isinstance(target, bool):
        raise ApiError(
            422,
            "validation_error",
            "参数不合法",
            fields={"completed": "需要布尔目标状态"},
        )
    version = payload.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ApiError(
            422, "validation_error", "参数不合法", fields={"version": "需要正整数版本号"}
        )

    task = get_owned_task(user, task_id)
    if task.version != version:
        # 旧版本的反向操作按冲突处理，避免覆盖其他标签页的新状态
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=task
        )
    if bool(task.completed) == target:
        # 已处于目标状态：返回当前任务，完成时间保持原值
        return task

    values = {
        "completed": target,
        "completed_at": utc_now() if target else None,
        "version": Task.version + 1,
    }
    result = db.session.execute(
        update(Task)
        .where(
            Task.id == task.id,
            Task.user_id == user.id,
            Task.version == version,
        )
        .values(**values)
    )
    if result.rowcount != 1:
        db.session.rollback()
        current = get_owned_task(user, task_id)
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=current
        )
    db.session.commit()
    return db.session.get(Task, task.id)


def delete_task(user, task_id, version):
    task = get_owned_task(user, task_id)
    if version is None:
        raise ApiError(
            422, "validation_error", "参数不合法", fields={"version": "缺少任务版本"}
        )
    if task.version != version:
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=task
        )

    db.session.execute(
        update(IdempotencyRecord)
        .where(
            IdempotencyRecord.user_id == user.id,
            IdempotencyRecord.task_id == task.id,
        )
        .values(status="deleted")
    )
    result = db.session.execute(
        delete(Task).where(
            Task.id == task.id,
            Task.user_id == user.id,
            Task.version == version,
        )
    )
    if result.rowcount != 1:
        db.session.rollback()
        current = get_owned_task(user, task_id)
        raise ApiError(
            409, "version_conflict", "任务已被其他标签页修改，请刷新后再试", task=current
        )
    db.session.commit()
