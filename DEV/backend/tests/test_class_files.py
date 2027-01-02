"""Class Files library: 3-level folders, magic-byte upload, quota, presigned GET, exam lock, RLS (#382)."""

import io
import shutil
import zipfile
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fakes import make_docx, make_pdf
from m3_helpers import make_class_with_students, publish_test
from PIL import Image

from conftest import Harness, Result
from npa_api import testing
from npa_api.classroom.domain import files as files_domain
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure import db as database
from npa_api.shared.infrastructure.db import with_identity
from npa_api.shared.infrastructure.storage import DOCX_TYPE, S3FileStore
from npa_api.testing import create_test_db

TWO_GB = 2 * 1024 * 1024 * 1024


def _make_image(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (220, 40, 40)).save(buf, format=fmt)
    return buf.getvalue()


def _make_mp3_id3() -> bytes:
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 64


def _make_mp3_frame_sync() -> bytes:
    # MPEG1 Layer III, 128 kbps, 44.1 kHz frame sync header.
    return b"\xff\xfb\x90\x64" + b"\x00" * 64


def _upload(
    h: Harness,
    cookie: str,
    class_id: str,
    filename: str,
    content: bytes,
    *,
    content_type: str = "application/octet-stream",
    folder_id: str | None = None,
) -> Result:
    h.client.cookies.clear()
    data = {"folderId": folder_id} if folder_id is not None else {}
    res = h.client.post(
        f"/api/classes/{class_id}/files",
        headers={"cookie": cookie},
        data=data,
        files={"file": (filename, content, content_type)},
    )
    try:
        payload = res.json() if res.content else None
    except ValueError:
        payload = res.text
    return Result(res.status_code, payload, res.headers)


def _grant_files_manage(h: Harness, owner_cookie: str, class_id: str, student_id: str) -> None:
    res = h.call(
        owner_cookie,
        "PATCH",
        f"/api/classes/{class_id}/members/{student_id}/permissions",
        {"permissions": ["files.manage"]},
    )
    assert res.status == 200, (res.status, res.json)


# AC 1 & AC 2: Migration backfill, 3-level folder nesting vs depth 4, and read-only `File từ Chat`.


