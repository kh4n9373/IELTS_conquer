"""TDD tests for exam-only open attempt lock and best-effort Redis event publishing in npa_api (#383)."""

from datetime import timedelta
from typing import Any
from uuid import UUID

from conftest import Harness
from npa_api.app import build_app
from npa_api.delivery.domain.attempt import grace_cutoff
from npa_api.delivery.infrastructure.attempts import has_open_attempt, has_open_exam_attempt
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.db import with_identity
from npa_api.shared.infrastructure.events import CONTROL_CHANNEL, RedisEventPublisher


def _make_published_test(h: Harness, teacher_cookie: str) -> str:
    test_id: str = h.call(
        teacher_cookie,
        "POST",
        "/api/tests",
        {
            "title": "Exam Lock Test",
            "sourceType": "self_authored",
            "testType": "course",
            "durationMinutes": 30,
            "authoring": "manual",
        },
    ).json["id"]
    s_res = h.call(
        teacher_cookie,
        "PUT",
        f"/api/tests/{test_id}/structure",
        {
            "sections": [
                {
                    "title": "P1",
                    "body": "Passage text.",
                    "questions": [
                        {
                            "number": 1,
                            "questionType": "multiple_choice",
                            "prompt": "Q1",
                            "options": ["Opt A", "Opt B"],
                        }
                    ],
                }
            ]
        },
    )
    assert s_res.status == 200, s_res.json
    items = [{"number": 1, "answers": ["A"]}]
    k_res = h.call(teacher_cookie, "PUT", f"/api/tests/{test_id}/key/items", {"items": items})
    assert k_res.status == 200, k_res.json
    assert h.call(teacher_cookie, "POST", f"/api/tests/{test_id}/key/review", {"items": items}).status == 200
    p_res = h.call(teacher_cookie, "POST", f"/api/tests/{test_id}/publish")
    assert p_res.status == 200, p_res.json
    return test_id


def _assign_and_enroll(
    h: Harness, teacher_cookie: str, student_cookie: str, test_id: str, mode: str
) -> tuple[str, str]:
    cls_id: str = h.call(teacher_cookie, "POST", "/api/classes", {"name": f"Class {mode}"}).json["id"]
    code: str = h.call(teacher_cookie, "POST", f"/api/classes/{cls_id}/invites", {"expiresInDays": 7}).json[
        "code"
    ]
    h.call(student_cookie, "POST", f"/api/invites/{code}/join")
    opens = (h.now - timedelta(minutes=5)).isoformat()
    due = (h.now + timedelta(days=1)).isoformat()
    asg_res = h.call(
        teacher_cookie,
        "POST",
        "/api/assignments",
        {
            "classId": cls_id,
            "testId": test_id,
            "mode": mode,
            "opensAt": opens,
            "dueAt": due,
            "maxAttempts": 2,
        },
    )
    assert asg_res.status == 201, asg_res.json
    return cls_id, str(asg_res.json["id"])


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, channel: str, payload: dict[str, Any]) -> None:
        self.events.append((channel, payload))


def test_has_open_exam_attempt_locks_exam_with_grace_but_not_practice(h: Harness) -> None:
    t_id = h.create_user("lock-t@test.local", "teacher")
    s_exam = h.create_user("lock-se@test.local", "student", t_id)
    s_prac = h.create_user("lock-sp@test.local", "student", t_id)
    tc = h.login("lock-t@test.local")
    se_cookie = h.login("lock-se@test.local")
    sp_cookie = h.login("lock-sp@test.local")
    test_id = _make_published_test(h, tc)

    _, exam_asg = _assign_and_enroll(h, tc, se_cookie, test_id, "exam")
    _, prac_asg = _assign_and_enroll(h, tc, sp_cookie, test_id, "practice")

    r_exam = h.call(se_cookie, "POST", f"/api/my/assignments/{exam_asg}/attempts", {"device": "desktop"})
    r_prac = h.call(sp_cookie, "POST", f"/api/my/assignments/{prac_asg}/attempts", {"device": "desktop"})
    assert r_exam.status == 200 and r_prac.status == 200

    exam_ident = Identity(s_exam, "student", t_id)
    prac_ident = Identity(s_prac, "student", t_id)

    with with_identity(h.db.app_pool, exam_ident) as tx:
        assert has_open_exam_attempt(tx, grace_cutoff(h.now)) is True
        # Within 30s grace after 30min deadline
        assert has_open_exam_attempt(tx, grace_cutoff(h.now + timedelta(minutes=30, seconds=29))) is True
        # Past 30s grace
        assert has_open_exam_attempt(tx, grace_cutoff(h.now + timedelta(minutes=30, seconds=31))) is False

    with with_identity(h.db.app_pool, prac_ident) as tx:
        # Practice is NOT locked by has_open_exam_attempt
        assert has_open_exam_attempt(tx, grace_cutoff(h.now)) is False
        # Existing tutoring helper without mode still sees practice
        assert has_open_attempt(tx, grace_cutoff(h.now)) is True


