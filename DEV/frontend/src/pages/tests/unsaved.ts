import { useEffect, useState, useSyncExternalStore } from 'react';

/** What is typed in steps 2 and 3 and not saved, per test: publishing must not go past it without a word.
 * It outlives the step, because a save can fail after the teacher has left it. */
type Work = { questions: boolean; answers: { id: string; number: number; failed: boolean }[] };
const NONE: Work = { questions: false, answers: [] };
const work = new Map<string, Work>();
const listeners = new Set<() => void>();

function change(testId: string, to: Partial<Work>) {
  work.set(testId, { ...(work.get(testId) ?? NONE), ...to });
  listeners.forEach((told) => told());
}

export const markQuestions = (testId: string, questions: boolean) => change(testId, { questions });

/** `state` of an answer typed in step 3. Null: saved, or the teacher has seen that it was not. */
export function markAnswer(testId: string, { id, number }: { id: string; number: number }, state: 'saving' | 'failed' | null) {
  const others = (work.get(testId) ?? NONE).answers.filter((a) => a.id !== id);
  change(testId, { answers: state === null ? others : [...others, { id, number, failed: state === 'failed' }] });
}

/** `late` comes a moment later, so a normal save shows nothing. */
export function useUnsaved(testId: string): Work & { any: boolean; late: boolean } {
  const now = useSyncExternalStore((told) => { listeners.add(told); return () => listeners.delete(told); }, () => work.get(testId) ?? NONE);
  const any = now.questions || now.answers.length > 0;
  const [late, setLate] = useState(false);
  useEffect(() => {
    setLate(false);
    if (!any) return;
    const timer = setTimeout(() => setLate(true), 1000);
    return () => clearTimeout(timer);
  }, [any]);
  return { ...now, any, late: any && late };
}
