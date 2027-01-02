import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from m3_helpers import publish_test

from conftest import PASSWORD, Harness
from npa_api.app import access_table

# Every route must appear here. The second value is the status Teacher B must get on
# Teacher A's resource; None means the route has no tenant-owned path resource.
NEW_TEST = {"sourceType": "self_authored", "testType": "course", "durationMinutes": 60}
GUIDE = Path(__file__).parents[1] / "npa_api/authoring/application/panxg-exam-v1-ai-guide.md"
IMPORT_JSON = GUIDE.read_text("utf-8").split("```json\n")[1].split("```")[0]

MATRIX: dict[str, tuple[Any, int | None]] = {
    "POST /api/auth/login": (None, None),
    "GET /api/health": (None, None),
    "GET /api/auth/config": (None, None),
    "POST /api/auth/google": (None, None),
    "POST /api/auth/logout": (None, None),
    "POST /api/auth/forgot": (None, None),
    "POST /api/auth/reset": (None, None),
    "GET /api/me": (None, None),
    "PATCH /api/me": ({"displayName": "Matrix"}, None),
    "POST /api/onboarding": (None, None),
    "POST /api/me/setup": ({"displayName": "Matrix", "age": 30}, None),
    "PUT /api/me/photo": (None, None),
    "GET /api/me/photo": (None, None),
    "GET /api/admin/teachers": (None, None),
    "POST /api/admin/teachers": ({"email": "matrix@test.local", "displayName": "M"}, None),
    "POST /api/admin/teachers/{id}/lock": (None, 403),
    "POST /api/admin/teachers/{id}/unlock": (None, 403),
    "POST /api/admin/teachers/{id}/approve": (None, 403),
    "GET /api/classes": (None, None),
    "POST /api/classes": ({"name": "Matrix"}, None),
    "GET /api/classes/{id}": (None, 404),
    "PATCH /api/classes/{id}": ({"name": "Hacked"}, 404),
    "POST /api/classes/{id}/archive": (None, 404),
    "DELETE /api/classes/{id}/members/{studentId}": (None, 404),
    "PATCH /api/classes/{id}/members/{studentId}/permissions": ({"permissions": ["files.manage"]}, 404),
    "GET /api/classes/{id}/teachers": (None, 404),
    "POST /api/classes/{id}/teachers": ({"email": "b@test.local"}, 404),
    "DELETE /api/classes/{id}/teachers/{teacherId}": (None, 404),
    "GET /api/classes/{id}/files/tree": (None, 404),
    "POST /api/classes/{id}/folders": ({"name": "Hacked"}, 404),
    "PATCH /api/classes/{id}/folders/{folderId}": ({"name": "Hacked"}, 404),
    "DELETE /api/classes/{id}/folders/{folderId}": (None, 404),
    "POST /api/classes/{id}/files": (None, 404),
    "GET /api/classes/{id}/files/{fileId}/url": (None, 404),
    "DELETE /api/classes/{id}/files/{fileId}": (None, 404),
    "PATCH /api/admin/classes/{id}/quota": ({"quotaBytes": 1000}, 403),
    "GET /api/classes/{id}/invites": (None, 404),
    "POST /api/classes/{id}/invites": ({"expiresInDays": 7}, 404),
    "POST /api/invites/{id}/disable": (None, 404),
    "GET /api/invites/{code}": (None, None),
    "POST /api/invites/{code}/register": (None, None),
    "POST /api/invites/{code}/join": (None, 403),
    "GET /api/consents": (None, None),
    "POST /api/consents": ({"purpose": "ai_processing", "granted": True}, None),
    "GET /api/tests": (None, None),
    "GET /api/exam-schema/v1/ai-guide.md": (None, None),
    "GET /api/exam-schema/v1/schema.json": (None, None),
    "POST /api/tests/import/validate": ({"json": "{}"}, None),
    "POST /api/tests/{id}/import": ({"json": IMPORT_JSON}, 404),
    "POST /api/tests": ({"title": "Matrix", **NEW_TEST}, None),
    "GET /api/tests/{id}": (None, 404),
    "PATCH /api/tests/{id}": ({"title": "Hacked"}, 404),
    "PUT /api/tests/{id}/structure": (
        {"sections": [{"title": "S", "ranges": [{"from": 1, "to": 2, "questionType": "tfng"}]}]},
        404,
    ),
    "GET /api/tests/{id}/readiness": (None, 404),
    "GET /api/tests/{id}/key": (None, 404),
    "PUT /api/tests/{id}/key/items": ({"items": [{"number": 1, "answers": ["A"]}]}, 404),
    "POST /api/tests/{id}/key/review": ({"items": [{"number": 1, "answers": ["A"]}]}, 404),
    "POST /api/tests/{id}/key/import": (None, 404),
    "POST /api/tests/{id}/key/scan": (None, 404),
    "POST /api/tests/{id}/key/corrections": (
        {"baseVersion": 1, "items": [{"number": 1, "answers": ["A"]}]},
        404,
    ),
    "GET /api/tests/{id}/key/history": (None, 404),
    "PUT /api/tests/{id}/pdf": (None, 404),
    "PUT /api/tests/{id}/key-source": (None, 404),
    "GET /api/tests/{id}/pdf-url": (None, 404),
    "GET /api/tests/{id}/key-source-url": (None, 404),
    "POST /api/tests/{id}/ocr": (None, 404),
    "POST /api/tests/{id}/publish": (None, 404),
    "POST /api/tests/{id}/archive": (None, 404),
    "GET /api/assignments": (None, None),
    "POST /api/assignments": (None, None),
    "GET /api/assignments/{id}": (None, 404),
    "PATCH /api/assignments/{id}": ({"maxAttempts": 2}, 404),
    "POST /api/assignments/{id}/cancel": (None, 404),
    "GET /api/assignments/{id}/stats": (None, 404),
    "GET /api/my/assignments": (None, None),
    "POST /api/my/assignments/{id}/attempts": ({"device": "desktop"}, None),
    "POST /api/attempts/{id}/claim": (None, None),
    "GET /api/attempts/{id}": (None, None),
    "GET /api/attempts/{id}/pdf-url": (None, None),
    "PUT /api/attempts/{id}/answers": ({"writerToken": "x", "items": []}, None),
    "POST /api/attempts/{id}/submit": ({"writerToken": "x"}, None),
    "GET /api/attempts/{id}/result": (None, 404),
    "GET /api/attempts/{id}/review": (None, 404),
    "PUT /api/attempts/{id}/comments/{number}": ({"text": "Hacked"}, 404),
    "DELETE /api/attempts/{id}/comments/{number}": (None, 404),
    "PUT /api/attempts/{id}/causes/{number}": ({"cause": "trap"}, 404),
    "DELETE /api/attempts/{id}/causes/{number}": (None, 404),
    "GET /api/chat/config": (None, None),
    "POST /api/chat": ({"messages": [{"role": "user", "text": "hi"}]}, None),
    "POST /api/attempts/{id}/chat": ({"messages": [{"role": "user", "text": "hi"}]}, 403),
}