def test_api_publishes_exam_started_member_removed_and_class_archived(h: Harness) -> None:
    pub = RecordingPublisher()
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="https://panxg.test",
        secure_cookies=False,
        now=lambda: h.now,
        events=pub,
    )
    from fastapi.testclient import TestClient

    client = TestClient(app)

    t_id = h.create_user("ev-t@test.local", "teacher")
    co_id = h.create_user("ev-co@test.local", "teacher")
    s_id = h.create_user("ev-s@test.local", "student", t_id)
    tc = h.login("ev-t@test.local")
    sc = h.login("ev-s@test.local")

    def call(cookie: str, method: str, path: str, body: Any = None) -> Any:
        return client.request(method, path, headers={"cookie": cookie}, json=body)

    test_id = _make_published_test(h, tc)
    cls_id, exam_asg = _assign_and_enroll(h, tc, sc, test_id, "exam")
    _, prac_asg = _assign_and_enroll(h, tc, sc, test_id, "practice")

    # Practice start must NOT emit exam_started
    res_p = call(sc, "POST", f"/api/my/assignments/{prac_asg}/attempts", {"device": "desktop"})
    assert res_p.status_code == 200
    assert [e for _, e in pub.events if e["type"] == "exam_started"] == []

    # Exam start MUST emit exam_started
    res_e = call(sc, "POST", f"/api/my/assignments/{exam_asg}/attempts", {"device": "desktop"})
    assert res_e.status_code == 200
    attempt_id = res_e.json()["attemptId"]
    assert (
        CONTROL_CHANNEL,
        {"type": "exam_started", "user_id": str(s_id), "attempt_id": attempt_id},
    ) in pub.events

    # Add & remove co-teacher -> member_removed
    add_res = call(tc, "POST", f"/api/classes/{cls_id}/teachers", {"email": "ev-co@test.local"})
    assert add_res.status_code == 201
    assert call(tc, "DELETE", f"/api/classes/{cls_id}/teachers/{co_id}").status_code == 204
    assert (
        CONTROL_CHANNEL,
        {"type": "member_removed", "class_id": cls_id, "user_id": str(co_id)},
    ) in pub.events

    # Remove student -> member_removed
    assert call(tc, "DELETE", f"/api/classes/{cls_id}/members/{s_id}").status_code == 204
    assert (
        CONTROL_CHANNEL,
        {"type": "member_removed", "class_id": cls_id, "user_id": str(s_id)},
    ) in pub.events

    # Archive class -> class_archived
    assert call(tc, "POST", f"/api/classes/{cls_id}/archive").status_code == 204
    assert (
        CONTROL_CHANNEL,
        {"type": "class_archived", "class_id": cls_id},
    ) in pub.events


def test_redis_event_publisher_swallows_errors_when_redis_is_unreachable(h: Harness) -> None:
    # Point at an unreachable port — must never raise into exam or classroom requests
    pub = RedisEventPublisher("redis://127.0.0.1:1/0")
    pub.publish(CONTROL_CHANNEL, {"type": "exam_started", "user_id": str(UUID(int=1)), "attempt_id": "x"})
    # Unset URL is also a safe no-op
    RedisEventPublisher(None).publish(CONTROL_CHANNEL, {"type": "class_archived", "class_id": "x"})
    RedisEventPublisher("").publish(CONTROL_CHANNEL, {"type": "class_archived", "class_id": "x"})
