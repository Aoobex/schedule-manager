"""数据模型。

沿用 User、Task、RecurringTask 三张表；Task 在旧结构上追加
title / notes / scheduled_time / completed_at / version 五个字段，
description 保留旧任务原文并兼容旧表单写入。
"""

from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


def utc_now_naive():
    """UTC 时间（去掉 tzinfo 的朴素时间，便于 SQLite 存储与比较）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "user"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default="user")

    tasks = db.relationship(
        "Task", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    recurring_tasks = db.relationship(
        "RecurringTask", backref="user", lazy=True, cascade="all, delete-orphan"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.role == "admin"

    def __repr__(self):
        return "<User %s>" % self.username


class Task(db.Model):
    __tablename__ = "task"
    __table_args__ = (
        db.Index("ix_task_user_date_completed", "user_id", "date", "completed"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    # 计划日期（业务时区下的日期，不含时间）
    date = db.Column(db.Date, nullable=False)
    # 旧任务原文，保留全量；新建任务写入与标题相同的值
    description = db.Column(db.Text, nullable=False, default="")
    # 新字段
    title = db.Column(db.String(120), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    scheduled_time = db.Column(db.Time, nullable=True)
    completed = db.Column(db.Boolean, nullable=False, default=False)
    # UTC 时间戳，仅第一次完成时写入
    completed_at = db.Column(db.DateTime, nullable=True)
    version = db.Column(db.Integer, nullable=False, default=1)

    @property
    def display_title(self):
        title = (self.title or "").strip()
        if title:
            return title
        return (self.description or "").strip()

    @property
    def is_legacy(self):
        return not (self.title or "").strip()

    def __repr__(self):
        return "<Task %s %s>" % (self.id, self.date)


class RecurringTask(db.Model):
    __tablename__ = "recurring_task"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    type = db.Column(db.String(20), nullable=False)  # daily / weekly / monthly
    description = db.Column(db.Text, nullable=False)
    last_completed = db.Column(db.Date, nullable=True)


class IdempotencyRecord(db.Model):
    """创建幂等记录：同一账号同一请求标识只产生一条任务。

    任务删除后记录保留（status=deleted），迟到的重试返回 410，避免已删任务复活。
    """

    __tablename__ = "task_request"
    __table_args__ = (
        db.UniqueConstraint("user_id", "request_id", name="uq_task_request_user_req"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    request_id = db.Column(db.String(64), nullable=False)
    payload_hash = db.Column(db.String(64), nullable=False)
    task_id = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(16), nullable=False, default="created")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    expires_at = db.Column(db.DateTime, nullable=False)
