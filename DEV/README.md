# PANXG English: application code

Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Open questions for BA and PO: [docs/BA_QUESTIONS.md](docs/BA_QUESTIONS.md).

## Where things live

```text
DEV/
  frontend/                 React and TypeScript UI
    src/
      main.tsx              entry point and route table
      app/                  app shell, role gate, signed-in session
      components/           shared UI components
      lib/                  API client, messages, motion helpers
      pages/                one file or folder per screen
      styles/               global styles
  backend/                  Python API and worker
    npa_api/
      shared/               request guard, input types, identity, errors, clock, database and file storage
      grading/              marking rules and band, no database or network
      authoring/            tests, questions, files, JSON import, answer key and OCR
      delivery/             assignments, attempts, settling and grading again
      review/               results, comments, causes and statistics
      tutoring/             AI explanations and chat
      classroom/            classes, members and invites
      identity/             sign-in, sessions, profile, consent and teacher admin
      migrations/           SQL schema changes, applied in order
      app.py                builds the FastAPI app
      bootstrap.py          connects use cases to the database and to each other
      server.py, cli.py     run the API, migrate, create an admin, print a password link, write the AI gate page
      worker.py             runs OCR and explanation jobs in the background
      testing.py            throwaway test databases
      pilot_check.py        readiness count of the pilot test, never an answer
    tests/                  API and database tests
    tests/e2e/              browser flow
  ocr/                      reads scans with MinerU, in a Python environment of its own
  docs/                     architecture, design system (specs and plans: ../docs/)
  assets/                   brand files such as the logo
  exam/                     full exam and answer key, never committed
  deploy/                   the whole app in containers behind HTTPS, as on a server
  docker-compose.yml        local PostgreSQL, and MinIO for file storage
```

Each folder from `grading/` to `identity/` is one context, split into the layers it needs: `domain/` (rules), `application/` (use cases), `infrastructure/` (SQL and outside services) and `api/` (endpoints). `tests/test_architecture.py` fails when a file sits elsewhere or imports in the wrong direction.

To add a screen, create it in `frontend/src/pages/` and register it in `main.tsx`.

To add an API area:

1. Pick the context it belongs to and follow the files of `backend/npa_api/delivery/`.
2. Give every endpoint an `@access` rule; without one the app does not start. New error codes go in `DOMAIN_ERRORS` in `shared/api/http.py`.
3. Connect the use cases in `bootstrap.py`. In `app.py`, put them on `app.state` and add the module to the router list.
4. Add the endpoint to `tests/test_tenant_matrix.py` and `tests/test_guard_contract.py`.

## Run locally

