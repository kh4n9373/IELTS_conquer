# Architecture: IELTS Reading MVP

This describes the code as it runs. Parts marked **planned** are not built. Progress per milestone: [STATUS.md](../../docs/process/STATUS.md).

## Context

The BA package (Spec 1.1, MVP Plan 1.1, approved 2026-11-21) asked for an architecture and a split of M1 into tasks. The MVP serves 1 teacher and 1 student on a monthly Reading test, while keeping data separated by teacher so it can grow.

The core loop is: upload PDF → enter/scan key → approve → assign → timed exam → automatic grading → AI and teacher review → insight → next assignment.

Checked against the real exam files before any code was written:

- The student PDF has 15 pages and **no text layer on any page**, so OCR is required for AI (CNT-13).
- The teacher key PDF has a **real text layer**. All 40 answers and the Unit list match `BA/PILOT_EXAM_KEY.md`.
- The group totals in S12 are correct: Matching 20, Completion 10, Multiple Choice 6, TFNG 4.

## 1. Architecture decisions

| Area | Decision | Why |
|---|---|---|
| Shape | Modular monolith: one API process, one worker process, one database. A separate AI service for the M5 tutor is **planned** | Simple to run for a pilot |
| Language | Python 3.13 for all backend code (uv). TypeScript only for the browser UI | Python is a project requirement. The browser still needs JavaScript |
| Web | React + Vite SPA, PDF.js, TanStack Query | One server data path makes "no answers in the browser" easy to test |
| API | FastAPI + Pydantic contracts | Schema-validated requests and, importantly, responses |
| Database | PostgreSQL with Row-Level Security, plain SQL migrations and the `psycopg` driver | Tenant isolation is enforced below application code. Policies, grants and definer functions are hand-written SQL, so an ORM adds little |
| Jobs | Two PostgreSQL job tables, `ocr_jobs` and `explain_jobs`, and one `npa-worker` process | Two job types need no Redis and no extra dependency |
| Files | Private S3-compatible storage, with MinIO for development. Short-lived signed URLs | NFR-07 |
| OCR | MinerU on the worker's machine ([ADR 0004](../../docs/adr/0004-doc-de-scan-bang-mineru-tren-may.md)). Only the worker uses it | The student PDF has no text layer. See "M2 storage, worker and OCR" |
| AI today | Plain HTTP calls. Explanations (`AI_EXPLANATIONS`), the general chat (`AI_CHAT`) and the review chat on the Result page (`AI_REVIEW_CHAT`), each off unless its setting is `1`: Groq when `GROQ_API_KEY` is set, then Gemini. Questions from page text: Gemini | Small features, no tools and no agent loop |
| AI tutor (M5, **planned**) | Anthropic Python SDK, Messages API, our own loop. `claude-opus-5-5`, set per task in versioned config | Full control of hooks, permissions and budgets. Moving a task to a cheaper model is a PO decision backed by eval results |
| Deploy | Development: Docker Compose for PostgreSQL and MinIO. Server: `deploy/compose.yml` runs the web pages, API, PostgreSQL and MinIO behind one Caddy address with HTTPS. The worker stays on a Mac and reaches both through SSH ([ADR 0005](../../docs/adr/0005-worker-o-may-mac-qua-ssh.md)). The server itself is **planned**, region pending (issue 1) | Enough for the pilot and portable between hosts |

**Not used for the planned tutor:** Claude Agent SDK, Managed Agents, Files API, hosted Skills API. The tutor needs no shell or filesystem, and these either add a per-session runtime or fall outside Zero Data Retention eligibility according to the BA research. It keeps the Claude Code *concepts* and implements them on the Messages API.

## 2. System shape

```text
Browser (React SPA)
   │ httpOnly session cookie
   ▼
API (FastAPI, `npa-api`) ───► PostgreSQL (RLS) ◄─── Worker (`npa-worker`)
   │    │                                             │    │
   │    └─────────► Private file storage ◄────────────┘    ├─► a MinerU process on its machine (page text)
   │                (MinIO in development)                 └─► Gemini, Groq (questions, explanations)
   └─► Groq, Gemini (chat)
```

