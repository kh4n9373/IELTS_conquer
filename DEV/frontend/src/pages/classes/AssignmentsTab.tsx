import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { ErrorAlert, Icon, Loading } from '../../components/ui';
import type { ClassDetail, Me } from '../../lib/api';
import { deviceKind, examApi, type Assignment, type AssignmentStatus, type MyAssignment } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';

type ModeFilter = 'all' | 'exam' | 'practice';

export function AssignmentsTab({
  cls,
  role,
}: {
  cls: ClassDetail;
  role: Me['role'];
}) {
  const { t, formatDate } = useI18n();
  const navigate = useNavigate();
  const isTeacher = role === 'teacher';
  const [filter, setFilter] = useState<ModeFilter>('all');

  const teacherAssignments = useQuery({
    queryKey: ['assignments'],
    queryFn: examApi.listAssignments,
    enabled: isTeacher,
  });

  const studentAssignments = useQuery({
    queryKey: ['my-assignments'],
    queryFn: examApi.myAssignments,
    enabled: !isTeacher,
  });

  const startAttempt = useMutation({
    mutationFn: (assignmentId: string) => examApi.startAttempt(assignmentId, deviceKind()),
    onSuccess: ({ attemptId }) => {
      navigate(`/exam/${attemptId}`);
    },
  });

  const statusLabel = (status: AssignmentStatus) => {
    switch (status) {
      case 'upcoming':
        return t.classes.statusUpcoming;
      case 'open':
        return t.classes.statusOpen;
      case 'closed':
        return t.classes.statusClosed;
      case 'cancelled':
        return t.classes.statusCancelled;
    }
  };

  const teacherRows: Assignment[] = (teacherAssignments.data ?? []).filter(
    (a) => a.classId === cls.id,
  );
  const studentRows: MyAssignment[] = (studentAssignments.data ?? []).filter(
    (a) => a.className === cls.name,
  );

  const examTeacher = teacherRows.filter((a) => a.mode === 'exam');
  const practiceTeacher = teacherRows.filter((a) => a.mode === 'practice');
  const examStudent = studentRows.filter((a) => a.mode === 'exam');
  const practiceStudent = studentRows.filter((a) => a.mode === 'practice');

  const examCount = isTeacher ? examTeacher.length : examStudent.length;
  const practiceCount = isTeacher ? practiceTeacher.length : practiceStudent.length;
  const totalCount = examCount + practiceCount;

  const loading = isTeacher ? teacherAssignments.isPending : studentAssignments.isPending;
  const error = isTeacher ? teacherAssignments.error : studentAssignments.error ?? startAttempt.error;

  const showExam = filter === 'all' || filter === 'exam';
  const showPractice = filter === 'all' || filter === 'practice';

  return (
    <div className="ch-scroll">
      <div className="ch-sec-bar">
        <div className="ch-filter-pills" role="group" aria-label={t.classes.tabAssignments}>
          <button
            type="button"
            className={`ch-filter-pill${filter === 'all' ? ' active' : ''}`}
            onClick={() => setFilter('all')}
          >
            {t.classes.assignAll} ({totalCount})
          </button>
          <button
            type="button"
            className={`ch-filter-pill${filter === 'exam' ? ' active' : ''}`}
            onClick={() => setFilter('exam')}
          >
            {t.classes.assignExam} ({examCount})
          </button>
          <button
            type="button"
            className={`ch-filter-pill${filter === 'practice' ? ' active' : ''}`}
            onClick={() => setFilter('practice')}
          >
            {t.classes.assignPractice} ({practiceCount})
          </button>
        </div>

        {isTeacher && cls.status === 'active' && (
          <Link className="ch-btn red" to="/assignments" viewTransition>
            <Icon name="plus" size={16} />
            <span>{t.classes.newAssignment}</span>
          </Link>
        )}
      </div>

      <ErrorAlert error={error} />
      {loading && <Loading />}

      {!loading && (
        <div className={`ch-assign-grid${filter !== 'all' ? ' single' : ''}`}>
          {showExam && (
            <section className="ch-assign-group is-exam" aria-label={t.classes.assignExam}>
              <div className="ch-assign-group-head">
                <div className="ch-assign-group-title">
                  <span>{t.classes.assignExam}</span>
                  <span className="ch-mode-tag is-exam">{examCount}</span>
                </div>
                <span className="ch-assign-group-sub">{t.classes.assignExamSub}</span>
              </div>
              {examCount === 0 ? (
                <p className="ch-assign-empty">{t.classes.noExamAssignments}</p>
              ) : isTeacher ? (
                examTeacher.map((a) => (
                  <div key={a.id} className="ch-assign-row">
                    <div>
                      <div className="ch-assign-top">
                        <span className="ch-assign-title">{a.testTitle}</span>
                        <span className="ch-mode-tag is-exam">{t.classes.assignExam}</span>
                        <span className="ch-mode-tag status">{statusLabel(a.status)}</span>
                      </div>
                      <div className="ch-assign-meta">
                        <span>{t.classes.dueOn(formatDate(a.dueAt))}</span>
                        <span>{t.classes.recipientsCount(a.recipientCount)}</span>
                      </div>
                    </div>
                    <div className="ch-assign-actions">
                      <Link className="ch-btn sec sm" to={`/assignments/${a.id}`} viewTransition>
                        {t.classes.viewStats}
                      </Link>
                    </div>
                  </div>
                ))
              ) : (
                examStudent.map((a) => (
                  <StudentAssignmentRow
                    key={a.id}
                    item={a}
                    statusText={statusLabel(a.status)}
                    busy={startAttempt.isPending}
                    onStart={() => startAttempt.mutate(a.id)}
                  />
                ))
              )}
            </section>
          )}

          {showPractice && (
            <section className="ch-assign-group is-practice" aria-label={t.classes.assignPractice}>
              <div className="ch-assign-group-head">
                <div className="ch-assign-group-title">
                  <span>{t.classes.assignPractice}</span>
                  <span className="ch-mode-tag is-practice">{practiceCount}</span>
                </div>
                <span className="ch-assign-group-sub">{t.classes.assignPracticeSub}</span>
              </div>
              {practiceCount === 0 ? (
                <p className="ch-assign-empty">{t.classes.noPracticeAssignments}</p>
              ) : isTeacher ? (
                practiceTeacher.map((a) => (
                  <div key={a.id} className="ch-assign-row">
                    <div>
                      <div className="ch-assign-top">
                        <span className="ch-assign-title">{a.testTitle}</span>
                        <span className="ch-mode-tag is-practice">{t.classes.assignPractice}</span>
                        <span className="ch-mode-tag status">{statusLabel(a.status)}</span>
                      </div>
                      <div className="ch-assign-meta">
                        <span>{t.classes.dueOn(formatDate(a.dueAt))}</span>
                        <span>{t.classes.recipientsCount(a.recipientCount)}</span>
                      </div>
                    </div>
                    <div className="ch-assign-actions">
                      <Link className="ch-btn sec sm" to={`/assignments/${a.id}`} viewTransition>
                        {t.classes.viewStats}
                      </Link>
                    </div>
                  </div>
                ))
              ) : (
                practiceStudent.map((a) => (
                  <StudentAssignmentRow
                    key={a.id}
                    item={a}
                    statusText={statusLabel(a.status)}
                    busy={startAttempt.isPending}
                    onStart={() => startAttempt.mutate(a.id)}
                  />
                ))
              )}
            </section>
          )}
        </div>
      )}
    </div>
  );
}