Requires Python 3.13+, [uv](https://docs.astral.sh/uv/), Node 24+ and Docker.

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD and the matching URLs
npm install
(cd backend && uv sync)
docker compose --env-file .env up -d db
set -a; source .env; set +a

(cd backend && uv run npa-migrate)        # also gives npa_app the password APP_DB_PASSWORD
(cd backend && ADMIN_EMAIL=you@example.com ADMIN_PASSWORD='at-least-12-chars' uv run npa-create-admin)

(cd backend && RELOAD=1 uv run npa-api)   # http://127.0.0.1:3000
npm run dev:web                           # http://localhost:5173
```

The API works without the settings that are empty in `.env.example`: uploads and the chat then answer 503, the [AI parts for students](#ai-switches) are off, and Google sign-in is hidden.

To read uploaded files, and to write explanations when `AI_EXPLANATIONS=1`, set the `S3_*` and `GEMINI_API_KEY` values, [install MinerU](#read-scans-on-this-machine), load `.env` again and start storage and the worker. Without the settings the worker does not start. Without MinerU it reads only PDFs with a text layer, and scans wait. **The worker sends the text of queued files and tests to Gemini and Groq, which costs money.**

```bash
docker compose --env-file .env --profile storage up -d
(cd backend && uv run npa-worker)
```

### Run it like a server

`deploy/compose.yml` builds and runs the web pages, the API, PostgreSQL and file storage behind one HTTPS address. It has its own containers, volumes and ports, so it does not touch the development database. It needs Docker only. Its worker runs once `GEMINI_API_KEY` and `READER_DB_PASSWORD` are set (the scripts in `deploy/` enable `--profile worker` for it), and reads only PDFs with a text layer ([ADR 0006](../docs/adr/0006-may-chu-tu-doc-pdf-co-lop-chu.md)). Scans need `deploy/worker.sh`, on a Mac: it reaches the server through SSH ([ADR 0005](../docs/adr/0005-worker-o-may-mac-qua-ssh.md)) and takes nothing from `DEV/.env`. How to set it up: section 13 of the guide below.

**On a real server**, follow [deploy/HUONG_DAN.md](deploy/HUONG_DAN.md) (Vietnamese) instead: `setup.sh` installs, `update.sh` takes the newest `main` (`auto-update.sh` does it after every merge, once its timer is on), `rollback.sh` goes back one version, `backup.sh` runs every night, `restore-drill.sh` proves that a backup can be restored, `new-passwords.sh` replaces every password after a leak. The lines below are for trying it on this machine.

```bash
cp deploy/.env.example deploy/.env        # then fill the four secrets: openssl rand -hex 24
docker compose -f deploy/compose.yml up -d --build --wait
ADMIN_EMAIL=you@example.com ADMIN_PASSWORD='at-least-12-chars' \
  docker compose -f deploy/compose.yml run --rm -e ADMIN_EMAIL -e ADMIN_PASSWORD migrate npa-create-admin
deploy/smoke.sh                           # checks the running copy, one line per check
```

Open https://localhost:8443. The browser warns about the certificate, because on `localhost` Caddy signs it itself.

- Use a terminal in which `DEV/.env` is not loaded: a value already set there wins over `deploy/.env`.
- When the start stops at `check-settings`, `docker compose -f deploy/compose.yml logs check-settings` says which setting is wrong. When it stops at `migrate`, look at the log of `migrate` in the same way.
- AI explanations and the Chatbot stay off until `AI_EXPLANATIONS=1` and `AI_CHAT=1` are in `deploy/.env` ([AI switches](#ai-switches)). After a change, run the `up` line again.
- To use other ports, change `HTTP_PORT` and `HTTPS_PORT`, and the port in `PUBLIC_URL`.
- `docker compose -f deploy/compose.yml down` keeps the data. With `-v` it deletes the database and every file.

**Someone cannot sign in and gets no email:** print a link that sets a password, and send it to that person yourself. It also works for a teacher you just created and for an admin.

```bash
docker compose -f deploy/compose.yml exec api npa-password-link hocvien@example.com
```

- The link follows the rules of "Quên mật khẩu": it works once, for 1 hour, and replaces older links. Setting the password signs that person out everywhere. Whoever has the link can set the password, so send it privately.
- An account that does not exist, is locked or waits for approval gets no link, and stays as it is.
- Use `exec`, not `run`: Docker keeps the output of `run` in a log, so the command refuses there.

### Read scans on this machine

Scanned files are read with [MinerU](https://github.com/opendatalab/MinerU): the file stays on this machine and reading is free. The page text of a test still goes to Gemini, which costs money. Without MinerU the worker leaves scans in the queue and still reads PDFs with a text layer; the API and the web app do not need it. Why: [ADR 0004](../docs/adr/0004-doc-de-scan-bang-mineru-tren-may.md).

It needs a Mac with Apple silicon, about 3 GB of disk and 6 GB of free memory. Install it once, from `DEV/`:

```bash
cd ocr && uv sync --locked
MINERU_HOME="$PWD/home" uv run mineru-kit models download --tier standard --source huggingface   # 1.6 GB
(cd home/models && shasum -a 256 -c ../../models.sha256)
cd ..
```

Every line of the last check must end in `OK`. If one does not, do not use the models: they are not the ones that were tested. Then start the worker.

- Run one worker on a machine, and expect about 16 seconds a page. A scan of more than 30 pages is refused at once: at the 16 to 19 seconds a page measured on an M1 Pro, 30 pages take up to 9.5 of the 10 minutes a file may take. On a slower machine a shorter file can run out of time too.
- Ctrl+C lets the file being read finish first, which can take 10 minutes.
- In a drawing, only the question numbers are reliable. Its questions get an empty text, which the teacher fills in.
- Known misreadings: `3½` can become `31⁄2`, and a framed list of only two rows can lose its letters.

After a new version of MinerU or of its models, write `models.sha256` again and run the test on the real program. CI does not run it:

```bash
(cd backend && uv run pytest -o addopts='' -m mineru tests/test_mineru.py)
```

### AI switches

Three settings open the AI parts for students. Each is off unless its value is exactly `1`, also when the Groq and Gemini keys are set. They are read at start, so load `.env` again and restart after a change. Reading questions from an uploaded file is not one of them.

| Setting | Read by | When it is off |
|---|---|---|
| `AI_EXPLANATIONS` | API, worker and `npa-ai-rewrite`: give all the same value | No explanation is asked for or written, and jobs that already wait stay where they are. Students see none, not even stored ones. Teachers still see the stored ones |
| `AI_CHAT` | API | The Chatbot is not in the menu or on the home page, `/chatbot` leads to the home page, and `POST /api/chat` answers 503 |
| `AI_REVIEW_CHAT` | API | See below |

**An `.env` from before these switches has explanations and the Chatbot off.** To keep them, add `AI_EXPLANATIONS=1` and `AI_CHAT=1`. Jobs that wait are then written, which costs money.

`AI_REVIEW_CHAT` lets students ask the AI about their own released result, on the Result page. It is off by default: the page then says that this part is not open yet. **Set it to `1` only after the AI gate is passed** (section [Cổng AI](#cổng-ai) below). It also needs `GROQ_API_KEY` or `GEMINI_API_KEY`. The API reads these settings at start, so load `.env` again and restart it after a change.

When it is on, each question a student asks sends this to Groq, or to Gemini when Groq is not set or fails:

- the conversation on that page, at most 20 messages, with the student's name, emails and phone numbers masked (a given name typed in lowercase is not caught, issue #180);
- the questions asked about (at most 3): text, options, approved answer, the student's answer, the teacher's comment and cause, the AI explanation (only with `AI_EXPLANATIONS=1`);
- the passages of those questions, and which questions of the attempt were right or wrong.

When the reply has a false quote or a band, the student does not see it. The server sends the same again, once, with that reply and what was wrong with it. A student may wait up to 55 seconds, so a proxy in front of the API must allow at least 60.

Nothing of it is stored here. The student must have agreed to AI use and have no attempt in progress.

### APP_ENV

- **Empty or `development`:** password and activation links are printed in the API log.
- **`production`, or any other value (so a typo is safe):** cookies are secure, forwarded headers are trusted from `FORWARDED_ALLOW_IPS`, and no password link is ever logged.

**A server must set `APP_ENV=production`**; left empty, it prints the links (unless `SMTP_*` is set).

### Mail

Password links go out over SMTP when `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER` and `SMTP_PASSWORD` are all set: port 587 with STARTTLS or 465 with TLS, always with a checked certificate and never in plain text. With only some of them the API does not start, and says which is missing. Gmail with an app password: [deploy/HUONG_DAN.md](deploy/HUONG_DAN.md), section 6. `npa-test-mail <email>` sends one mail and says what is wrong.

- "Forgot password" answers before the link is made and sent, so neither the answer nor its time tells whether an email has an account. Each mail has its own thread, so when it arrives tells nothing about the emails asked for before it. A failed mail is logged by the type of its error and not tried again: the person asks again. A stop waits 5 seconds for the last mails, and logs how many were lost.
- An account gets one mail an hour from "Forgot password", which is how long its link works, and can ask again five minutes after a mail that failed. All accounts together get 25 to 40 mails in six hours (drawn at random, see `mail_limit.py`), so Gmail still sends the mails to new teachers. The answer stays 204 and the log says when the total is reached. Both counts are in memory: a restart clears them. This also holds in development.
- Creating a teacher waits for the mail, and `activationSent` says whether the mail server took it.

Without these settings, mail is off in production. The API starts, logs one warning, and sign-in with a password or Google works. "Forgot password" answers 503 `mail_unavailable` for every email, and a new teacher account is created with `activationSent: false`: that teacher can sign in with Google, or with a password after [`npa-password-link`](#run-it-like-a-server).

## Cổng AI

CEO chấm Lời giải thích của cả Đề pilot trước khi bật Hỏi AI cho học viên (mục 7 của [BA/MVP_PLAN.md](../BA/MVP_PLAN.md)). Làm theo thứ tự. Mọi lệnh chép vào Terminal đang mở ở thư mục `DEV/`, máy đã cài theo mục [Run locally](#run-locally).

> **Đọc trước bước 2: khi `AI_EXPLANATIONS=1`, học viên không phải chờ CEO chấm.** Học viên được giao Đề đọc được Lời giải thích trên trang Chi tiết ngay khi kết quả của họ được Công bố, dù CEO đã chấm hay chưa, Đạt hay chưa đạt. Để trống `AI_EXPLANATIONS` (mặc định) thì học viên không thấy Lời giải thích nào, nhưng AI cũng không viết, nên bước 2 và 3 cần bật. Sau bước 3 có thể để trống lại và chạy lại API để chấm khi học viên chưa đọc được; bước 4 đến 6 vẫn làm được. `AI_REVIEW_CHAT` chỉ bật hoặc tắt phần Hỏi AI. Muốn chấm trước khi có học viên thật đọc thì ở bước 2 chỉ giao cho một Lớp có tài khoản học viên thử.

1. **CEO quyết định có gửi nội dung đề thật cho AI hay không.** Viết Lời giải thích là gửi bài đọc, câu hỏi và đáp án cho Groq hoặc Gemini. Các câu chưa có lời đáp nằm ở mục "When data leaves the machine" và "Unconfirmed" của [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Chưa quyết thì dừng ở đây.
2. Đặt `AI_EXPLANATIONS=1` trong `.env`, nạp lại `.env` và chạy lại API. Xuất bản Đề và giao cho một Lớp có ít nhất một học viên. Việc giao Đề xếp hàng viết Lời giải thích. Trước khi xuất bản, xem câu nào chưa có nội dung chữ: xuất bản rồi thì không sửa câu hỏi được nữa.
3. Chạy worker để AI viết. **Bước này tốn tiền**, và worker cũng đọc mọi file đề đang chờ rồi gửi phần chữ cho Gemini. Trong `.env` phải có `AI_EXPLANATIONS=1`, nếu không worker chỉ đọc file đề và in `AI explanations are off`. Cũng phải có đủ các giá trị `S3_*` và `GEMINI_API_KEY`, thiếu thì worker dừng ngay và in tên giá trị còn thiếu. Máy cũng phải cài MinerU theo mục [Read scans on this machine](#read-scans-on-this-machine).

   ```bash
   set -a; source .env; set +a
   docker compose --env-file .env --profile storage up -d
   (cd backend && uv run npa-worker)
   ```

   Worker chạy mãi và không báo khi viết xong. Để nó chạy, mở một Terminal khác ở `DEV/` để làm bước 4, chạy lại lệnh ở đó để xem số câu "chưa có". Worker chỉ lưu khi đã hỏi xong cả Đề, nên số này đứng yên rồi mới giảm một lần: đừng dừng worker giữa chừng. Xong thì dừng bằng Ctrl+C.

   Nếu Terminal của worker in `explain job …: …, 3 questions still without an explanation` thì còn 3 câu chưa viết được, các câu khác đã lưu. Worker tự viết lại riêng các câu đó, thường sau 1 phút rồi sau 5 phút, tổng cộng tối đa ba lần, nên cứ để nó chạy. Lần nào không viết thêm được câu nào thì dòng chỉ là `explain job …: bad_reply` (hoặc mã lỗi khác), không có số câu. In dòng `explain job …` lần thứ ba, hoặc hơn 10 phút mà số "chưa có" không giảm, thì xem "Câu chưa có" ở dưới.
4. Tạo trang chấm. Mã Đề là phần sau `/tests/` trên thanh địa chỉ khi mở Đề. Lệnh chỉ đọc dữ liệu, không gọi AI.

   ```bash
   set -a; source .env; set +a
   (cd backend && uv run npa-ai-gate <mã Đề>)
   ```

5. Mở file mà lệnh in ra bằng trình duyệt, đọc và chấm từng câu. **Mỗi lần chạy lại lệnh ở bước 4, phải tải lại trang đang mở:** trang không tự đổi, vẫn báo và chép kết quả của nội dung cũ. Trang tự báo Đạt, hoặc còn thiếu điều kiện nào.
6. Bấm **Chép kết quả** rồi dán vào issue. Kết quả chỉ có mã Đề, số lượng và số câu, không có tên Đề.
7. Khóa Groq miễn phí đang dùng chỉ được gọi 100 lần một ngày; hết thì câu hỏi chuyển sang Gemini.
8. Chỉ sau đó mới sửa dòng `AI_REVIEW_CHAT=` trong `.env` thành `AI_REVIEW_CHAT=1`. Bấm Ctrl+C ở Terminal đang chạy API, rồi cũng ở đó nạp lại `.env` và chạy lại API:

   ```bash
   set -a; source .env; set +a
   (cd backend && RELOAD=1 uv run npa-api)
   ```

### Khi trang báo "Chưa đạt"

Giữ `AI_REVIEW_CHAT` trống, tức là chưa mở Hỏi AI. Tùy lý do trang nêu:

- **Chưa chấm:** chấm nốt.
- **Chưa có Lời giải thích:** xem "Câu chưa có" ở dưới.
- **Mâu thuẫn, vì đáp án đã duyệt sai:** mở Đề, vào bước "Duyệt đáp án", bấm **Sửa đáp án**. AI viết lại Lời giải thích của câu đó khi worker chạy. Các bài đã nộp được chấm lại, học viên đã có kết quả thấy điểm mới ngay. Đáp án đang đúng thì không đổi.
- **Lời giải thích sai, mâu thuẫn hoặc trích dẫn không có trong đề, còn đáp án đúng:** bắt AI viết lại câu đó, xem [Viết lại vài câu](#viết-lại-vài-câu) ở dưới. Giao thêm Đề hay chạy lại worker thì không viết lại câu này.
- **Học viên thật đang được giao Đề đó:** nếu chưa ai bắt đầu làm thì bấm **Hủy bài giao** được. Đã có người bắt đầu thì không hủy được, và họ đọc được cả Lời giải thích sai khi kết quả được Công bố, trừ câu đã cho viết lại.

Cần biết:

- **Bài chấm chỉ nằm trong trình duyệt đã dùng, trên máy đó.** Đổi trình duyệt hoặc xóa dữ liệu trình duyệt là mất. Kết quả đã chép là bản lưu duy nhất ở nơi khác.
- File có đề và đáp án, nằm trong `DEV/exam/ai-gate/` mà git bỏ qua. Không gửi file này cho ai.
- **Câu "chưa có" vì không có nội dung chữ:** trang ghi "Câu này chưa có nội dung chữ trong hệ thống". AI bỏ qua câu này, nên làm lại bao nhiêu lần vẫn "chưa có" và trang không thể báo Đạt cho tới khi câu có chữ. Đề còn là bản nháp thì điền ở bước "Câu hỏi". Đề đã xuất bản thì câu hỏi bị khóa, phải tạo Đề mới có đủ chữ.
- **Câu "chưa có" vì lý do khác:** AI chưa viết, đáp án đã sửa sau khi viết, AI bị cắt giữa chừng, hoặc bản AI viết có trích dẫn sai nên không được lưu. Hai lý do cuối thì worker đã tự hỏi lại, riêng câu còn thiếu, và thôi sau ba lần. Câu đã có không bị viết lại. Để viết lại, khi worker đang chạy, mở trang Chi tiết của một bài đã có kết quả (tối đa một lần mỗi giờ) hoặc giao Đề thêm một lần. Sau đó chạy lại lệnh ở bước 4.
- Chạy lại lệnh thì phần chấm cũ còn nguyên, trừ câu có nội dung, bài đọc, đáp án hoặc Lời giải thích đã đổi.
- Đề có ít hơn 40 câu, hoặc ít hơn 4 câu thuộc dạng True/False/Not Given, thì trang và kết quả ghi thêm dòng cảnh báo. Cảnh báo không chặn Đạt. Dòng "Câu mà đáp án đúng là Not Given" là số khác: nó đếm theo đáp án, không theo dạng câu.

### Viết lại vài câu

```bash
set -a; source .env; set +a
(cd backend && uv run npa-ai-rewrite <mã Đề> 12 30)         # chỉ xem trước, không đổi gì
(cd backend && uv run npa-ai-rewrite <mã Đề> 12 30 --yes)   # xóa bản cũ, xếp hàng viết lại
```

Lệnh cần `AI_EXPLANATIONS=1`, nếu không thì từ chối và không xóa gì. Lệnh in tên Đề, các câu và số lần gọi AI tối đa. Lệnh không gọi AI: **worker gọi, và tốn tiền.** Worker chưa chạy thì chạy như bước 3. Worker đang chạy từ trước khi cập nhật code thì phải tắt rồi chạy lại trước khi dùng lệnh.

- **Bản cũ bị xóa hẳn ngay khi có `--yes`.** Từ lúc đó học viên không thấy Lời giải thích của câu này, chỉ thấy là đang viết, tới khi có bản mới. Worker tắt thì cứ chờ như vậy. AI lỗi cả ba lần thì câu đó không có Lời giải thích; làm tiếp như "Câu chưa có vì lý do khác" ở trên.
- Có một câu không viết lại được thì lệnh nêu câu đó và không đổi câu nào: câu không có trong Đề, chưa có Lời giải thích (gồm câu đang chờ viết), Lời giải thích của giáo viên, hoặc câu không có đáp án hay nội dung chữ.
- Câu khác của Đề đang thiếu Lời giải thích hoặc có bản đã cũ cũng được worker viết trong lần này; lệnh in ra số câu đó.
- Viết xong thì chạy lại lệnh ở bước 4, tải lại trang và **chấm lại các câu đó**: điểm chấm bản cũ không tính cho bản có nội dung khác. Bản mới vẫn có thể sai.

## Test

Tests need a PostgreSQL server where the connecting user can create databases and roles. Set `TEST_DATABASE_URL`, which defaults to `postgres://npa_owner@127.0.0.1:54329/postgres`, and allow passwordless local login for `npa_app`.

```bash
cd backend
uv run pytest                                   # database and API
uv run pytest -o addopts='' -m e2e tests/e2e    # browser flow, uses installed Google Chrome
uv run ruff check . && uv run mypy              # lint and types
```

One test file builds the containers of `deploy/`, takes a whole round in Chrome over HTTPS, then breaks the copy and its backups on purpose: settings, migration, database, services, slow requests, damaged backups. It takes about 10 minutes, uses its own ports and removes everything it made. Run it after changing `deploy/` (the scripts of the server are tested in `tests/test_server_scripts.py`, with stand-ins for Docker and the Internet):

```bash
uv run pytest -o addopts='' -m deploy tests/e2e/test_deploy_flow.py
```

Two tests ask the real Groq and Gemini, so they never run with the commands above or in CI. One has 20 questions of an invented exam explained, twice for each provider, and prints which explanations would be stored and why the rest would not. The other checks scenarios S8 to S11 of [BA/MVP_PLAN.md](../BA/MVP_PLAN.md), three times each, on an exam invented for it and a throwaway database, and prints every reply, and how many were shown at once or only after asking again. **Read the replies: the code cannot judge all of them.** A provider without a key, or out of quota, is reported as NOT RUN, and the command fails if nothing ran. They cost a few cents and stop at 80 calls together (`LIVE_MAX_CALLS`). Run them after changing the prompt, a model or a provider, and before setting `AI_REVIEW_CHAT=1`:

```bash
(export $(grep -E '^(GROQ|GEMINI)_' ../.env); uv run pytest -o addopts='' -m live -s --tb=no tests/live)
```