Gemini and Groq are hosted outside this system. A separate AI service without database credentials is **planned**. On a server Caddy stands in front: it serves the pages and passes on `/api/*` and signed links to files, nothing else.

### Storage, worker and OCR

- **Storage:** exam PDFs and key files are kept in private S3-compatible storage. Development uses local MinIO. The browser reads them through signed URLs that last 5 minutes.
- **Worker:** one process with two loops, one per job table. The one for explanations runs only with `AI_EXPLANATIONS=1`. A job is claimed with a lease (15 minutes for a file, 10 for explanations) and tried at most 3 times. A worker that lost its lease cannot write a result.
- **What starts OCR:** two actions of the teacher. **Scan** on a key file without a text layer, or uploading a student PDF with `?process=true` (the PDF flow in the web app does this). Each records `ocr_approved_at` and `ocr_approved_by` on that file, writes an audit row and adds an `ocr_jobs` row. A student PDF uploaded without `process` is stored and nothing is queued. `POST /api/tests/{id}/ocr` queues a failed student PDF again and refuses an unapproved one.
- **OCR approval:** `app.ocr_claim` (migration `0004`) refuses any job whose file has no approval or whose test is archived. Approval belongs to one stored file: a replacement is a new row with no approval.
- **What the worker does with a file:** a student PDF with a text layer is read here without OCR; one without goes to a MinerU process on this machine, and the worker does not start when MinerU is not installed. That process gets no key or setting of the worker, ends after at most 10 minutes, and its folder is removed even when the worker is killed. Text in a drawing is stored between `[Picture]` and `[End of picture]`. The page text is stored and then goes to Gemini, which turns it into questions. They fill a draft that has no questions yet, and never overwrite the teacher's. A scanned key fills the draft answer key, which the teacher still reviews. An OCR failure does not block typing the questions and the key by hand, or publishing.
- **Explanations** (only with `AI_EXPLANATIONS=1`, in the API and the worker; when off, no job is added or claimed, and students see no stored text either): an `explain_jobs` row is added when a test is assigned, when its key is corrected, and when someone opens a review that lacks one. At most one job per test waits or runs. What a reply lacks (cut at its length limit, or a false quote) is asked for once more, of Gemini; if some is still missing, the job keeps the rest and tries again for only that, three tries in all, then ends as `failed`. The prompt holds the passage, the questions and the approved answers, never student data.
- **When data leaves the machine:** a file never leaves; its page text does only when a worker runs, and only for an approved student PDF. A queued row on such a file is a pending transfer: any worker started later will send its text. The API calls Groq or Gemini only for the two chats, after the student gave AI consent. The general chat (`AI_CHAT=1`) sends a fixed instruction and its messages. The review chat (`AI_REVIEW_CHAT=1`) also sends data of one released attempt of that student: the questions asked about with their approved answers, the student's answers and the teacher's comments, their passages, and which questions were right.
- **Unconfirmed (lawyer list):** the providers' retention, training use and processing location. Real exam content must not be sent until these are answered.
- **Real pilot status:** the worker has **not** read the real pilot. It exists only as a local draft, its queued OCR row was removed, and its answers are unreviewed. A teacher still has to check the page mapping and review the answers.

### Hard boundaries

`DEV/backend/tests/test_architecture.py` reads every import and fails CI when one breaks these rules (reasons: [ADR 0001](../../docs/adr/0001-chia-theo-ngu-canh-va-tang.md)):

- `api` and `infrastructure` may import `application`, which may import `domain`. Never the other way round.
- `domain` uses only the standard library. `application` does not import the database driver.
- `grading`, `authoring`, `delivery` and `review` cannot import `tutoring`, the AI part. They ask for explanations through a function that `bootstrap.py` passes in, and it only adds a job row.
- Contexts do not import each other in a circle, and `shared` imports no context.

The test sees imports only. Today the AI code runs inside the API and the worker, with their credentials. **Planned (M5):** a separate AI service with no database or storage credentials, which reaches data only through read-only API tools with a short-lived grant.

