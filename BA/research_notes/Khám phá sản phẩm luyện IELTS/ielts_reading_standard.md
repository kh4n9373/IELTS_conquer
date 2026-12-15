# IELTS Reading Official Standard: Product-Domain Research Notes

Current as of 2026-11-21.

**Evidence labels**
- **VERIFIED**: read on the fetched page of an official IELTS partner (ielts.org, Cambridge).
- **VERIFIED (excerpt)**: stated on an official partner URL, but seen only through search-result extraction. The full page could not be opened (IDP returned HTTP 403; the British Council pages timed out). Re-check by hand before freezing a domain rule.
- **ASSUMPTION**: a proposed working rule for the product. It is not an official rule.
- **HYPOTHESIS**: a plausible reading of the evidence that remains unconfirmed.

Official format pages carry no publication date (footer "©2026" only), so their effective dates cannot be established.

## 1. What is the official structure of IELTS Reading for Academic and General Training?

### Takeaway
Both modules have 3 sections, 40 questions, 60 minutes and 1 mark per correct answer. They differ in text sources, section composition and total length. Reading has no extra transfer time in either delivery mode.

### Cited Findings

| Attribute | Academic | General Training | Label |
|---|---|---|---|
| Time | 60 min | 60 min | VERIFIED: [Academic](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-reading), [GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading) |
| Questions | 40 | 40 | VERIFIED: same pages |
| Sections | 3 | 3, increasing difficulty | VERIFIED: same pages |
| Total text length | 2,150–2,750 words | 2,150–2,375 words | VERIFIED: same pages; [Cambridge](https://www.cambridgeenglish.org/exams-and-tests/ielts/test-format/) agrees |
| Marking | 1 mark per correct answer; band 1–9 in whole or half bands | Same | VERIFIED: same pages |

- **VERIFIED** Academic texts come from books, journals, magazines, newspapers and online resources. They are written for a non-specialist audience on topics of general interest to undergraduate or postgraduate students — [IELTS Academic](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-reading)
- **VERIFIED** Academic styles are narrative, descriptive or discursive/argumentative. At least one text contains detailed logical argument. Texts may include diagrams, graphs or illustrations, and technical terms come with a simple dictionary definition — [IELTS Academic](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-reading)
- **VERIFIED** GT Section 1 has two or three short texts or several shorter texts on everyday topics (notices, advertisements, timetables) — [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading)
- **VERIFIED** GT Section 2 has two work-related texts (job descriptions, contracts, staff development, training materials) — [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading)
- **VERIFIED** GT Section 3 has one long general-interest text, generally descriptive and narrative — [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading)
- **VERIFIED (excerpt)** Answers must be transferred within the 60 minutes, with no extra transfer time — [British Council](https://takeielts.britishcouncil.org/what-is-ielts/how-it-works/test-format/reading)
- **VERIFIED (excerpt)** Computer-delivered Reading is also 60 minutes with no extra transfer time, and its passages, question types and scoring match the paper test — [IDP Nepal](https://ielts.idp.com/nepal/about/which-test-do-i-take/ielts-on-computer/reading-preparation)

### Inferences
- **ASSUMPTION** Model one 60-minute countdown for the whole Reading test, with no transfer phase.
- **ASSUMPTION** Treat module (Academic/GT) as a required attribute of each test, because section composition and word-length validation differ.

### Gaps
- No official per-section question count was found. The official pages say only 40 in total, so a 13/13/14 split must not be encoded as a rule.
- No official per-section word count or per-section time allocation was found.

## 2. What is the complete official list of Reading question types?

### Takeaway
ielts.org lists 11 types for Academic and 8 for General Training. The GT list groups the completion formats differently and omits three Academic labels, so the product should not assume those types are impossible in GT without checking official GT samples.

### Cited Findings

| # | Official name | Answer format | Academic | GT page |
|---|---|---|---|---|
| 1 | Multiple choice | Choose one, or more if instructed (GT page: one of four options, or a sentence-stem ending) | Yes | Yes |
| 2 | Identifying information (True/False/Not given) | True / False / Not given | Yes | Yes |
| 3 | Identifying writer's views/claims (Yes/No/Not given) | Yes / No / Not given | Yes | Not listed |
| 4 | Matching information | Match items to lettered paragraphs/sections; reuse only if stated | Yes | Yes |
| 5 | Matching headings | More headings than sections; no heading used twice | Yes | Yes |
| 6 | Matching features | Match statements to options; some may be unused, reuse if stated | Yes | Yes |
| 7 | Matching sentence endings | Choose the best ending from a list with extra endings | Yes | Not listed |
| 8 | Sentence completion | Words from the text, within a word limit | Yes | Merged into #9 |
| 9 | Summary/note/table/flow chart completion | Words from the text within a limit, or chosen from a word list | Yes | Yes (named "Summary/note/sentence/table/flow chart completion") |
| 10 | Diagram label completion | Words from the text, within a word limit | Yes | Yes |
| 11 | Short-answer questions | Words or numbers from the text, within a word limit; GT page says answers follow text order | Yes | Yes |

Table sources (**VERIFIED**): [IELTS Academic](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-reading), [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading). [Cambridge](https://www.cambridgeenglish.org/exams-and-tests/ielts/test-format/) also states 11 Academic and 8 GT types.

- **VERIFIED** The number of questions per type is variable — [IELTS Academic](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-reading)

### Inferences
- **HYPOTHESIS** The GT list may be a simplified description rather than a ban on Yes/No/Not given and Matching sentence endings. Check official GT sample tests before setting a restriction.
- **ASSUMPTION** Store the official type and the answer-input behavior as separate attributes, since one official type (for example #9) can be either typed or chosen from a list.

### Gaps
- Official order of question types and per-test distribution are not published in the sources reviewed.
- The official GT sample PDF could not be opened (timeout): [British Council sample](https://takeielts.britishcouncil.org/sites/default/files/general_training_reading.pdf).

## 3. What are the official marking rules?

### Takeaway
Officially confirmed: 1 mark per correct answer, word-limit overrun loses the mark, hyphenated words count as one word, contractions are not tested, and misspelling is marked wrong. No official source was retrieved for T/F abbreviations, British/American variants, number formatting or multiple-answer scoring, so these are open decisions.

### Cited Findings

| Rule | Finding | Label and source |
|---|---|---|
| Mark value | Each correct answer receives 1 mark | VERIFIED: [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail) |
| Word limit | Exceeding the limit loses the mark | VERIFIED: [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading) |
| Word-limit wording | Example: "NO MORE THAN TWO WORDS AND/OR A NUMBER" | VERIFIED: [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading) |
| Hyphenated words | Count as one word (e.g. "check-in") | VERIFIED: [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading) |
| Contractions | Contracted words are not tested | VERIFIED: [IELTS GT](https://ielts.org/take-a-test/test-types/ielts-general-training-test/ielts-general-training-format-reading) |
| Spelling | Incorrect spelling makes the answer wrong | VERIFIED (excerpt): [IDP](https://ielts.idp.com/prepare/article-avoid-scoring-zero-ielts-reading-listening). Consistent with [Cambridge](https://www.cambridgeenglish.org/exams-and-tests/ielts/test-format/): "you will lose marks for incorrect spelling and grammar" |
| Capitals | All answers may be written in BLOCK CAPITALS in Listening and Reading | VERIFIED (excerpt), blog source: [British Council](https://takeielts.britishcouncil.org/blog/capital-letters-in-english-common-errors-and-how-to-fix-them) |
| Blank answers | Earn no mark | VERIFIED (excerpt): [IDP](https://ielts.idp.com/egypt/results/scores/reading) |

### Inferences
- **ASSUMPTION** Compare typed answers case-insensitively, since block capitals are permitted.
- **ASSUMPTION** Count a hyphenated compound as one word when validating word limits.
- **ASSUMPTION** Until official evidence is found, require authors to list every accepted variant per question. Do not auto-accept British/American spelling, plurals or number forms.
- **ASSUMPTION** Have learners select True/False/Not given (and Yes/No/Not given) rather than type them on computer-style practice. This avoids the unresolved abbreviation question.
- **HYPOTHESIS** Each item in a "choose TWO" set may carry its own mark, because the test totals 40 marks across 40 questions. This is not confirmed by a source reviewed.

### Gaps
- **T/TRUE abbreviations:** no official ruling found. Search returned only tutoring material and a video, none used here. Do not state either "accepted" or "rejected" as official.
- **British/American spelling:** no official Reading statement found.
- **Numbers:** no official rule found on digits versus words, or on how a number counts toward the limit beyond the "AND/OR A NUMBER" wording.
- **Multiple-answer items:** no official rule found on per-item marks, partial credit or answer order.
- **Negative marking:** no explicit official statement was retrieved.

## 4. What are the official raw-score-to-band conversions, and how does overall rounding work?

### Takeaway
ielts.org publishes only four anchor points per module, and states that the marks needed **vary slightly by test version**. There is no fixed official full 0–40 table, so any practice-app band must be labeled an estimate.

### Cited Findings

Official anchor points (**VERIFIED**: [IELTS scoring in detail](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)):

| Raw marks out of 40 | Academic band | General Training band |
|---|---|---|
| 15 | 5 | 4 |
| 23 | 6 | 5 |
| 30 | 7 | 6 |
| 35 | 8 | 7 |

- **VERIFIED** "The precise number of marks needed to achieve these band scores will vary slightly from test version to test version." — [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED** "It is usual that a greater number of questions must be answered correctly on a General Training Reading test to secure a given band score." — [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED** "The overall band score is the average of the four section band scores rounded to the nearest half band." — [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED** "If the average of the four sections ends in .25, the overall band score is rounded up to the next half band, and if it ends in .75, the overall band score is rounded up to the next whole band." — [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED** Official examples: 6.25 → 6.5; 3.875 → 4.0; 6.125 → 6.0 — [IELTS scoring](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **Conflict flagged:** a search summary said GT "generally needs fewer" correct answers. This contradicts the official statement and the anchor table above. Use the official direction: GT needs **more** correct answers for the same band.
- **Conflict flagged:** IDP regional pages carry fuller charts, described in search extraction as averages that may vary between tests, with boundaries differing by about a mark between pages — [IDP Egypt](https://ielts.idp.com/egypt/results/scores/reading), [IDP South Africa](https://ielts.idp.com/southafrica/results/scores/reading). These pages could not be opened, so their values are not reproduced here.

### Inferences
- **ASSUMPTION** Show practice results as "estimated band", and keep the conversion table versioned and configurable per module.
- **ASSUMPTION** Any band between the official anchors needs a product-owned table, with its source recorded.

### Gaps
- No complete official 0–40 conversion table was retrieved.
- The conversion method per test version (equating) is not published in the sources reviewed.
- Treatment of band 0 / non-attempt was not confirmed. The Reading format pages describe bands 1–9.

## 5. What does computer-delivered IELTS offer in Reading, and what recent format changes apply through 2026?

### Takeaway
The partners state that IELTS moved away from paper from mid-2026, with timing varying by market. One Skill Retake exists for computer tests at participating centres. On-screen tools are documented mainly in IDP and British Council preparation content, so the exact interface should be confirmed against the official familiarisation test.

### Cited Findings

**Computer Reading features**
- **VERIFIED (excerpt)** Text can be highlighted and notes added in the passage — [IDP Nepal](https://ielts.idp.com/nepal/about/news-and-articles/article-how-to-use-ielts-on-computer-features-to-your-advantage)
- **VERIFIED (excerpt)** The passage normally sits on one side and questions on the other — [IDP Reading on computer](https://ielts.idp.com/nepal/about/news-and-articles/article-tips-for-ielts-reading-test-on-computer)
- **VERIFIED (excerpt)** Candidates can move forward and back between questions as many times as needed — [British Council](https://takeielts.britishcouncil.org/take-ielts/book/ielts-on-computer)
- **VERIFIED (excerpt)** An on-screen clock sits near the top middle and flashes in the last 10 and 5 minutes of the Reading and Writing tests — [IDP Canada](https://ielts.idp.com/canada/prepare/article-how-computer-delivered-ielts-works)
- **VERIFIED (excerpt)** A notepad is available on the login details sheet — [IDP Oman](https://ielts.idp.com/oman/about/which-test-do-i-take/computer-delivered-ielts)

**Paper status**
- **VERIFIED (excerpt)** From mid-2026, IELTS is no longer offered on paper and all tests are delivered on computer, with exact timelines varying by market — [IDP delivery update](https://ielts.idp.com/about/news-and-articles/article-updates-to-ielts-test-delivery)
- **VERIFIED (excerpt)** Existing paper-based results are unaffected and remain valid for the recommended two-year period — [IDP delivery update](https://ielts.idp.com/about/news-and-articles/article-updates-to-ielts-test-delivery)
- **Unconfirmed, secondary:** blogs cite 27 June 2026 as a final paper date in most markets, and one guide lists 7 May 2026 (Canada) and 22 August 2026 (India) — [IELTS Arena](https://www.ieltsarena.com/blog/ielts-paper-based-test-discontinued-2026), [TestMimic](https://testmimic.com/guides/ielts/paper-based-ielts-discontinued). The official excerpt names no specific day.
- **Unconfirmed, secondary:** one source says Vietnam ended paper-based IELTS in March 2025 — [Vietnam.vn](https://www.vietnam.vn/en/bo-hinh-thuc-thi-ielts-tren-giay-tu-giua-nam-2026)

**One Skill Retake**
- **VERIFIED** The original must be a full IELTS on computer test at a centre offering the retake, and the retake must be sat within 60 days — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake)
- **VERIFIED** One retake is allowed per original test — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake)
- **VERIFIED** It is not available for IELTS Online — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake)
- **VERIFIED** The page cites availability "in over 110 countries" (undated webinar) and advises checking with a test centre — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake)
- **VERIFIED** The new Test Report Form marks the retaken skill and shows the original three scores. The original form remains valid, and retake results arrive in 3–5 days — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake)
- **Conflict flagged (UKVI):** ielts.org says UKVI accepts the retake for computer tests "in selected locations" — [IELTS for organisations](https://ielts.org/for-organisations/ielts-one-skill-retake). An IDP page was reported as saying it is temporarily unavailable for IELTS for UKVI — [IDP](https://ielts.idp.com/about/ielts-one-skill-retake). Neither statement is dated, so confirm per market.
- **Older source:** the 30 November 2022 article describes the initial limited Australian launch and is superseded for current availability — [IELTS update](https://ielts.org/news-and-insights/update-on-ielts-one-skill-retake)

### Inferences
- **ASSUMPTION** Make the computer-delivered experience the primary simulation mode, given the mid-2026 move away from paper.
- **ASSUMPTION** Keep paper-specific behavior out of the core rules, but retain the format-neutral 40-question scoring model.
- **HYPOTHESIS** Paper may persist in limited or special circumstances (for example, access arrangements). No official source reviewed confirms or rules this out.

### Gaps
- **Drag and drop:** no official confirmation retrieved for Reading.
- **Review/flag-for-review control:** no official description retrieved. Only forward/back navigation is supported above.
- **Devices and conditions:** official hardware, keyboard, browser and test-centre specifications were not retrieved.
- **Exact current paper status by country at November 2026:** not confirmed. The main official page returned HTTP 403.
- **Other format changes through 2026:** no official change to Reading structure, question count or timing was found, but this is absence of evidence rather than an official statement of no change.