@dataclass
class World:
    cookies: dict[str, str]
    teacher_b: str
    class_id: str
    invite_id: str
    code: str
    student_id: str
    teacher_id: str
    test_id: str
    assignment_id: str
    attempt_id: str = "00000000-0000-4000-8000-000000000001"

    def fill(self, url: str) -> str:
        return (
            url.replace("/api/attempts/{id}", f"/api/attempts/{self.attempt_id}")
            .replace("/api/my/assignments/{id}", f"/api/my/assignments/{self.assignment_id}")
            .replace("/api/assignments/{id}", f"/api/assignments/{self.assignment_id}")
            .replace("/api/tests/{id}", f"/api/tests/{self.test_id}")
            .replace("/api/invites/{id}", f"/api/invites/{self.invite_id}")
            .replace("/api/admin/teachers/{id}", f"/api/admin/teachers/{self.teacher_id}")
            .replace("{id}", self.class_id)
            .replace("{studentId}", self.student_id)
            .replace("{teacherId}", self.teacher_id)
            .replace("{folderId}", self.attempt_id)
            .replace("{fileId}", self.attempt_id)
            .replace("{code}", self.code)
            .replace("{number}", "1")
        )


@pytest.fixture(scope="module")
def w(h: Harness) -> World:
    h.create_user("admin@test.local", "admin")
    teacher_id = h.create_user("a@test.local", "teacher")
    h.create_user("b@test.local", "teacher")
    admin, teacher, teacher_b = h.login("admin@test.local"), h.login("a@test.local"), h.login("b@test.local")
    class_id = h.call(teacher, "POST", "/api/classes", {"name": "A"}).json["id"]
    test_id = h.call(teacher, "POST", "/api/tests", {"title": "T", **NEW_TEST}).json["id"]
    invite = h.call(teacher, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).json
    student = h.call(
        None,
        "POST",
        f"/api/invites/{invite['code']}/register",
        {
            "email": "student@test.local",
            "password": PASSWORD,
            "displayName": "S",
            "ageGroup": "18_plus",
            "consents": {"core_learning": True, "ai_processing": False},
        },
    )
    published = publish_test(h, teacher, answers={1: ["a"], 2: ["b"]})
    assignment = h.call(
        teacher,
        "POST",
        "/api/assignments",
        {
            "testId": published,
            "classId": class_id,
            "opensAt": "2026-11-22T04:00:00Z",
            "dueAt": "2026-11-23T04:00:00Z",
            "maxAttempts": 1,
            "mode": "exam",
        },
    )
    assert assignment.status == 201
    cookies = {"admin": admin, "teacher": teacher, "student": h.login("student@test.local")}
    return World(
        cookies,
        teacher_b,
        class_id,
        invite["id"],
        invite["code"],
        student.json["id"],
        str(teacher_id),
        test_id,
        assignment.json["id"],
    )