def test_migration_0025_backfills_quota_and_chat_files_system_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pre = tmp_path / "pre_0025"
    pre.mkdir()
    for path in sorted(database.MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0025_":
            shutil.copy2(path, pre / path.name)

    monkeypatch.setattr(database, "MIGRATIONS_DIR", pre)
    testing.destroy_test_template()
    tdb = create_test_db()
    try:
        owner_id = tdb.insert_user("cf0-owner@test.local", "teacher")
        with tdb.owner_pool.connection() as conn:
            row = conn.execute(
                "insert into classes (teacher_id, name) values (%s, 'Pre-0025') returning id",
                (owner_id,),
            ).fetchone()
            assert row is not None
            class_id = row["id"]

        monkeypatch.setattr(database, "MIGRATIONS_DIR", Path(database.__file__).parents[2] / "migrations")
        database.migrate(tdb.url)

        with tdb.owner_pool.connection() as conn:
            cls = conn.execute(
                "select storage_quota_bytes from classes where id = %s", (class_id,)
            ).fetchone()
            folder = conn.execute(
                "select name, depth, is_system, system_key from class_folders where class_id = %s",
                (class_id,),
            ).fetchone()
        assert cls == {"storage_quota_bytes": TWO_GB}
        assert folder == {
            "name": "File từ Chat",
            "depth": 1,
            "is_system": True,
            "system_key": "chat_files",
        }
    finally:
        tdb.destroy()
        testing.destroy_test_template()


def test_folder_nesting_up_to_depth_3_and_rejects_depth_4(h: Harness) -> None:
    h.create_user("cf1-owner@test.local", "teacher")
    h.create_user("cf1-co@test.local", "teacher")
    owner = h.login("cf1-owner@test.local")
    co = h.login("cf1-co@test.local")

    class_id, [s_mgr, s_plain] = make_class_with_students(h, owner, 2)
    assert (
        h.call(owner, "POST", f"/api/classes/{class_id}/teachers", {"email": "cf1-co@test.local"}).status
        == 201
    )
    _grant_files_manage(h, owner, class_id, str(s_mgr.id))

    # Tree initially contains the auto-provisioned read-only `File từ Chat` folder and 2 GB quota.
    tree = h.call(owner, "GET", f"/api/classes/{class_id}/files/tree")
    assert tree.status == 200
    assert tree.json["usedBytes"] == 0
    assert tree.json["quotaBytes"] == TWO_GB
    assert len(tree.json["folders"]) == 1
    assert tree.json["folders"][0]["name"] == "File từ Chat"
    assert tree.json["folders"][0]["isSystem"] is True
    assert tree.json["folders"][0]["systemKey"] == "chat_files"

    # Depth 1 (owner) -> Depth 2 (co_teacher) -> Depth 3 (student with files.manage).
    f1 = h.call(owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Reading"})
    assert f1.status == 201
    assert f1.json["depth"] == 1

    f2 = h.call(
        co, "POST", f"/api/classes/{class_id}/folders", {"name": "Passage 1", "parentId": f1.json["id"]}
    )
    assert f2.status == 201
    assert f2.json["depth"] == 2

    f3 = h.call(
        s_mgr.cookie,
        "POST",
        f"/api/classes/{class_id}/folders",
        {"name": "Handouts", "parentId": f2.json["id"]},
    )
    assert f3.status == 201
    assert f3.json["depth"] == 3

    # Depth 4 is rejected with 400/422.
    f4 = h.call(
        owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Too Deep", "parentId": f3.json["id"]}
    )
    assert f4.status in (400, 422)

    # Rename works for authorized users; plain student gets 403.
    renamed = h.call(
        s_mgr.cookie, "PATCH", f"/api/classes/{class_id}/folders/{f3.json['id']}", {"name": "Notes"}
    )
    assert renamed.status == 200
    assert renamed.json["name"] == "Notes"

    assert (
        h.call(s_plain.cookie, "POST", f"/api/classes/{class_id}/folders", {"name": "Nope"}).status == 403
    )
    assert (
        h.call(
            s_plain.cookie, "PATCH", f"/api/classes/{class_id}/folders/{f1.json['id']}", {"name": "Nope"}
        ).status
        == 403
    )
    assert (
        h.call(s_plain.cookie, "DELETE", f"/api/classes/{class_id}/folders/{f1.json['id']}").status == 403
    )


def test_chat_files_system_folder_is_read_only_even_for_owner(h: Harness) -> None:
    h.create_user("cf2-owner@test.local", "teacher")
    owner = h.login("cf2-owner@test.local")
    class_id, [s_mgr] = make_class_with_students(h, owner, 1)
    _grant_files_manage(h, owner, class_id, str(s_mgr.id))

    tree = h.call(owner, "GET", f"/api/classes/{class_id}/files/tree").json
    chat_folder_id = next(f["id"] for f in tree["folders"] if f["systemKey"] == "chat_files")

    for cookie in (owner, s_mgr.cookie):
        assert (
            h.call(
                cookie, "PATCH", f"/api/classes/{class_id}/folders/{chat_folder_id}", {"name": "Renamed"}
            ).status
            in (400, 403)
        )
        assert (
            h.call(cookie, "DELETE", f"/api/classes/{class_id}/folders/{chat_folder_id}").status
            in (400, 403)
        )
        assert (
            h.call(
                cookie,
                "POST",
                f"/api/classes/{class_id}/folders",
                {"name": "Sub", "parentId": chat_folder_id},
            ).status
            in (400, 403)
        )


    # Uploading directly into `File từ Chat` is also rejected (403/400) and stores nothing.
    before_keys = set(h.store.objects)
    up = _upload(h, owner, class_id, "notes.pdf", make_pdf(1), folder_id=chat_folder_id)
    assert up.status in (400, 403)
    assert set(h.store.objects) == before_keys

    # A file with source='chat' (from chat flow) cannot be deleted via the Library API.
    owner_id = h.owner_rows("select id from users where email = 'cf2-owner@test.local'")[0]["id"]
    [chat_file] = h.owner_rows(
        """insert into class_files
             (class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key, source)
           values (%s, %s, %s, 'from-chat.pdf', 'application/pdf', 123, %s, 'chat')
           returning id""",
        (class_id, chat_folder_id, owner_id, f"classes/{class_id}/chat-sample.pdf"),
    )
    assert (
        h.call(owner, "DELETE", f"/api/classes/{class_id}/files/{chat_file['id']}").status in (400, 403)
    )


# AC 3: Upload all 6 valid file types -> stored under classes/{class_id}/..., metadata + usedBytes updated.


def test_upload_all_supported_file_types_updates_storage_and_used_bytes(h: Harness) -> None:
    h.create_user("cf3-owner@test.local", "teacher")
    owner = h.login("cf3-owner@test.local")
    class_id, [s_mgr, s_plain] = make_class_with_students(h, owner, 2)
    _grant_files_manage(h, owner, class_id, str(s_mgr.id))

    folder_id = h.call(owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Media"}).json["id"]

    samples = [
        ("reading.pdf", make_pdf(1), "application/pdf"),
        ("vocab.docx", make_docx("1. apple"), DOCX_TYPE),
        ("chart.png", _make_image("PNG"), "image/png"),
        ("photo.jpg", _make_image("JPEG"), "image/jpeg"),
        ("diagram.webp", _make_image("WEBP"), "image/webp"),
        ("track1.mp3", _make_mp3_id3(), "audio/mpeg"),
        ("track2.mp3", _make_mp3_frame_sync(), "audio/mpeg"),
    ]

    expected_used = 0
    for idx, (name, raw, expected_mime) in enumerate(samples):
        actor = s_mgr.cookie if idx % 2 else owner
        res = _upload(h, actor, class_id, name, raw, folder_id=folder_id)
        assert res.status == 201, (name, res.status, res.json)
        assert res.json["mimeType"] == expected_mime
        assert res.json["sizeBytes"] == len(raw)
        assert res.json["folderId"] == folder_id
        expected_used += len(raw)
        assert res.json["usedBytes"] == expected_used

        [row] = h.owner_rows("select storage_key from class_files where id = %s", (res.json["id"],))
        key = row["storage_key"]
        assert key.startswith(f"classes/{class_id}/")
        assert h.store.objects[key] == raw

    tree = h.call(s_plain.cookie, "GET", f"/api/classes/{class_id}/files/tree")
    assert tree.status == 200
    assert tree.json["usedBytes"] == expected_used
    assert len(tree.json["files"]) == len(samples)

    # Student without files.manage cannot upload.
    assert _upload(h, s_plain.cookie, class_id, "denied.pdf", make_pdf(1)).status == 403


# AC 4: Disguised malicious files rejected by magic bytes without touching MinIO.


def test_disguised_malicious_files_rejected_and_not_stored(h: Harness) -> None:
    h.create_user("cf4-owner@test.local", "teacher")
    owner = h.login("cf4-owner@test.local")
    class_id, _ = make_class_with_students(h, owner, 0)

    plain_zip = io.BytesIO()
    with zipfile.ZipFile(plain_zip, "w") as z:
        z.writestr("evil.txt", "not a docx")

    disguised = [
        ("fake.png", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/png"),
        ("fake.pdf", b"<!DOCTYPE html><html><script>alert(1)</script></html>", "application/pdf"),
        ("fake.jpg", b"console.log('xss');", "image/jpeg"),
        ("fake.mp3", b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64, "audio/mpeg"),
        ("fake.docx", plain_zip.getvalue(), DOCX_TYPE),
        ("empty.pdf", b"", "application/pdf"),
    ]

    before_keys = set(h.store.objects)
    for name, payload, claimed_ct in disguised:
        res = _upload(h, owner, class_id, name, payload, content_type=claimed_ct)
        assert res.status in (400, 415), (name, res.status, res.json)
    assert set(h.store.objects) == before_keys


# AC 5: 25 MB per-file cap, 2 GB class quota, and Admin quota override.


def test_file_size_cap_and_class_quota_with_admin_override(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.create_user("cf5-admin@test.local", "admin")
    h.create_user("cf5-owner@test.local", "teacher")
    admin = h.login("cf5-admin@test.local")
    owner = h.login("cf5-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)

    # Non-admin cannot change quota.
    assert h.call(owner, "PATCH", f"/api/admin/classes/{class_id}/quota", {"quotaBytes": 5000}).status == 403
    assert (
        h.call(student.cookie, "PATCH", f"/api/admin/classes/{class_id}/quota", {"quotaBytes": 5000}).status
        == 403
    )

    # Lower per-file cap in API & domain to test >25 MB streaming abort without allocating 25 MB in RAM.
    from npa_api.classroom.api import files as files_api

    monkeypatch.setattr(files_api, "MAX_FILE_BYTES", 2048)
    monkeypatch.setattr(files_domain, "MAX_FILE_BYTES", 2048)
    oversized_pdf = b"%PDF-1.4\n" + b"0" * 3000
    too_big = _upload(h, owner, class_id, "huge.pdf", oversized_pdf)
    assert too_big.status == 413
    assert too_big.json == {"error": "file_too_large"}

    # Restore 25 MB cap and test class quota enforcement + immediate admin override.
    monkeypatch.setattr(files_api, "MAX_FILE_BYTES", 25 * 1024 * 1024)
    monkeypatch.setattr(files_domain, "MAX_FILE_BYTES", 25 * 1024 * 1024)

    small_pdf = make_pdf(1)
    assert len(small_pdf) > 200
    # Admin sets quota to less than 2x small_pdf.
    tight_quota = len(small_pdf) + 50
    q1 = h.call(admin, "PATCH", f"/api/admin/classes/{class_id}/quota", {"quotaBytes": tight_quota})
    assert q1.status == 200
    assert q1.json == {"classId": class_id, "quotaBytes": tight_quota}

    assert _upload(h, owner, class_id, "one.pdf", small_pdf).status == 201
    second = _upload(h, owner, class_id, "two.pdf", small_pdf)
    assert second.status in (400, 413)
    assert second.json == {"error": "class_quota_exceeded"}

    # Admin raises quota -> immediate effect, second upload succeeds.
    bigger_quota = len(small_pdf) * 3
    q2 = h.call(admin, "PATCH", f"/api/admin/classes/{class_id}/quota", {"quotaBytes": bigger_quota})
    assert q2.status == 200
    assert _upload(h, owner, class_id, "two.pdf", small_pdf).status == 201


# AC 6: Presigned GET URLs (15m image/PDF, 60m MP3, DOCX attachment) + S3FileStore + Caddyfile.


def test_presigned_get_ttls_docx_attachment_and_caddyfile_matcher(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.create_user("cf6-owner@test.local", "teacher")
    owner = h.login("cf6-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)

    pdf_id = _upload(h, owner, class_id, "guide.pdf", make_pdf(1)).json["id"]
    png_id = _upload(h, owner, class_id, "pic.png", _make_image("PNG")).json["id"]
    mp3_id = _upload(h, owner, class_id, "audio.mp3", _make_mp3_id3()).json["id"]
    docx_id = _upload(h, owner, class_id, "worksheet.docx", make_docx("Q1")).json["id"]

    pdf_url = h.call(student.cookie, "GET", f"/api/classes/{class_id}/files/{pdf_id}/url")
    assert pdf_url.status == 200
    assert pdf_url.headers.get("cache-control") == "no-store"
    assert pdf_url.json["expiresInSeconds"] == 900
    assert "expires=900" in pdf_url.json["url"]
    assert "disposition=inline" in pdf_url.json["url"]

    png_url = h.call(student.cookie, "GET", f"/api/classes/{class_id}/files/{png_id}/url")
    assert png_url.status == 200
    assert png_url.json["expiresInSeconds"] == 900

    mp3_url = h.call(student.cookie, "GET", f"/api/classes/{class_id}/files/{mp3_id}/url")
    assert mp3_url.status == 200
    assert mp3_url.json["expiresInSeconds"] == 3600
    assert "expires=3600" in mp3_url.json["url"]

    docx_url = h.call(student.cookie, "GET", f"/api/classes/{class_id}/files/{docx_id}/url")
    assert docx_url.status == 200
    assert docx_url.json["expiresInSeconds"] == 900
    assert "disposition=attachment" in docx_url.json["url"]

    # Unit check on real S3FileStore.presign_get + content types + delete_object.
    calls: list[tuple[str, Any, Any]] = []

    class FakeS3Client:
        def __init__(self, service: str, **kwargs: Any) -> None:
            self.url = kwargs["endpoint_url"]

        def generate_presigned_url(self, op: str, **kwargs: Any) -> str:
            calls.append((op, kwargs["Params"], kwargs["ExpiresIn"]))
            return "https://signed.example/obj"

        def delete_object(self, **kwargs: Any) -> None:
            calls.append(("delete_object", kwargs, 0))

    monkeypatch.setattr("boto3.client", FakeS3Client)
    store = S3FileStore(
        endpoint="http://in:9000",
        public_endpoint="https://out",
        bucket="npa-files",
        access_key="ak",
        secret_key="sk",
    )
    store.presign_get("classes/c/a.docx", 900)
    store.presign_get("classes/c/b.mp3", 3600)
    store.presign_get("classes/c/c.webp", 900)
    store.delete_object("classes/c/a.docx")
    assert calls[0][1]["ResponseContentType"] == DOCX_TYPE
    assert calls[0][1]["ResponseContentDisposition"] == "attachment"
    assert calls[0][2] == 900
    assert calls[1][1]["ResponseContentType"] == "audio/mpeg"
    assert calls[1][1]["ResponseContentDisposition"] == "inline"
    assert calls[1][2] == 3600
    assert calls[2][1]["ResponseContentType"] == "image/webp"
    assert calls[3] == ("delete_object", {"Bucket": "npa-files", "Key": "classes/c/a.docx"}, 0)

    # Caddyfile allows /npa-files/classes/* alongside /npa-files/tests/*.
    caddyfile = (Path(__file__).parents[2] / "deploy" / "Caddyfile").read_text("utf-8")
    assert "/npa-files/tests/*" in caddyfile
    assert "/npa-files/classes/*" in caddyfile


# AC 7: Deleting a file or folder cleans up MinIO objects and reduces usedBytes.


def test_delete_file_and_folder_cleans_up_storage_and_reduces_used_bytes(h: Harness) -> None:
    h.create_user("cf7-owner@test.local", "teacher")
    owner = h.login("cf7-owner@test.local")
    class_id, _ = make_class_with_students(h, owner, 0)

    parent_id = h.call(owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Unit 1"}).json["id"]
    child_id = h.call(
        owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Audio", "parentId": parent_id}
    ).json["id"]

    root_file = _upload(h, owner, class_id, "root.pdf", make_pdf(1)).json
    nested_file = _upload(h, owner, class_id, "sub.mp3", _make_mp3_id3(), folder_id=child_id).json

    [root_row] = h.owner_rows("select storage_key from class_files where id = %s", (root_file["id"],))
    [nested_row] = h.owner_rows("select storage_key from class_files where id = %s", (nested_file["id"],))
    assert root_row["storage_key"] in h.store.objects
    assert nested_row["storage_key"] in h.store.objects

    # Delete single file -> removed from MinIO and usedBytes drops by its size.
    assert h.call(owner, "DELETE", f"/api/classes/{class_id}/files/{root_file['id']}").status == 204
    assert root_row["storage_key"] not in h.store.objects
    tree1 = h.call(owner, "GET", f"/api/classes/{class_id}/files/tree").json
    assert tree1["usedBytes"] == nested_file["sizeBytes"]

    # Delete parent folder -> cascades child folder & nested file, cleans MinIO, usedBytes drops to 0.
    assert h.call(owner, "DELETE", f"/api/classes/{class_id}/folders/{parent_id}").status == 204
    assert nested_row["storage_key"] not in h.store.objects
    tree2 = h.call(owner, "GET", f"/api/classes/{class_id}/files/tree").json
    assert tree2["usedBytes"] == 0
    assert tree2["files"] == []


# AC 8: Exam mode lock (including 30s grace) blocks all student Class Files endpoints; practice allowed.


def test_exam_mode_attempt_blocks_class_files_including_grace_while_practice_allows(h: Harness) -> None:
    h.create_user("cf8-owner@test.local", "teacher")
    owner = h.login("cf8-owner@test.local")
    class_id, [s_exam, s_practice] = make_class_with_students(h, owner, 2)
    _grant_files_manage(h, owner, class_id, str(s_exam.id))
    _grant_files_manage(h, owner, class_id, str(s_practice.id))

    folder_id = h.call(owner, "POST", f"/api/classes/{class_id}/folders", {"name": "Docs"}).json["id"]
    file_id = _upload(h, owner, class_id, "sheet.pdf", make_pdf(1), folder_id=folder_id).json["id"]

    test_id = publish_test(h, owner, answers={1: ["A"], 2: ["B"]})
    # Exam assignment for s_exam.
    exam_asgn = h.call(
        owner,
        "POST",
        "/api/assignments",
        {
            "testId": test_id,
            "classId": class_id,
            "studentIds": [str(s_exam.id)],
            "opensAt": "2026-11-22T02:00:00Z",
            "dueAt": "2026-11-22T05:00:00Z",
            "maxAttempts": 1,
            "mode": "exam",
        },
    )
    assert exam_asgn.status == 201
    # Practice assignment for s_practice.
    practice_asgn = h.call(
        owner,
        "POST",
        "/api/assignments",
        {
            "testId": test_id,
            "classId": class_id,
            "studentIds": [str(s_practice.id)],
            "opensAt": "2026-11-22T02:00:00Z",
            "dueAt": "2026-11-22T05:00:00Z",
            "maxAttempts": 1,
            "mode": "practice",
        },
    )
    assert practice_asgn.status == 201

    assert (
        h.call(
            s_exam.cookie, "POST", f"/api/my/assignments/{exam_asgn.json['id']}/attempts", {"device": "d"}
        ).status
        == 200
    )
    assert (
        h.call(
            s_practice.cookie,
            "POST",
            f"/api/my/assignments/{practice_asgn.json['id']}/attempts",
            {"device": "d"},
        ).status
        == 200
    )

    # During active exam -> ALL student endpoints blocked with 403.
    assert h.call(s_exam.cookie, "GET", f"/api/classes/{class_id}/files/tree").status == 403
    assert h.call(s_exam.cookie, "GET", f"/api/classes/{class_id}/files/{file_id}/url").status == 403
    assert h.call(s_exam.cookie, "POST", f"/api/classes/{class_id}/folders", {"name": "X"}).status == 403
    assert (
        h.call(s_exam.cookie, "PATCH", f"/api/classes/{class_id}/folders/{folder_id}", {"name": "X"}).status
        == 403
    )
    assert h.call(s_exam.cookie, "DELETE", f"/api/classes/{class_id}/folders/{folder_id}").status == 403
    assert _upload(h, s_exam.cookie, class_id, "x.pdf", make_pdf(1)).status == 403
    assert h.call(s_exam.cookie, "DELETE", f"/api/classes/{class_id}/files/{file_id}").status == 403

    # Still blocked during the 30-second grace period after the 60-minute deadline.
    with h.later(minutes=60, seconds=29):
        assert h.call(s_exam.cookie, "GET", f"/api/classes/{class_id}/files/tree").status == 403

    # Once past the 30-second grace period, access is restored.
    with h.later(minutes=60, seconds=31):
        assert h.call(s_exam.cookie, "GET", f"/api/classes/{class_id}/files/tree").status == 200

    # Practice-mode student is NOT blocked at all.
    assert h.call(s_practice.cookie, "GET", f"/api/classes/{class_id}/files/tree").status == 200
    assert h.call(s_practice.cookie, "GET", f"/api/classes/{class_id}/files/{file_id}/url").status == 200


# AC 9: Archived class is strictly read-only for folders & files.


def test_archived_class_allows_reads_and_blocks_all_mutations(h: Harness) -> None:
    h.create_user("cf9-owner@test.local", "teacher")
    owner = h.login("cf9-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)
    _grant_files_manage(h, owner, class_id, str(student.id))

    folder_id = h.call(owner, "POST", f"/api/classes/{class_id}/folders", {"name": "ArchiveMe"}).json["id"]
    file_id = _upload(h, owner, class_id, "keep.pdf", make_pdf(1), folder_id=folder_id).json["id"]

    assert h.call(owner, "POST", f"/api/classes/{class_id}/archive").status == 204

    for cookie in (owner, student.cookie):
        assert h.call(cookie, "GET", f"/api/classes/{class_id}/files/tree").status == 200
        assert h.call(cookie, "GET", f"/api/classes/{class_id}/files/{file_id}/url").status == 200

        assert h.call(cookie, "POST", f"/api/classes/{class_id}/folders", {"name": "New"}).status == 409
        assert (
            h.call(cookie, "PATCH", f"/api/classes/{class_id}/folders/{folder_id}", {"name": "Edit"}).status
            == 409
        )
        assert h.call(cookie, "DELETE", f"/api/classes/{class_id}/folders/{folder_id}").status == 409
        assert _upload(h, cookie, class_id, "new.pdf", make_pdf(1)).status == 409
        assert h.call(cookie, "DELETE", f"/api/classes/{class_id}/files/{file_id}").status == 409


# AC 10: Direct SQL RLS isolation (unset app.user_id, outsiders, system folder & chat source guards).


def test_rls_isolates_class_folders_and_files_and_guards_system_rows(h: Harness) -> None:
    owner_id = h.create_user("cf10-owner@test.local", "teacher")
    stranger_id = h.create_user("cf10-stranger@test.local", "teacher")
    owner = h.login("cf10-owner@test.local")
    stranger = h.login("cf10-stranger@test.local")

    class_id, [s_plain] = make_class_with_students(h, owner, 1)
    uploaded = _upload(h, owner, class_id, "secret.pdf", make_pdf(1)).json

    # Stranger teacher gets 404 on API.
    assert h.call(stranger, "GET", f"/api/classes/{class_id}/files/tree").status == 404
    assert h.call(stranger, "GET", f"/api/classes/{class_id}/files/{uploaded['id']}/url").status == 404

    # Unset app.user_id returns 0 rows for every app role (matches smoke.sh RLS check).
    for role in ("npa_teacher", "npa_student", "npa_admin"):
        with h.db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}".encode())
            assert conn.execute("select 1 from class_folders").fetchall() == [], role
            assert conn.execute("select 1 from class_files").fetchall() == [], role
            conn.rollback()

    # Stranger teacher sees 0 rows directly under RLS.
    stranger_ident = Identity(stranger_id, "teacher", stranger_id)
    with with_identity(h.db.app_pool, stranger_ident) as tx:
        assert tx.execute("select 1 from class_folders where class_id = %s", (class_id,)).fetchall() == []
        assert tx.execute("select 1 from class_files where class_id = %s", (class_id,)).fetchall() == []

    # Plain enrolled student (no files.manage) cannot INSERT folder or file under RLS.
    student_ident = Identity(s_plain.id, "student", owner_id)
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, student_ident) as tx,
    ):
        tx.execute(
            "insert into class_folders (class_id, name, depth, created_by) values (%s, 'Hack', 1, %s)",
            (class_id, s_plain.id),
        )

    # Even owner cannot UPDATE or DELETE `File từ Chat` system folder directly via SQL RLS.
    owner_ident = Identity(owner_id, "teacher", owner_id)
    with with_identity(h.db.app_pool, owner_ident) as tx:
        res_upd = tx.execute(
            "update class_folders set name = 'Hacked' where class_id = %s and system_key = 'chat_files'",
            (class_id,),
        )
        assert res_upd.rowcount == 0
        res_del = tx.execute(
            "delete from class_folders where class_id = %s and system_key = 'chat_files'",
            (class_id,),
        )
        assert res_del.rowcount == 0
