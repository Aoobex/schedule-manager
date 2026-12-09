"""单元测试：日期、排序、序列化、完成时间、月度汇总边界。"""

from datetime import date, datetime, time

import pytest

from extensions import db
from models import Task
from services import tasks as service


def test_business_today_is_shanghai_date(app):
    with app.app_context():
        today = service.business_today()
        assert today == datetime.now(service.business_tz()).date()


@pytest.mark.parametrize(
    "raw,valid",
    [
        ("2024-02-29", True),
        ("2023-02-29", False),
        ("2026-12-09", True),
        ("2026-13-01", False),
        ("2026-12-9", False),
        ("2026/12/09", False),
        ("", False),
    ],
)
def test_parse_date(app, raw, valid):
    with app.app_context():
        errors = {}
        parsed = service.parse_date_value(raw, "date", errors)
        assert (parsed is not None) is valid
        if not valid:
            assert "date" in errors
        else:
            assert parsed.year == int(raw[0:4])


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("09:30", time(9, 30)),
        ("9:30", time(9, 30)),
        ("23:59:59", time(23, 59)),
        ("24:00", None),
        ("9:5", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_time(app, raw, expected):
    with app.app_context():
        errors = {}
        assert service.parse_time_value(raw, errors) == expected
        if expected is None and raw not in (None, ""):
            assert "scheduled_time" in errors


def test_sort_pending_then_completed(app):
    with app.app_context():
        uid = _seed_user(app)
        morning = Task(
            user_id=uid, date=date(2026, 12, 9), title="早会", description="早会",
            scheduled_time=time(9, 0), completed=False, version=1,
        )
        evening = Task(
            user_id=uid, date=date(2026, 12, 9), title="复盘", description="复盘",
            scheduled_time=time(20, 0), completed=False, version=1,
        )
        no_time = Task(
            user_id=uid, date=date(2026, 12, 9), title="随手记", description="随手记",
            scheduled_time=None, completed=False, version=1,
        )
        done = Task(
            user_id=uid, date=date(2026, 12, 9), title="打电话", description="打电话",
            completed=True, completed_at=datetime(2026, 12, 9, 3, 0), version=2,
        )
        db.session.add_all([evening, morning, done, no_time])
        db.session.commit()

        payload = service.day_payload(_get_user(uid), date(2026, 12, 9))
        titles = [task["title"] for task in payload["tasks"]]
        assert titles == ["早会", "复盘", "随手记", "打电话"]
        assert payload["counts"] == {"pending": 3, "completed": 1, "total": 4}


def test_completed_sorting_by_completed_at_desc(app):
    with app.app_context():
        uid = _seed_user(app)
        base = date(2026, 12, 9)
        db.session.add_all(
            [
                Task(user_id=uid, date=base, title="A", description="A", completed=True,
                     completed_at=datetime(2026, 12, 9, 1, 0), version=2),
                Task(user_id=uid, date=base, title="B", description="B", completed=True,
                     completed_at=datetime(2026, 12, 9, 5, 0), version=2),
                Task(user_id=uid, date=base, title="C", description="C", completed=True,
                     completed_at=None, version=2),
            ]
        )
        db.session.commit()

        payload = service.day_payload(_get_user(uid), base)
        assert [t["title"] for t in payload["tasks"]] == ["B", "A", "C"]
        assert payload["tasks"][-1]["completed_at"] is None


def test_legacy_task_serialization(app):
    with app.app_context():
        uid = _seed_user(app)
        long_text = "旧任务" * 80
        legacy = Task(
            user_id=uid, date=date(2026, 12, 9), description=long_text,
            completed=False, version=1,
        )
        db.session.add(legacy)
        db.session.commit()

        card = service.serialize_task(legacy)
        assert card["is_legacy"] is True
        assert card["title"] == long_text
        assert card["legacy_text"] == long_text
        assert card["version"] == 1
        assert card["completed"] is False


def test_title_and_notes_limits(app):
    with app.app_context():
        errors = {}
        service._validate_title("", errors)
        assert "标题不能为空" in errors["title"]

        errors = {}
        service._validate_title("字" * 121, errors)
        assert "120" in errors["title"]

        errors = {}
        assert service._validate_title("字" * 120, errors) == "字" * 120
        assert not errors

        errors = {}
        service._validate_notes("备" * 2001, errors)
        assert "2000" in errors["notes"]

        errors = {}
        assert service._validate_notes("   ", errors) is None


def test_month_summary_half_open_interval(app):
    with app.app_context():
        uid = _seed_user(app)
        db.session.add_all(
            [
                Task(user_id=uid, date=date(2026, 12, 1), title="月初", description="月初",
                     completed=False, version=1),
                Task(user_id=uid, date=date(2026, 12, 31), title="月末", description="月末",
                     completed=True, completed_at=datetime(2026, 12, 31, 8, 0), version=2),
                Task(user_id=uid, date=date(2027, 1, 1), title="下月", description="下月",
                     completed=False, version=1),
            ]
        )
        db.session.commit()

        summary = service.month_summary(_get_user(uid), date(2026, 12, 1))
        assert summary["month"] == "2026-12"
        assert summary["days"]["2026-12-01"] == {"pending": 1, "completed": 0}
        assert summary["days"]["2026-12-31"] == {"pending": 0, "completed": 1}
        assert "2027-01-01" not in summary["days"]
        assert summary["totals"] == {"pending": 1, "completed": 1}


def test_leap_day_month_summary(app):
    with app.app_context():
        uid = _seed_user(app)
        db.session.add(
            Task(user_id=uid, date=date(2024, 2, 29), title="闰日", description="闰日",
                 completed=False, version=1)
        )
        db.session.commit()
        summary = service.month_summary(_get_user(uid), date(2024, 2, 1))
        assert summary["days"]["2024-02-29"]["pending"] == 1


def _seed_user(app):
    from models import User

    user = User(username="unit-user-%s" % id(app))
    user.set_password("pw")
    db.session.add(user)
    db.session.commit()
    return user.id


def _get_user(uid):
    from models import User

    return db.session.get(User, uid)