def test_covers_every_registered_route(h: Harness, w: World) -> None:
    registered = sorted(f"{method} {path}" for method, path, _ in access_table(h.app))
    assert registered == sorted(MATRIX)


def test_rejects_anonymous_on_every_protected_route(h: Harness, w: World) -> None:
    for method, path, rule in access_table(h.app):
        if rule == "public":
            continue
        key = f"{method} {path}"
        assert h.call(None, method, w.fill(path), MATRIX[key][0]).status == 401, key


def test_rejects_roles_outside_access_rule(h: Harness, w: World) -> None:
    for method, path, rule in access_table(h.app):
        if rule == "public":
            continue
        for role in ("admin", "teacher", "student"):
            if role in rule:
                continue
            key = f"{method} {path}"
            assert h.call(w.cookies[role], method, w.fill(path), MATRIX[key][0]).status == 403, (
                f"{role} {key}"
            )


def test_teacher_b_gets_nothing_on_teacher_a_resources(h: Harness, w: World) -> None:
    for key, (body, expected) in MATRIX.items():
        if expected is None:
            continue
        method, url = key.split(" ")
        res = h.call(w.teacher_b, method, w.fill(url), body)
        assert res.status == expected, key
        assert "student@test.local" not in json.dumps(res.json), key


def test_teacher_a_data_unchanged_after_attempts(h: Harness, w: World) -> None:
    detail = h.call(w.cookies["teacher"], "GET", f"/api/classes/{w.class_id}").json
    assert detail["name"] == "A"
    assert detail["status"] == "active"
    assert [m["id"] for m in detail["members"]] == [w.student_id]
    assert w.invite_id in [i["id"] for i in detail["invites"]]


def test_never_lists_teacher_a_data_for_teacher_b(h: Harness, w: World) -> None:
    for url in ("/api/classes", "/api/consents", "/api/me"):
        body = json.dumps(h.call(w.teacher_b, "GET", url).json)
        assert w.class_id not in body, url
        assert "student@test.local" not in body, url
