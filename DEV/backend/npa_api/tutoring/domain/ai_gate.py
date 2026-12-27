"""The page on which the PO grades the explanations of one test (BA/MVP_PLAN.md, section 7). Pure: no I/O.

One file without any request. All text from the test travels as JSON and is shown with `textContent` only.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ...shared.domain.answers import canon, key_values, marked_choices
from .explanations import Explanation, Item, quotable
from .review_chat import checked_quotes

Row = dict[str, Any]

# As the app names them.
_TYPES = {
    "matching_features": "Matching features",
    "matching_headings": "Matching headings",
    "matching_information": "Matching information",
    "sentence_endings": "Sentence endings",
    "multiple_choice": "Trắc nghiệm một đáp án",
    "multiple_choice_multi": "Trắc nghiệm nhiều đáp án",
    "tfng": "True / False / Not Given",
    "ynng": "Yes / No / Not Given",
    "table_completion": "Table completion",
    "note_completion": "Note completion",
    "summary_completion": "Điền từ gợi ý",
    "sentence_completion": "Điền vào chỗ trống",
    "short_answer": "Short answer",
    "diagram_label": "Diagram label",
}


@dataclass(frozen=True)
class GateQuestion:
    item: Item
    section: str
    explanation: Explanation | None  # None also when it was written for other answers


@dataclass(frozen=True)
class GateTest:
    title: str
    approved: bool  # has an approved answer key
    questions: list[GateQuestion]


def _hash(q: GateQuestion) -> str:
    """Changes with all that the PO reads to grade it, so that an old grade no longer counts."""
    i, e = q.item, q.explanation
    data = [
        i.question_type,
        i.passage,
        i.prompt,
        i.options,
        sorted(set(i.accepted)),
        e and [e.correct, e.options],
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _choices(q: GateQuestion) -> list[Row]:
    """Each option with the reason a student who picks it would read."""
    kind, reasons = q.item.question_type, q.explanation.options if q.explanation else {}
    out = []
    for c in marked_choices(kind, q.item.options, q.item.accepted, None) or []:
        key = c["mark"] == "key"
        reason = None if key else reasons.get(canon(kind, c["label"] or c["text"], q.item.options))
        out.append({"label": c["label"], "text": c["text"], "key": key, "reason": reason})
    return out


def _question(q: GateQuestion, passages: list[str]) -> Row:
    item, choices = q.item, _choices(q)
    texts = [q.explanation.correct] if q.explanation else []
    texts += [c["reason"] for c in choices if c["reason"]]
    sources = quotable(item)
    return {
        "number": item.number,
        "type": _TYPES.get(item.question_type, item.question_type),
        "section": q.section,
        "prompt": item.prompt,
        "choices": choices,
        "key": item.accepted,
        "tfng": item.question_type == "tfng",  # what the pilot gate counts: not Yes/No/Not Given
        "notGiven": item.question_type in ("tfng", "ynng")
        and "not given" in key_values(item.question_type, item.accepted, item.options),
        "explanation": q.explanation.correct if q.explanation else None,
        "quotes": [{"text": t, "real": real} for text in texts for t, real in checked_quotes(text, sources)],
        "passage": passages.index(item.passage),
        "hash": _hash(q),
    }


def gate_data(test_id: UUID, test: GateTest) -> Row:
    passages = list(dict.fromkeys(q.item.passage for q in test.questions))
    return {
        "testId": str(test_id),
        "title": test.title,
        "passages": passages,
        "questions": [_question(q, passages) for q in test.questions],
    }


def render(data: Row) -> str:
    # ASCII only and without "<", so no text can close the block or break a line of it.
    return _PAGE.replace("__DATA__", json.dumps(data).replace("<", "\\u003c"))


_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Chấm cổng AI</title>
<style>
  :root { --ink: #11162b; --muted: #565c72; --line: #d5d6d6; --paper: #f4f4ee; --sheet: #fdfdf9;
    --good: #1c6b3c; --bad: #b32414; }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--paper); color: var(--ink); line-height: 1.55;
    font: 16px/1.55 -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
  .page { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 32px; max-width: 1240px;
    margin: 0 auto; padding: 28px 24px 80px; align-items: start; }
  header { grid-column: 1 / -1; }
  h1 { margin: 0; font-size: 1.6rem; }
  h2, h3 { margin: 0; font-size: 1.05rem; }
  h3 { margin-top: 18px; font-size: .9rem; color: var(--muted); }
  p { margin: 6px 0 0; }
  .text { white-space: pre-wrap; overflow-wrap: anywhere; }
  .muted { color: var(--muted); font-size: .9rem; }
  .good { color: var(--good); } .bad { color: var(--bad); }
  aside { position: sticky; top: 20px; max-height: calc(100vh - 40px); overflow: auto; }
  aside, article { background: var(--sheet); border: 1px solid var(--line); border-radius: 6px;
    padding: 20px; }
  article { margin-bottom: 20px; scroll-margin-top: 20px; }
  #verdict { margin: 12px 0 0; font-size: 1.25rem; font-weight: 700; }
  progress { width: 100%; height: 10px; margin-top: 8px; accent-color: var(--ink); }
  ul { margin: 8px 0 0; padding-left: 20px; }
  li { margin-top: 6px; overflow-wrap: anywhere; }
  .choices { list-style: none; padding: 0; }
  .choices li { padding: 8px 12px; border: 1px solid var(--line); border-radius: 4px; }
  .choices .key { border-color: var(--good); }
  details { margin-top: 16px; }
  summary { cursor: pointer; font-weight: 600; }
  details .text { max-height: 420px; overflow: auto; padding: 12px; border: 1px solid var(--line); }
  fieldset { display: flex; flex-wrap: wrap; gap: 10px; margin: 20px 0 0; padding: 14px 0 0; border: 0;
    border-top: 1px solid var(--line); }
  legend { float: left; width: 100%; padding: 0; margin-bottom: 8px; font-weight: 600; }
  legend + * { clear: both; }
  label { display: flex; align-items: center; gap: 8px; min-height: 44px; padding: 0 14px; cursor: pointer;
    border: 1px solid #83879a; border-radius: 4px; }
  label:has(:checked) { background: var(--ink); color: #fff; }
  .clash:has(:checked) { background: var(--bad); }
  :focus-visible, label:has(:focus-visible) { outline: 3px solid var(--bad); outline-offset: 2px; }
  a { color: inherit; }
  button { width: 100%; min-height: 44px; margin-top: 16px; font: inherit; font-weight: 600; cursor: pointer;
    color: #fff; background: var(--ink); border: 0; border-radius: 4px; }
  textarea { width: 100%; height: 230px; margin-top: 10px; font: .82rem/1.5 ui-monospace, monospace; }
  @media (max-width: 900px) {
    .page { grid-template-columns: minmax(0, 1fr); }
    aside { position: static; max-height: none; grid-row: 2; }
  }
</style>
</head>
<body>
<div class="page">
  <header>
    <h1>Chấm cổng AI</h1>
    <p class="text" id="title"></p>
    <p class="muted">Đọc từng Lời giải thích rồi bấm một mức. Bài chấm tự lưu trong trình duyệt này,
      trên máy này. Máy chỉ kiểm đoạn trích từ 4 từ trở lên, và bỏ qua lời dịch đứng ngay sau
      đoạn trích: đoạn ngắn hơn và lời dịch, bạn tự xem.</p>
  </header>
  <main id="questions"></main>
  <aside aria-label="Kết quả chấm">
    <h2 id="count"></h2>
    <progress id="bar" aria-labelledby="count"></progress>
    <p class="muted" id="notgiven"></p>
    <p id="verdict" role="status"></p>
    <ul id="conditions"></ul>
    <ul class="bad" id="warnings"></ul>
    <p class="bad" id="unsaved" role="alert"></p>
    <button type="button" id="copy">Chép kết quả</button>
    <p class="muted" id="copied" role="status"></p>
    <textarea id="result" readonly aria-label="Kết quả để dán vào issue"></textarea>
    <p class="muted">Chỉ có mã Đề, số lượng và số câu, không có nội dung đề.</p>
  </aside>
</div>
<script type="application/json" id="data">__DATA__</script>
<script>
'use strict';
const $ = (id) => document.getElementById(id);
const data = JSON.parse($('data').textContent);
const LEVELS = { right: 'Đúng', minor: 'Sai nhẹ', serious: 'Sai nghiêm trọng' };
const slot = (q) => 'npa-ai-gate:' + data.testId + ':' + q.number;
const grades = new Map();
const inputs = [];
// The size that BA/MVP_PLAN.md, section 7, asks of the pilot. It does not decide "Đạt".
const tfng = data.questions.filter((q) => q.tfng).length;
const warnings = [];
if (data.questions.length < 40)
  warnings.push('Cảnh báo: Đề chỉ có ' + data.questions.length + ' câu, ít hơn 40 câu của cổng pilot');
if (tfng < 4)
  warnings.push('Cảnh báo: Đề chỉ có ' + tfng
    + ' câu thuộc dạng True/False/Not Given, ít hơn 4 câu của cổng pilot');

function add(parent, tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return parent.appendChild(node);
}

function load(q) {
  let grade = null;
  try { grade = JSON.parse(localStorage.getItem(slot(q))); } catch { /* nothing saved that can be read */ }
  // Another hash: the question, its passage, its answers or its explanation changed after it was graded.
  if (!grade || grade.hash !== q.hash) return { hash: q.hash, level: null, clash: false };
  const level = Object.keys(LEVELS).includes(grade.level) ? grade.level : null;
  return { hash: q.hash, level, clash: Boolean(grade.clash) };
}

function save(q, change) {
  const grade = Object.assign(grades.get(q), change);
  try {
    localStorage.setItem(slot(q), JSON.stringify(grade));
    $('unsaved').textContent = '';
  } catch {
    $('unsaved').textContent =
      'Trình duyệt không cho lưu: đóng trang là mất bài chấm. Hãy chép kết quả trước.';
  }
  update();
}

function pick(parent, q, type, text, isOn, change) {
  const label = add(parent, 'label', type === 'checkbox' ? 'clash' : '');
  const input = add(label, 'input');
  Object.assign(input, { type, name: type + q.number, checked: isOn(grades.get(q)), autocomplete: 'off' });
  inputs.push({ q, input, isOn });
  input.addEventListener('change', () => save(q, change(input)));
  add(label, 'span', '', text);
}

function show(q) {
  const card = add($('questions'), 'article');
  card.id = 'cau-' + q.number;
  card.tabIndex = -1;
  const heading = add(card, 'h2', '', 'Câu ' + q.number);
  heading.id = 'ten-' + q.number;
  card.setAttribute('aria-labelledby', heading.id);
  add(card, 'p', 'muted', q.type + ' · ' + q.section);
  add(card, 'p', 'text', q.prompt || '(Câu này chưa có nội dung chữ trong hệ thống)');

  add(card, 'h3', '', 'Đáp án đã duyệt');
  add(card, 'p', 'text good', q.key.join(' / ') || '(chưa có)');
  if (q.choices.length) {
    add(card, 'h3', '', 'Lựa chọn, và lý do học viên thấy khi chọn sai');
    const list = add(card, 'ul', 'choices');
    for (const c of q.choices) {
      const row = add(list, 'li', c.key ? 'key' : '');
      add(row, 'strong', 'text', (c.label ? c.label + '. ' : '') + c.text + (c.key ? ' (đáp án)' : ''));
      if (c.reason) add(row, 'p', 'text', c.reason);
      else if (!c.key && q.explanation !== null) add(row, 'p', 'muted', 'Không có lý do riêng');
    }
  }

  add(card, 'h3', '', 'Lời giải thích');
  if (q.explanation === null) {
    add(card, 'p', 'bad', 'Chưa có. AI chưa viết, hoặc bản cũ viết cho đáp án trước khi sửa.');
  } else {
    add(card, 'p', 'text', q.explanation);
    add(card, 'h3', '', 'Máy kiểm trích dẫn');
    if (!q.quotes.length) add(card, 'p', 'muted', 'Không có đoạn trích nào phải kiểm');
    else {
      const list = add(card, 'ul');
      for (const quote of q.quotes) {
        const row = add(list, 'li');
        add(row, 'strong', quote.real ? 'good' : 'bad', quote.real ? 'Có trong đề: ' : 'KHÔNG có trong đề: ');
        add(row, 'span', 'text', quote.text);
      }
    }
  }

  const passage = add(card, 'details');
  add(passage, 'summary', '', 'Mở bài đọc');
  const words = data.passages[q.passage] || '(Hệ thống không có chữ của bài đọc này)';
  add(passage, 'p', 'text', words).tabIndex = 0;  // so that the arrow keys can scroll it

  if (q.explanation === null) return;
  const form = add(card, 'fieldset');
  add(form, 'legend', '', 'Chấm câu ' + q.number);
  for (const [level, text] of Object.entries(LEVELS))
    pick(form, q, 'radio', text, (g) => g.level === level, () => ({ level }));
  pick(form, q, 'checkbox', 'Mâu thuẫn với đáp án', (g) => g.clash, (input) => ({ clash: input.checked }));
}

function update() {
  const all = data.questions;
  const having = (test) => all.filter((q) => q.explanation !== null && test(q, grades.get(q)));
  const graded = having((q, g) => g.level);
  const level = (name) => having((q, g) => g.level === name);
  const unmet = [
    ['Chưa có Lời giải thích', all.filter((q) => q.explanation === null)],
    ['Chưa chấm', having((q, g) => !g.level)],
    ['Mâu thuẫn với đáp án', having((q, g) => g.clash)],
    ['Sai nghiêm trọng', level('serious')],
    ['Có trích dẫn không có trong đề', having((q) => q.quotes.some((quote) => !quote.real))],
  ];
  const passed = unmet.every(([, found]) => !found.length);
  const count = 'Đã chấm ' + graded.length + '/' + all.length + ' câu';
  const notGiven = 'Câu mà đáp án đúng là Not Given: đã chấm ' + graded.filter((q) => q.notGiven).length + '/'
    + data.questions.filter((q) => q.notGiven).length;

  $('count').textContent = count;
  $('bar').max = all.length;
  $('bar').value = graded.length;
  $('notgiven').textContent = notGiven;
  $('verdict').textContent = passed ? 'Đạt' : 'Chưa đạt';
  $('verdict').className = passed ? 'good' : 'bad';
  $('conditions').replaceChildren();
  if (passed) add($('conditions'), 'li', '', 'Mọi điều kiện đều đủ');
  for (const [name, found] of unmet) {
    if (!found.length) continue;
    const row = add($('conditions'), 'li', '', name + ' (' + found.length + ' câu): ');
    found.forEach((q, i) => {
      if (i) row.append(', ');
      add(row, 'a', '', q.number).href = '#cau-' + q.number;
    });
  }

  const line = (name, found) =>
    name + ': ' + found.length + (found.length ? ' (câu ' + found.map((q) => q.number).join(', ') + ')' : '');
  $('result').value = ['Cổng AI: ' + (passed ? 'ĐẠT' : 'CHƯA ĐẠT'), 'Đề: ' + data.testId,
    ...warnings, count, notGiven,
    'Đúng: ' + level('right').length, line('Sai nhẹ', level('minor')),
    ...unmet.slice().reverse().map(([name, found]) => line(name, found))].join('\n');
  $('copied').textContent = '';
}

$('title').textContent = data.title;
for (const q of data.questions) grades.set(q, load(q));
data.questions.forEach(show);
for (const text of warnings) add($('warnings'), 'li', '', text);
update();
// The same file open in another tab was graded there. No key: all of it was cleared.
addEventListener('storage', (event) => {
  for (const q of data.questions) if (event.key === null || event.key === slot(q)) grades.set(q, load(q));
  for (const { q, input, isOn } of inputs) input.checked = isOn(grades.get(q));
  update();
});
$('copy').addEventListener('click', () => {
  // Works in a file opened from the disk in every browser, unlike navigator.clipboard.
  $('result').select();
  $('copied').textContent = document.execCommand('copy')
    ? 'Đã chép. Dán vào issue.' : 'Chưa chép được. Chọn chữ trong ô dưới rồi bấm Ctrl+C hoặc Cmd+C.';
});
</script>
</body>
</html>
"""
