"""Every error name raised by a SQL function reaches the client as a fixed status and code."""

import pytest
from fastapi import APIRouter, Request
from fastapi.testclient import TestClient

from conftest import Harness
from npa_api.shared.api.http import GuardedRoute, access
from npa_api.shared.domain.errors import DomainError
from npa_api.shared.infrastructure.db import domain_errors

router = APIRouter(route_class=GuardedRoute)


@router.get("/api/test-raise/{name}")
@access("public")
def raise_in_sql(name: str, request: Request) -> None:
    with request.app.state.test_pool.connection() as conn, domain_errors():
        conn.execute("select set_config('test.name', %s, true)", (name,))
        conn.execute("do $$ begin raise exception '%', current_setting('test.name'); end $$")



@router.get("/api/test-domain/{code}")
@access("public")
def raise_in_python(code: str) -> None:
    raise DomainError(code)


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("invite_invalid", 404, "not_found"),
        ("email_taken", 409, "email_taken"),
        ("other_teacher", 409, "other_teacher"),
        ("not_found", 404, "not_found"),
        ("not_open", 409, "not_open"),
        ("closed", 409, "not_open"),
        ("no_attempts_left", 409, "no_attempts_left"),
        ("removed_from_class", 403, "removed_from_class"),
        ("test_archived", 409, "test_archived"),
        ("attempt_closed", 409, "attempt_closed"),
        ("invalid_items", 400, "invalid_input"),
        ("ticket_invalid", 400, "ticket_invalid"),
        ("invalid_input", 400, "invalid_input"),
        ("class_archived", 409, "class_archived"),
        ("test_not_published", 409, "test_not_published"),
        ("no_students", 400, "no_students"),
        ("invalid_student", 400, "invalid_student"),
        ("invalid_release", 409, "invalid_release"),
        ("assignment_cancelled", 409, "assignment_cancelled"),
        ("assignment_started", 409, "assignment_started"),
        ("stale_device", 409, "stale_device"),
        ("storage_unavailable", 503, "storage_unavailable"),
        ("attempt_not_final", 409, "attempt_not_final"),
        ("question_correct", 409, "question_correct"),
        ("test_locked", 409, "test_locked"),
        ("file_too_large", 413, "file_too_large"),
        ("not_pdf", 422, "not_pdf"),
        ("encrypted_pdf", 422, "encrypted_pdf"),
        ("corrupt_pdf", 422, "corrupt_pdf"),
        ("corrupt_docx", 422, "corrupt_docx"),
        ("docx_too_large", 422, "docx_too_large"),
        ("key_no_answers", 422, "key_no_answers"),
        ("too_many_pages", 422, "too_many_pages"),
        ("corrupt_image", 422, "corrupt_image"),
        ("key_source_changed", 409, "key_source_changed"),
        ("key_source_missing", 409, "key_source_missing"),
        ("key_no_text_layer", 409, "key_no_text_layer"),
        ("key_has_text_layer", 409, "key_has_text_layer"),
        ("ocr_in_progress", 409, "ocr_in_progress"),
        ("key_changed", 409, "key_changed"),
        ("key_unchanged", 409, "key_unchanged"),
        ("answer_not_option", 409, "answer_not_option"),
        ("ocr_not_retryable", 409, "ocr_not_retryable"),
        ("import_invalid", 400, "import_invalid"),
        ("not_manual", 409, "not_manual"),
        ("too_many_questions", 409, "too_many_questions"),
        ("invalid_credentials", 401, "invalid_credentials"),
        ("invalid_google_token", 401, "invalid_google_token"),
        ("google_unavailable", 503, "google_unavailable"),
        ("teacher_pending", 403, "teacher_pending"),
        ("invalid_token", 400, "invalid_token"),
        ("invite_required", 400, "invite_required"),
        ("age_restricted", 403, "age_restricted"),
        ("consent_required", 400, "consent_required"),
        ("signup_invite_invalid", 404, "invite_invalid"),
        ("setup_incomplete", 400, "setup_incomplete"),
        ("not_pending", 409, "not_pending"),
        ("invalid_chat", 422, "invalid_chat"),
        ("ai_consent_required", 403, "ai_consent_required"),
        ("exam_in_progress", 409, "exam_in_progress"),
        ("exam_locked", 403, "exam_locked"),
        ("system_folder_readonly", 403, "system_folder_readonly"),
        ("folder_depth_exceeded", 422, "folder_depth_exceeded"),
        ("unsupported_file_type", 415, "unsupported_file_type"),
        ("class_quota_exceeded", 413, "class_quota_exceeded"),
        ("chat_unavailable", 503, "chat_unavailable"),
        ("review_chat_off", 503, "review_chat_off"),
        ("result_not_released", 409, "result_not_released"),
        ("reply_withheld", 502, "reply_withheld"),
        ("rate_limited", 429, "rate_limited"),
        ("quota_exceeded", 429, "quota_exceeded"),
        ("provider_error", 502, "provider_error"),
        ("bad_reply", 502, "bad_reply"),
        # Internal faults: never named to the client.
        ("not_allowed", 500, "internal_error"),
        ("already_final", 500, "internal_error"),
        ("invalid_status", 500, "internal_error"),
        ("invalid_state", 500, "internal_error"),
        ("attempt_open", 500, "internal_error"),
        ("stale_key", 500, "internal_error"),
        ("audit_log is append-only", 500, "internal_error"),
    ],
)
def test_domain_error_has_one_status_and_code(
    h: Harness, monkeypatch: pytest.MonkeyPatch, name: str, status: int, code: str
) -> None:
    monkeypatch.setattr(h.app.router, "routes", [*h.app.router.routes, *router.routes])
    monkeypatch.setattr(h.app.state, "test_pool", h.db.app_pool, raising=False)
    client = TestClient(h.app, raise_server_exceptions=False)
    for source in ("test-raise", "test-domain"):
        res = client.get(f"/api/{source}/{name}")
        assert (res.status_code, res.json()) == (status, {"error": code}), source
