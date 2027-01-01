import { useEffect, useState, useSyncExternalStore } from 'react';
import type { TestDetail } from '../../lib/tests-api';

/** What is typed in steps 2 and 3 and not saved, per test: publishing must not go past it without a word.
 * It outlives the step, because a save can fail after the teacher has left it. */
type Answer = { id: string; number: number; failed: boolean };
type Work = { questions: boolean; answers: Answer[] };
const NONE: Work = { questions: false, answers: [] };
const work = new Map<string, Work>();
const listeners = new Set<() => void>();

function change(testId: string, to: Partial<Work>) {
  work.set(testId, { ...(work.get(testId) ?? NONE), ...to });
  listeners.forEach((told) => told());
}

export const markQuestions = (testId: string, questions: boolean) => change(testId, { questions });

/** An answer typed in step 3 is on its way. Call what this returns when that save has ended: a later one has its own. */
export function savingAnswer(testId: string, question: { id: string; number: number }) {
  const entry: Answer = { ...question, failed: false };
  const rest = () => (work.get(testId) ?? NONE).answers.filter((a) => a.id !== question.id);
  change(testId, { answers: [...rest(), entry] });
  return (failed: boolean) => {
    if (work.get(testId)?.answers.includes(entry)) change(testId, { answers: failed ? [...rest(), { ...entry, failed }] : rest() });
  };
}

/** The teacher has approved these answers, so what was typed there before no longer counts. */
export const forgetAnswers = (testId: string, ids: string[]) =>
  change(testId, { answers: (work.get(testId) ?? NONE).answers.filter((a) => !ids.includes(a.id)) });

/** Questions with a step 3 save still on its way or failed. */
export const unsavedAnswers = (testId: string) => (work.get(testId) ?? NONE).answers.map((a) => a.id);

/** `late` comes a moment later, so a normal save shows nothing. */
export function useUnsaved(test: TestDetail): Work & { any: boolean; late: boolean } {
  const { questions, answers: typed } = useSyncExternalStore((told) => { listeners.add(told); return () => listeners.delete(told); }, () => work.get(test.id) ?? NONE);
  const answers = typed.filter((a) => test.sections.some((s) => s.questions.some((q) => q.id === a.id))); // not of a deleted one
  const any = questions || answers.length > 0;
  const [late, setLate] = useState(false);
  useEffect(() => {
    setLate(false);
    if (!any) return;
    const timer = setTimeout(() => setLate(true), 1000);
    return () => clearTimeout(timer);
  }, [any]);
  return { questions, answers, any, late: any && late };
}