## 3. How the seven invariants are enforced

| # | Invariant | Enforcement | Proof |
|---|---|---|---|
| 1 | No answers or results before release | The student DB role has **no grant** on key tables. Review data comes only from a release-gated DB function. Response schemas are allowlists | S3 test scans every student response during an exam |
| 2 | Backend owns scores | `grading` computes a score without I/O and only `delivery` stores it. Neither may import the AI part | `test_architecture.py`. S10 (**planned**) |
| 3 | Server-side authorization | RLS on every tenant table, with identity set per transaction from the session | Cross-tenant test matrix on every endpoint |
| 4 | Never lose saved answers | Upserts ordered by a sequence number per question. Answers after the grace period are kept in `late_answers`. Browser queue in IndexedDB | S1 E2E: a reload keeps every answer |
| 5 | PDF content is untrusted | PDF text goes to the AI as labeled data, without tools. Replies are validated, and an answer in a reply is never used. The review chat withholds a reply with a false quote after asking for a better one once, and the browser shows replies as text, never as HTML | Tests of provider replies, `test_review_chat.py`. S10 red-team set (**planned**) |
| 6 | AI failure cannot affect exams | Explanations are written by the worker, and exam code may not import the AI part | `test_architecture.py`, and the exam E2E runs without a worker or an AI key |
| 7 | No band on course tests | Band rows are constrained by DB to `ielts_standard` tests. No prompt holds a band. The review chat withholds a reply that gives one, with known gaps (issue #188) | S11 across results and statistics, `test_review_chat_table.py` |

## 4. Core backend design

**Data domains**

- Identity: `users`, `user_photos`, `sessions`, `password_resets`, `signup_tickets`, `consents`, `audit_log` (append-only)
- Classes: `classes`, `class_members`, `invites`
- Content: `tests`, `test_assets`, `sections`, `questions`, `page_texts`, `ocr_jobs`
- Delivery: `assignments`, `assignment_recipients`, `attempts`, `attempt_answers`, `late_answers`
- Review: `attempt_comments`, `attempt_error_causes`
- AI: `explain_jobs`. **Planned (M5):** conversations, turns and a quota ledger. Neither chat stores anything today
- Schema `keys`, which students cannot read: `answer_key_versions`, `answer_key_items`, `grading_runs`, `grading_items`, `question_explanations`

**Exam room**

- The server stores `deadline_at` when the attempt starts. The browser only displays a countdown from server time.
- Autosave runs on each answer change (debounced) and at most every 10 seconds, with a per-question sequence number.
- The newest device takes the write lease and the older one is told. This prevents a crashed tab from locking a student out.
- A thread in the API (every 5 seconds) plus a check on each exam and result request auto-submits expired attempts, using a row lock so submission happens once.
- When an attempt may start or be saved is checked in SQL functions ([ADR 0002](../../docs/adr/0002-giu-luat-trong-ham-sql.md)).
- PDF.js keeps passage and question pages mounted, so switching (EXM-09) loses neither scroll position nor typed input.

**Grading**

- `grade_attempt` in `grading/domain/run.py` is a pure, deterministic function implementing BR-02, 03, 04, 19 and D-15, D-20.
- Rules are per-test configuration. The NG and article rules are seeded for the pilot, not hardcoded globally.
- Every accepted spelling is an **explicit variant the teacher enters or approves**, so grading stays exact-match and BR-03 holds.
- Each regrade creates a new immutable `grading_run`. Comments and causes live outside runs, so they survive (S6). A key correction and its regrade are one transaction ([ADR 0003](../../docs/adr/0003-sua-dap-an-va-cham-lai-mot-giao-dich.md)).
- Grading runs in the submit transaction to meet the 5-second target.

**Key entry:** a PDF with a text layer is parsed without AI, which covers the pilot key. A key without one is scanned by the OCR engine, and doubtful answers are flagged. Either way, the teacher approves 100% before publishing.

## 5. AI harness (M5, planned)

Not built: the separate service and the Anthropic loop below stay **planned**. Today there are AI explanations (section 2) and two student chats. Both run in the API process with the providers of section 1 and no tools, require AI consent, are locked while the student has an open attempt, are limited per minute, and store nothing.

- **General chat** (Chatbot page, off unless `AI_CHAT=1`) does not read tests or results.
- **Review chat** (Result page, off unless `AI_REVIEW_CHAT=1`) reads one released attempt of the student. The browser sends only the conversation; the server adds the exam data and checks the reply before it is shown. A reply that fails is asked for once more, unless the first one took over 15 seconds.

| Claude Code concept | Our implementation |
|---|---|
| Agent loop | Manual Messages API loop with step, token and time limits per turn |
| Tools | Small read-only registry, deny by default, allowlisted per assistant and role |
| Skills | Versioned `SKILL.md` folders in the repo. Metadata always loaded, body loaded on demand. Students cannot invoke them |
| Hooks | `PreToolUse`, `PostToolUse`, `PreOutput`, `Stop`. A hook failure **blocks** the action |
| Permissions | Signed grant from the login session, bound to user, attempt, tools and expiry. The model never supplies an ID |
| Sessions | Conversations stored in PostgreSQL, tied to an attempt, append-only |
| Context | Stable prefix for prompt caching. Constraints rebuilt from the DB every turn, so compaction cannot remove them |
| Streaming | SSE from AI service through API to browser, with cancel |
| Observability | `ai_turns` records skill, tools, tokens, cost, latency, outcome and versions |

**MVP tools:** `get_attempt_summary`, `get_question_context`, `get_approved_answer`, `get_teacher_feedback`, `search_passage`, `load_skill`, `cite_passage`.

**Grounding**

- Quotes go through `cite_passage`. The backend checks the quote exists verbatim in the OCR text before showing it (AIB-02).
- Teacher feedback is injected as higher-priority context (AIB-11, S9).
- The backend refuses to issue a grant until results are released, so AI cannot run during an exam (AIB-07).
- Student names and emails are never sent. Emails and phone numbers typed into chat are masked.

**Explanations are generated once per question and stored** (built). An explanation that quotes words the test does not hold is not stored. `npa-ai-gate` writes the page on which the PO grades the explanations of a test ([Cổng AI](../README.md#cổng-ai)). It does not hide them from students, who read them once their result is released, graded by the PO or not. `AI_EXPLANATIONS` does, for all tests at once. `npa-ai-rewrite` deletes chosen AI texts, so students stop seeing them at once, and queues the job that writes them again. Reading stored text has no AI latency, cost or failure risk; live AI is used only for follow-up questions. **Not built yet:** holding explanations back as teacher-only drafts until the gate is passed, and a teacher correcting a stored one.

**Limits:** per-turn, per-user daily and global kill switch. Quota is reserved before the call and reconciled from actual usage. Values are set from M5 measurements.

## 6. Repository layout

```text
DEV/
  frontend/                # React UI
  backend/npa_api/
    shared/                # guard, errors, identity, clock, database and file storage
    grading/               # marking rules and band, pure
    authoring/             # tests, questions, files, answer key, OCR
    delivery/              # assignments, attempts, settling, grading again, release rule
    review/                # results, comments, causes, statistics
    tutoring/              # AI explanations and chats
    classroom/             # classes, members, invites
    identity/              # sign-in, sessions, profile, consent, teacher admin
    migrations/            # SQL schema changes, applied in order
    app.py, bootstrap.py   # build the API, connect the parts
    server.py, worker.py, cli.py   # the four commands
  backend/tests/           # API, database and e2e tests
  docs/                    # architecture, design system, questions for BA
  assets/                  # brand files
  docker-compose.yml
```

Each context has up to four layers, and leaves out the ones it does not need:

| Layer | Holds |
|---|---|
| `domain/` | Rules, in plain Python |
| `application/` | One class per action, and the ports it needs from outside |
| `infrastructure/` | PostgreSQL, file storage, PDF, OCR and AI providers |
| `api/` | Thin endpoints, each with an `@access` rule |

Names follow the glossary in [CONTEXT.md](../../CONTEXT.md). Specs, plans and ADRs are in `docs/` at the repo root. A separate folder for the AI service is **planned**.

`DEV/exam/` stays out of git and Docker images, because it holds a full exam and its answer key.

## 7. Delivery plan

**M1 tasks (done)**

| # | Task | Requirements | Done when |
|---|---|---|---|
| 1 | Python backend project, lint and type checks, test runner, Compose | | One command boots and tests the stack |
| 2 | DB foundation: migrations, roles, RLS, per-transaction identity | NFR-06 | A query without identity returns no rows |
| 3 | Audit log | ADM-04 | App role cannot update or delete entries |
| 4 | Login, logout, password reset, revocable sessions | ACC-01 | A locked user is rejected on the next request |
| 5 | Admin creates and locks teachers | ACC-02, ADM-01 | New teacher sees only their own space |
| 6 | Classes: create, edit, archive | CLS-01 | Archived class rejects new assignments |
| 7 | Invite link/code, join, remove student | ACC-03, CLS-02, CLS-03 | Expired or disabled code is rejected |
| 8 | 18+ gate and per-purpose consent | ACC-04, LGL-03, LGL-08 | AI purpose stays off without consent, with evidence stored |
| 9 | Web shell in Vietnamese: auth, teacher classes, student join | NFR-08, NFR-09 | Full invite flow works in a browser |
| 10 | Cross-tenant test suite | M1 exit | Teacher B gets no data from Teacher A on any endpoint |

**Later milestones** (state: [STATUS.md](../../docs/process/STATUS.md))

- **M2:** upload pipeline, page mapping, structure, key entry and scan, OCR, approval, publish.
- **M3:** assignments, exam room, autosave, auto-submit, grading, results (S1–S5, S11, S13, S14).
- **M4:** teacher review, error causes, statistics, backups with a restore drill (S6, S7, S12, S15). First real exam possible.
- **M5:** harness, Reading skill, explanations, 40-question gate, red-team set (S8–S10).
- **M6:** pilot, after the legal check.

## 8. Issues for BA and PO

| # | Issue | Blocks | Recommendation |
|---|---|---|---|
| 1 | **Hosting abroad also moves personal data abroad.** The handoff treats cross-border transfer as an AI issue at M6, but a foreign database would trigger it at the first real exam (M4) | M4 | Host DB and files in Vietnam, or get the lawyer's answer before M4 |
| 2 | **OQ-09 is still open:** answers not synced when time runs out | M3 | Accept for 30 seconds after deadline. Keep later arrivals ungraded and visible to the teacher |
| 3 | **"AI reviews immediately" (D-14) can conflict with a later release time (ASG-04) and with retakes**, since it would reveal answers early | M3 | AI unlocks only at release. With retakes, release after the last attempt or the deadline |
| 4 | **Starting close to the due time is undefined:** full duration, or cut off at the due time? | M3 | Deadline is the earlier of start + duration and the due time |
| 5 | **Quote checks trust the OCR.** An OCR error can make a false quote pass or a true quote fail | M5 | Teacher proofreads OCR per passage before AI goes live |
| 6 | **Consent and upload terms text** is needed from PO or lawyer | Real users (M4) | Use clearly marked placeholders in development |
| 7 | `Y`/`N` shorthand for Yes/No/Not Given is unspecified | M3 | Treat it the same as `T`/`F` |
| 8 | Docs cite `DEV/exam/Reading_...pdf`, but the file is in `DEV/exam/exam/` | None | BA corrects the path |

Under the handoff rules, Dev does not decide items 1–7.

## 9. Verification

- **Every task:** typecheck, lint, unit and integration tests against real PostgreSQL.
- **M1 exit:** browser E2E of admin → teacher → class → invite → student join, plus the cross-tenant suite.
- **Grading:** all 24 cases from `PILOT_EXAM_KEY.md` section 3, a 40/40 submission, and determinism tests.
- **Invariants:** each row in section 3 has automated tests. The browser E2E tests are run by hand, not in CI.
- **AI (M5):** PO scores all 40 explanations, and the S8–S10 red-team set must pass before students see AI output.
