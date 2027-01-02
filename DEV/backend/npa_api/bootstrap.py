"""Connects the use cases to the real database and to each other. The only place that knows both sides."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from uuid import UUID

from .authoring.api.answer_keys import KeyUseCases
from .authoring.api.files import FileUseCases
from .authoring.api.tests import TestUseCases
from .authoring.application.answer_keys import ImportKey, KeyQueries, ReviewAnswers, ScanKey, TypeAnswers
from .authoring.application.files import FileUrl, RetryOcr, UploadFile
from .authoring.application.import_questions import ImportQuestions
from .authoring.application.key_corrections import CorrectAnswerKey, CorrectionHistory
from .authoring.application.ports import Begin as BeginAuthoring
from .authoring.application.ports import CorrectionWork
from .authoring.application.ports import Work as AuthoringWork
from .authoring.application.test_queries import TestQueries
from .authoring.application.tests import ArchiveTest, CreateTest, PublishTest, SaveStructure, UpdateTest
from .authoring.infrastructure.answer_keys import PostgresAnswerKeys
from .authoring.infrastructure.assets import PostgresAssets, PostgresOcrJobs
from .authoring.infrastructure.docx import inspect_docx
from .authoring.infrastructure.image import replace_with_pdf
from .authoring.infrastructure.key_lines import key_lines
from .authoring.infrastructure.key_rows import PostgresKeyRows
from .authoring.infrastructure.pdf import inspect_pdf
from .authoring.infrastructure.test_rows import PostgresTestRows
from .authoring.infrastructure.tests import PostgresTests
from .classroom.api.classes import ClassUseCases
from .classroom.api.files import ClassFileUseCases
from .classroom.api.invites import InviteUseCases
from .classroom.application.classes import (
    AddTeacher,
    ArchiveClass,
    ClassQueries,
    CreateClass,
    RemoveStudent,
    RemoveTeacher,
    RenameClass,
    UpdateMemberPermissions,
)
from .classroom.application.files import (
    ClassFilesWork,
    CreateFolder,
    DeleteClassFile,
    DeleteFolder,
    GetClassFileUrl,
    GetFilesTree,
    RenameFolder,
    UpdateClassQuota,
    UploadClassFile,
)
from .classroom.application.invites import (
    CreateInvite,
    DisableInvite,
    JoinClass,
    ListInvites,
    PreviewInvite,
    RegisterStudent,
)
from .classroom.application.ports import Admissions
from .classroom.application.ports import Work as ClassroomWork
from .classroom.infrastructure.classes import PostgresClasses
from .classroom.infrastructure.files import PostgresClassFiles
from .classroom.infrastructure.invites import PostgresAdmissions, PostgresInvites
from .delivery.api.assignments import AssignmentUseCases
from .delivery.api.attempts import AttemptUseCases
from .delivery.application.assignment_queries import AssignmentQueries
from .delivery.application.assignments import CancelAssignment, CreateAssignment, UpdateAssignment
from .delivery.application.attempts import (
    AttemptQueries,
    ClaimAttempt,
    SaveAnswers,
    StartAttempt,
    SubmitAttempt,
)
from .delivery.application.ports import AttemptStore, SettlingWork, Work
from .delivery.application.regrade import regrade_test
from .delivery.application.settling import SettleAttempts
from .delivery.infrastructure.assignment_rows import PostgresAssignmentRows
from .delivery.infrastructure.assignments import PostgresAssignments
from .delivery.infrastructure.attempts import PostgresAttempts, has_open_attempt
from .delivery.infrastructure.regrade import PostgresRegrade
from .delivery.infrastructure.settling import PostgresSettling
from .identity.api.admin import TeacherUseCases
from .identity.api.auth import AuthUseCases
from .identity.api.consent import ConsentUseCases
from .identity.api.profile import ProfileUseCases
from .identity.application.consent import ConsentQueries, RecordConsent
from .identity.application.mail_limit import MailLimit
from .identity.application.ports import Accounts, GoogleVerifier, Later, Mailer
from .identity.application.ports import Work as IdentityWork
from .identity.application.profile import CompleteSetup, ProfileQueries, SavePhoto, UpdateProfile
from .identity.application.sign_in import (
    ForgotPassword,
    ResetPassword,
    SendPasswordLink,
    SignIn,
    SignInWithGoogle,
    SignOut,
    StartSession,
)
from .identity.application.sign_up import SignUpStudent, SignUpTeacher
from .identity.application.teachers import ApproveTeacher, CreateTeacher, SetTeacherStatus, TeacherQueries
from .identity.infrastructure.accounts import PostgresAccounts
from .identity.infrastructure.consents import PostgresConsents, has_consent
from .identity.infrastructure.profiles import PostgresProfiles
from .identity.infrastructure.sessions import session_identity
from .identity.infrastructure.teachers import PostgresTeachers
from .review.api.review import ReviewUseCases
from .review.application.feedback import DeleteCause, DeleteComment, SaveCause, SaveComment
from .review.application.ports import StatsRows, SystemWork, TeacherAttempts
from .review.application.results import ResultQueries
from .review.application.stats import AssignmentStats
from .review.infrastructure.feedback import PostgresTeacherAttempts
from .review.infrastructure.results import PostgresResults
from .review.infrastructure.stats import PostgresStats
from .shared.application.files import FileStore
from .shared.domain.clock import Clock
from .shared.domain.identity import Identity
from .shared.infrastructure.db import Pool, domain_errors, with_identity, write_audit
from .shared.infrastructure.events import EventPublisher, NoopEventPublisher
from .tutoring.application.chat import AnswerChat
from .tutoring.application.ports import Chat, ChatWork, ReadReview
from .tutoring.application.review_chat import AnswerReviewChat
from .tutoring.infrastructure.explanation_jobs import (
    queue_explanations,
    queue_explanations_as_system,
    queue_rewritten_explanations,
)
from .tutoring.infrastructure.passages import attempt_passages


def session_lookup(pool: Pool, now: Clock) -> Callable[[str], Identity | None]:
    def identity_of(token: str) -> Identity | None:
        # Its own short connection, no role set: the request must not hold it while its handler runs.
        with pool.connection() as conn:
            return session_identity(conn, token, now())

    return identity_of


@dataclass(frozen=True)
class IdentityUseCases:
    auth: AuthUseCases
    profile: ProfileUseCases
    consent: ConsentUseCases
    teachers: TeacherUseCases


def identity_use_cases(
    pool: Pool,
    now: Clock,
    mailer: Mailer | None,
    google: GoogleVerifier | None,
    public_url: str,
    secure_cookies: bool,
    later: Later,
) -> IdentityUseCases:
    @contextmanager
    def begin_system() -> Iterator[Accounts]:
        with pool.connection() as conn:
            yield PostgresAccounts(conn)

    @contextmanager
    def begin(identity: Identity) -> Iterator[IdentityWork]:
        with with_identity(pool, identity) as tx:
            yield IdentityWork(
                profiles=PostgresProfiles(tx, identity),
                consents=PostgresConsents(tx),
                teachers=PostgresTeachers(tx),
                audit=partial(write_audit, tx),
            )

    start_session = StartSession(begin_system, now)
    send_password_link = SendPasswordLink(begin_system, now, mailer, public_url)
    return IdentityUseCases(
        auth=AuthUseCases(
            sign_in=SignIn(begin_system, start_session),
            sign_in_with_google=SignInWithGoogle(begin_system, now, google, start_session),
            sign_out=SignOut(begin_system, now),
            forgot_password=ForgotPassword(begin_system, send_password_link, later, now, MailLimit()),
            reset_password=ResetPassword(begin_system, now),
            secure_cookies=secure_cookies,
        ),
        profile=ProfileUseCases(
            sign_up_teacher=SignUpTeacher(begin_system, now),
            sign_up_student=SignUpStudent(begin_system, now, start_session),
            update=UpdateProfile(begin),
            complete_setup=CompleteSetup(begin, now),
            save_photo=SavePhoto(begin, now),
            queries=ProfileQueries(begin),
            secure_cookies=secure_cookies,
        ),
        consent=ConsentUseCases(record=RecordConsent(begin), queries=ConsentQueries(begin)),
        teachers=TeacherUseCases(
            create=CreateTeacher(begin, send_password_link),
            lock=SetTeacherStatus(begin, "lock", "locked"),
            unlock=SetTeacherStatus(begin, "unlock", "active"),
            approve=ApproveTeacher(begin, SetTeacherStatus(begin, "approve", "active")),
            queries=TeacherQueries(begin),
        ),
    )


def classroom_use_cases(
    pool: Pool, now: Clock, events: EventPublisher = NoopEventPublisher()
) -> tuple[ClassUseCases, InviteUseCases]:
    @contextmanager
    def begin_system() -> Iterator[Admissions]:
        with pool.connection() as conn:
            yield PostgresAdmissions(conn)

    @contextmanager
    def begin(identity: Identity) -> Iterator[ClassroomWork]:
        with with_identity(pool, identity) as tx:
            yield ClassroomWork(
                classes=PostgresClasses(tx),
                invites=PostgresInvites(tx),
                audit=partial(write_audit, tx),
            )

    return (
        ClassUseCases(
            create=CreateClass(begin),
            rename=RenameClass(begin),
            archive=ArchiveClass(begin, events),
            remove_student=RemoveStudent(begin, now, events),
            update_member_permissions=UpdateMemberPermissions(begin),
            add_teacher=AddTeacher(begin),
            remove_teacher=RemoveTeacher(begin, events),
            queries=ClassQueries(begin, now),
        ),
        InviteUseCases(
            list=ListInvites(begin, now),
            create=CreateInvite(begin, now),
            disable=DisableInvite(begin, now),
            preview=PreviewInvite(begin_system, now),
            register=RegisterStudent(begin_system, now),
            join=JoinClass(begin, now),
        ),
    )


def class_file_use_cases(pool: Pool, now: Clock, store: FileStore | None) -> ClassFileUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[ClassFilesWork]:
        with with_identity(pool, identity) as tx:
            yield ClassFilesWork(
                files=PostgresClassFiles(tx),
                audit=partial(write_audit, tx),
            )

    return ClassFileUseCases(
        tree=GetFilesTree(begin, now),
        create_folder=CreateFolder(begin, now),
        rename_folder=RenameFolder(begin, now),
        delete_folder=DeleteFolder(begin, now, store),
        upload_file=UploadClassFile(begin, now, store),
        file_url=GetClassFileUrl(begin, now, store),
        delete_file=DeleteClassFile(begin, now, store),
        update_quota=UpdateClassQuota(begin),
    )


def authoring_begin(pool: Pool) -> BeginAuthoring:
    @contextmanager
    def begin(identity: Identity) -> Iterator[AuthoringWork]:
        with with_identity(pool, identity) as tx:
            yield AuthoringWork(
                tests=PostgresTests(tx),
                keys=PostgresAnswerKeys(tx),
                assets=PostgresAssets(tx),
                ocr_jobs=PostgresOcrJobs(tx),
                rows=PostgresTestRows(tx),
                key_rows=PostgresKeyRows(tx),
                audit=partial(write_audit, tx),
            )

    return begin


def test_use_cases(pool: Pool, now: Clock) -> TestUseCases:
    begin = authoring_begin(pool)
    return TestUseCases(
        create=CreateTest(begin),
        update=UpdateTest(begin),
        save_structure=SaveStructure(begin),
        publish=PublishTest(begin, now),
        archive=ArchiveTest(begin),
        queries=TestQueries(begin),
    )


def file_use_cases(pool: Pool, now: Clock, store: FileStore | None) -> FileUseCases:
    begin = authoring_begin(pool)
    return FileUseCases(
        upload=UploadFile(begin, now, store, replace_with_pdf, inspect_pdf, inspect_docx, key_lines),
        url=FileUrl(begin, store),
        retry_ocr=RetryOcr(begin),
    )


def _ask_for_nothing(test_id: UUID) -> None:
    """In place of queueing explanations while they are off."""


def key_use_cases(pool: Pool, now: Clock, store: FileStore | None, explanations: bool) -> KeyUseCases:
    begin = authoring_begin(pool)

    @contextmanager
    def begin_correction(identity: Identity) -> Iterator[CorrectionWork]:
        # The second connection is taken before any lock: submits waiting for the test row hold connections,
        # so asking the pool for one later could wait forever.
        with pool.connection() as plain, with_identity(pool, identity) as tx:
            yield CorrectionWork(
                tests=PostgresTests(tx),
                keys=PostgresAnswerKeys(tx),
                regrade=partial(regrade_test, PostgresRegrade(tx, plain)),
                rewrite_explanations=partial(queue_rewritten_explanations, tx, identity.user_id)
                if explanations
                else _ask_for_nothing,
                audit=partial(write_audit, tx),
            )

    return KeyUseCases(
        type_answers=TypeAnswers(begin),
        review=ReviewAnswers(begin, now),
        import_file=ImportKey(begin, store, key_lines),
        scan=ScanKey(begin, now),
        queries=KeyQueries(begin),
        correct=CorrectAnswerKey(begin_correction, now),
        history=CorrectionHistory(begin),
    )


def import_questions(pool: Pool) -> ImportQuestions:
    return ImportQuestions(authoring_begin(pool))


def assignment_use_cases(pool: Pool, now: Clock, explanations: bool) -> AssignmentUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[Work]:
        with with_identity(pool, identity) as tx:
            yield Work(
                assignments=PostgresAssignments(tx, identity),
                rows=PostgresAssignmentRows(tx),
                request_explanations=partial(queue_explanations, tx, identity.user_id)
                if explanations
                else _ask_for_nothing,
                audit=partial(write_audit, tx),
            )

    return AssignmentUseCases(
        create=CreateAssignment(begin, now),
        update=UpdateAssignment(begin, now),
        cancel=CancelAssignment(begin, now),
        queries=AssignmentQueries(begin, now),
    )


def attempt_use_cases(
    pool: Pool, now: Clock, store: FileStore | None, events: EventPublisher = NoopEventPublisher()
) -> AttemptUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[AttemptStore]:
        with with_identity(pool, identity) as tx, domain_errors():
            yield PostgresAttempts(tx)

    @contextmanager
    def begin_settling() -> Iterator[SettlingWork]:
        with pool.connection() as conn:
            yield PostgresSettling(conn)

    settling = SettleAttempts(begin_settling, now)
    return AttemptUseCases(
        start=StartAttempt(begin, now, events),
        claim=ClaimAttempt(begin, now, settling),
        save=SaveAnswers(begin, now, settling),
        submit=SubmitAttempt(begin, settling),
        queries=AttemptQueries(begin, now, settling, store.signed_url if store else None),
        settling=settling,
    )


def review_use_cases(pool: Pool, now: Clock, settling: SettleAttempts, explanations: bool) -> ReviewUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[TeacherAttempts]:
        with with_identity(pool, identity) as tx:
            yield PostgresTeacherAttempts(tx, identity)

    @contextmanager
    def begin_system() -> Iterator[SystemWork]:
        with pool.connection() as conn:
            yield SystemWork(
                rows=PostgresResults(conn),
                request_explanations=partial(queue_explanations_as_system, conn),
            )

    @contextmanager
    def begin_stats(identity: Identity) -> Iterator[StatsRows]:
        with with_identity(pool, identity) as tx:
            yield PostgresStats(tx)

    settle_if_due = settling.settle_if_due
    return ReviewUseCases(
        queries=ResultQueries(begin_system, begin, now, settle_if_due, explanations),
        save_comment=SaveComment(begin, now, settle_if_due),
        delete_comment=DeleteComment(begin, settle_if_due),
        save_cause=SaveCause(begin, now, settle_if_due),
        delete_cause=DeleteCause(begin, settle_if_due),
        stats=AssignmentStats(begin_stats),
    )


def chat_use_cases(
    pool: Pool,
    now: Clock,
    chat: Chat | None,
    read_review: ReadReview,
    review_enabled: bool,
    general_enabled: bool,
) -> tuple[AnswerChat, AnswerReviewChat]:
    @contextmanager
    def begin(identity: Identity) -> Iterator[ChatWork]:
        with with_identity(pool, identity) as tx:

            def display_name() -> str:
                me = PostgresProfiles(tx, identity).me()
                return me["displayName"] if me else ""

            yield ChatWork(
                allows_ai=partial(has_consent, tx, "ai_processing"),
                has_open_attempt=partial(has_open_attempt, tx),
                passages=partial(attempt_passages, tx),
                display_name=display_name,
            )

    return (
        AnswerChat(begin, now, chat, general_enabled),
        AnswerReviewChat(begin, now, chat, read_review, review_enabled),
    )
