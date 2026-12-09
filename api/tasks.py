"""任务接口。

GET    /api/tasks?date=YYYY-MM-DD        按日读取
GET    /api/tasks/summary?month=YYYY-MM  按月汇总
POST   /api/tasks                        新建（request_id 幂等）
PATCH  /api/tasks/<id>                   编辑（version 并发保护）
PUT    /api/tasks/<id>/completion        完成 / 恢复
DELETE /api/tasks/<id>                   删除（If-Match 版本）
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from services import tasks as service
from services.tasks import ApiError

bp = Blueprint("tasks_api", __name__)


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(
            422,
            "validation_error",
            "请求体需要 JSON 对象",
            fields={"body": "请使用 application/json 提交"},
        )
    return data


@bp.get("/api/tasks")
@login_required
def list_tasks():
    errors = {}
    raw = request.args.get("date")
    if raw:
        day = service.parse_date_value(raw, "date", errors)
        if errors:
            raise ApiError(422, "validation_error", "参数不合法", fields=errors)
    else:
        day = service.business_today()
    return _no_store(jsonify(service.day_payload(current_user, day)))


@bp.get("/api/tasks/summary")
@login_required
def tasks_summary():
    errors = {}
    raw = request.args.get("month")
    if not raw:
        errors["month"] = "需要 month 参数"
        raise ApiError(422, "validation_error", "参数不合法", fields=errors)
    first_day = service.parse_month_value(raw, errors)
    if errors:
        raise ApiError(422, "validation_error", "参数不合法", fields=errors)
    return _no_store(jsonify(service.month_summary(current_user, first_day)))


@bp.post("/api/tasks")
@login_required
def create_task():
    payload = _json_body()
    task, created = service.create_task(current_user, payload)
    body = {"task": service.serialize_task(task)}
    status = 201 if created else 200
    response = jsonify(body)
    if created:
        response.headers["Location"] = "/api/tasks/%d" % task.id
    return _no_store(response), status


@bp.patch("/api/tasks/<int:task_id>")
@login_required
def patch_task(task_id):
    payload = _json_body()
    task = service.update_task(current_user, task_id, payload)
    return _no_store(jsonify({"task": service.serialize_task(task)}))


@bp.put("/api/tasks/<int:task_id>/completion")
@login_required
def put_completion(task_id):
    payload = _json_body()
    task = service.set_completion(current_user, task_id, payload)
    return _no_store(jsonify({"task": service.serialize_task(task)}))


@bp.delete("/api/tasks/<int:task_id>")
@login_required
def delete_task(task_id):
    version = service.parse_if_match(request.headers.get("If-Match"))
    if version is None:
        payload = request.get_json(silent=True) or {}
        if isinstance(payload, dict) and isinstance(payload.get("version"), int):
            version = payload["version"]
    service.delete_task(current_user, task_id, version)
    return _no_store(jsonify({})), 204