function StudentAssignmentRow({
  item,
  statusText,
  busy,
  onStart,
}: {
  item: MyAssignment;
  statusText: string;
  busy: boolean;
  onStart: () => void;
}) {
  const { t, formatDate } = useI18n();
  const canStart = item.status === 'open' && item.attemptsUsed < item.maxAttempts && !item.inProgress;

  return (
    <div className="ch-assign-row">
      <div>
        <div className="ch-assign-top">
          <span className="ch-assign-title">{item.testTitle ?? 'IELTS Reading'}</span>
          <span className={`ch-mode-tag is-${item.mode}`}>
            {item.mode === 'exam' ? t.classes.assignExam : t.classes.assignPractice}
          </span>
          <span className="ch-mode-tag status">{statusText}</span>
        </div>
        <div className="ch-assign-meta">
          <span>{t.classes.dueOn(formatDate(item.dueAt))}</span>
          {item.durationMinutes != null && <span>{t.classes.durationMin(item.durationMinutes)}</span>}
          <span>{t.classes.attemptsUsed(item.attemptsUsed, item.maxAttempts)}</span>
        </div>
      </div>
      <div className="ch-assign-actions">
        {item.inProgress && item.latestAttemptId && (
          <Link className="ch-btn red sm" to={`/exam/${item.latestAttemptId}`}>
            {t.classes.continueWork}
          </Link>
        )}
        {canStart && (
          <button type="button" className="ch-btn red sm" disabled={busy} onClick={onStart}>
            {busy ? t.classes.starting : t.classes.startWork}
          </button>
        )}
        {item.latestAttemptId && !item.inProgress && (
          <Link className="ch-btn sec sm" to={`/results/${item.latestAttemptId}`} viewTransition>
            {t.classes.viewResult}
          </Link>
        )}
      </div>
    </div>
  );
}
