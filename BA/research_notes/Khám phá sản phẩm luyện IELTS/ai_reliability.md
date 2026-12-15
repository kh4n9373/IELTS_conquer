# AI Reliability for IELTS Product Tasks: Reading Explanations, Answer-Key Extraction, Writing Scoring

Research date: 2026-11-21.

**Labels.** **VERIFIED**: the claim appears in a primary source opened during this research (full text or official abstract page). It means the source says this, not that the result has been replicated or transfers to current models. **ASSUMPTION**: either a claim seen only in a search excerpt (marked "excerpt only") or a product judgement with no direct evidence. **HYPOTHESIS**: a testable inference that the evidence does not yet establish.

**Reading limits.** Koraishi (2024) and ETS RM-23-01 were checked in extracted PDF text. Other opened sources were read through a page-fetch summary, so re-check any figure against the paper before quoting it externally. arXiv papers are preprints unless a venue is stated.

## 1. How accurate are LLMs at explaining Reading mistakes, and what reduces hallucination when an answer key is provided?

### Takeaway
No benchmark was found for the exact task (IELTS passage + official key + learner's wrong answer + explanation). Adjacent evidence suggests a correct key does not guarantee a correct explanation: expect a non-trivial error rate, with explaining why a wrong option is wrong as the weakest area. Grounding helps but must be checked independently, because a citation can look valid without supporting the reasoning.

### Cited Findings
**Accuracy of explanations and feedback**
- **VERIFIED (older model, EMNLP 2023).** On 3,003 rationale subquestions tied to 943 logical reading questions, LLMs struggled with subquestions even when they answered the main question correctly. They were especially weak on subquestions about eliminating incorrect options. — [Kawabata & Sugawara](https://arxiv.org/abs/2311.18353)
- **VERIFIED (workshop paper).** Rationales conditioned on an answer "frequently fail to match reference reasoning, even when the model answers the question correctly." Typical errors are omitted key facts, defective reasoning paths and noisy extra reasoning. — [Sun, ICML 2026 workshop](https://icml.cc/virtual/2026/80451)
- **VERIFIED (GPT-4, statistics, not Reading).** With instructor solutions supplied, about 7% of 2,389 feedback instances contained errors, from minor inaccuracies to conceptually misleading explanations. This is the closest measured base rate for "explain using a supplied key." — [Herklotz et al.](https://arxiv.org/abs/2511.04213)

**Hallucination risk and learner impact**
- **VERIFIED.** LLM explanations can make a wrong answer look right to both humans and LLM evaluators, using reframing, elevated confidence and cherry-picked evidence. — [Ajwani et al.](https://arxiv.org/abs/2405.06800)
- **VERIFIED (math, N = 252, preregistered RCT).** Learners with higher prior knowledge were better at identifying erroneous feedback. The 100%-error condition raised confusion and time on task. It still produced learning gains over no feedback, which the authors tentatively link to learners detecting errors and engaging more deeply. This should not be read as evidence that errors are harmless. — [Steinbach et al., EDM 2025](https://zenodo.org/records/15870127)

**Grounding patterns**
- **VERIFIED (workshop paper).** Supplying supporting evidence substantially improved rationale correctness on HotpotQA/R4C, but the effect was weaker and less consistent on MuSiQue. — [Sun](https://icml.cc/virtual/2026/80451)
- **VERIFIED.** Up to 57% of citations in the tested attributed answers lacked faithfulness: the cited text may support the claim, but the model did not actually rely on it (post-rationalization). — [Wallat et al.](https://arxiv.org/abs/2412.18004)
- **ASSUMPTION (excerpt only).** Faithfulness scores were uniformly high across RAG strategies in one biomedical benchmark, making them an unreliable sole quality signal. — [arXiv 2605.02520](https://arxiv.org/pdf/2605.02520)
- **VERIFIED (abstract, synthetic CS submissions).** Reasoning LLMs were particularly effective at hallucination detection, while zero- and few-shot LLM reviewers showed limited agreement with experts on content quality. — [Qian et al.](https://arxiv.org/abs/2508.05952)

### Inferences
- **HYPOTHESIS.** The riskiest IELTS types will be True/False/Not Given and Yes/No/Not Given, because explaining "Not Given" requires proving absence of evidence. No IELTS-specific error rates were found.
- **HYPOTHESIS.** Explanation error will be higher on learner-wrong items than on the answer-correct rationale, based on the weakness in eliminating wrong options.
- **ASSUMPTION: recommended grounding pattern.** Treat the key as locked input; require a verbatim passage quote for the claim; verify mechanically that the quote exists; separately check that the quote entails the key; state why the learner's answer fails; and abstain ("needs teacher review") if evidence cannot be located.
- **ASSUMPTION: human-review controls.** Expert review of a stratified sample per question type before release, full review of items flagged by learners or by the verifier, and a one-tap "this explanation is wrong" report. Pre-generate and approve explanations for fixed content instead of generating them live.

### Gaps
- No peer-reviewed accuracy figure for LLM explanations of IELTS Reading answers.
- No study found comparing grounding patterns on an education dataset with a provided key.
- No evidence measured on Vietnamese-language explanations of English passages. This was not searched separately and needs in-house testing if explanations are localized.

## 2. How accurate are vision LLMs and OCR on printed tables, scans, handwriting and answer keys?

### Takeaway
Printed-document parsing is strong on standard benchmarks, but real-world complex tables and handwriting are materially worse. Vision models can substitute plausible text for what is on the page. Model confidence can prioritize review but cannot replace it, so an answer key needs human confirmation before it is used for grading.

### Cited Findings
**Benchmarks**
- **VERIFIED (as reported in the WildHandBench abstract).** The top model on OmniDocBench reaches 96.34% on printed-document parsing. — [WildHandBench](https://arxiv.org/abs/2608.22959)
- **VERIFIED.** On 916 difficult real-world tables, the strongest evaluated parser reached 85.03 TEDS, whereas recent parsers exceed 93 TEDS on OmniDocBench v1.6. The authors conclude aggregate benchmarks overstate performance on complex tables. — [TableParseMap](https://arxiv.org/abs/2608.09842)
- **VERIFIED.** Named table failures: large tables exceed reliable single-pass scale, weak visual cues hinder structure perception, and output may remain visually inconsistent with the source. A correction pipeline improved TEDS by +1.57 on average across three parsers, and by +5.66 on large tables in TableParseMap. — [TableParseMap](https://arxiv.org/abs/2608.09842)
- **VERIFIED.** On 500 handwritten documents (four languages, 18 models), the best model scored 71.85% overall versus 77.09% for calibrated humans. — [WildHandBench](https://arxiv.org/abs/2608.22959)
- **VERIFIED.** 63–91% of model handwriting errors were prior-driven (coming from language expectations rather than visual evidence), versus 49% of human errors. — [WildHandBench](https://arxiv.org/abs/2608.22959)

**Confidence and verification**
- **VERIFIED (invoices only; synthetic degradation).** ConfBench tested 1,346 document variants from 75 source invoices. Calibration ranged from ECE 0.05 / AUROC 0.84 (Opus 4.6) to ECE 0.31 / AUROC 0.58 (Gemma 3-12B). — [ConfBench](https://arxiv.org/html/2608.01792)
- **VERIFIED.** At a 30% review budget, confidence-guided review found up to about 2.4 times the errors of random review (ECARB 2.43 for the best model; about 1.30 for the weakest configuration). Combining OCR text with the image gave the best confidence quality. — [ConfBench](https://arxiv.org/html/2608.01792)
- **VERIFIED.** ConfBench warns that calibration "may shift under deployment conditions" and advises re-measuring thresholds on new document populations. It ran no distribution-shift experiment itself. — [ConfBench](https://arxiv.org/html/2608.01792)
- **ASSUMPTION (excerpt only).** Field-level confidence combining reasoning, token probabilities and image quality can improve selective prediction on receipts and legal documents. — [FiReIQ](https://arxiv.org/pdf/2611.18865)
- **ASSUMPTION (excerpt only).** Selective accuracy is not meaningful unless coverage is reported, and thresholds should be set on a calibration set and tested once on a held-out set. — [Financial document study](https://arxiv.org/pdf/2611.02775)

### Inferences
- **HYPOTHESIS.** Prior-driven error is especially dangerous for answer keys because short tokens (A/B, TRUE/FALSE, singular/plural, alternative answers such as "(the) car park") have little linguistic context and a wrong value can look valid.
- **HYPOTHESIS.** Row/question-number misalignment will be a more damaging failure than character error, since one shifted row can corrupt several answers. Table parsing evidence supports structure failure generally, but not on answer keys.
- **ASSUMPTION: recommended controls.** Use the digital text layer when available; run two independent extractions and send every disagreement to review; validate deterministically (expected question count, sequential numbering, allowed values per question type); show the source crop beside each extracted answer; require human approval before a key can be published; log who approved it. If a key is corrected, re-grade affected attempts.
- **ASSUMPTION.** Handwritten answer keys should be out of scope for automatic publishing at launch, given the WildHandBench results.

### Gaps
- No public benchmark for answer-key extraction or IELTS-format materials was found. An in-house golden set is required.
- ConfBench covers a single invoice domain, so its calibration numbers should not be assumed to apply to answer keys.
- Vendor-style leaderboards (for example [OpenRouter](https://openrouter.ai/blog/insights/best-ocr-model/) and [AIMultiple](https://aimultiple.com/handwriting-recognition)) surfaced in search but were not opened or methodologically checked, so their numbers are deliberately not used as evidence.

## 3. What do studies report about LLM scoring of IELTS or comparable essays, and does IELTS accept AI scoring?

### Takeaway
Results range from very poor to apparently strong depending on model setup, dataset and metric. Out-of-the-box LLMs can fall far below human agreement, while calibrated or fine-tuned systems can reach the conventional QWK 0.70 line but still show score compression and first-language effects. IELTS describes Writing as examiner-rated, and no official source found accepts or endorses AI-estimated scores.

### Cited Findings
**IELTS-specific evidence**
- **VERIFIED (peer-reviewed; ChatGPT-4, Nov 2023; n = 55).** Against official grades on Task 2 samples: ICC 0.814 (95% CI 0.702–0.887) and weighted kappa 0.811 (95% CI 0.726–0.896). The author reports outliers where scores "may differ drastically in specific cases" and advocates human oversight in high-stakes evaluation. — [Koraishi 2024](https://files.eric.ed.gov/fulltext/EJ1457168.pdf)
- **VERIFIED (peer-reviewed; GPT-4; 35 B2 essays; IELTS-adapted rubric; no human score comparison).** Coded feedback accuracy was 95.9–99.4% by criterion, but specificity was only 36.7% for Task Response and 46% for Coherence and Cohesion, and relevance was 73.5% for Lexical Resource. Only flagged items were assessed, so missed errors (recall) are unknown. — [Saricaoglu & Bilki 2025](https://www.cambridge.org/core/journals/annual-review-of-applied-linguistics/article/capacity-of-chatgpt4-for-l2-writing-assessment-a-closer-look-at-accuracy-specificity-and-relevance/DD86884CA838040DB2A910AE77995B05)
- **ASSUMPTION (excerpt only; full text blocked).** A 2026 study fine-tunes LLaMA-3 for IELTS scoring and uses QWK as its primary metric. Its results were not read, so no figure is reported here. — [Scientific Reports](https://www.nature.com/articles/s41598-026-43318-w)

**Comparable essay evidence**
- **VERIFIED (out-of-the-box GPT-3.5/4.1/5 mini and Llama 2/3/4).** On ASAP, human-human QWK was 0.72, while LLM-human QWK was below 0.30 for all models and tasks. On DREsS, the highest LLM QWK was 0.34. Newer generations did not consistently improve agreement, and few-shot prompting gave modest, inconsistent gains. — [LLMs Do Not Grade Essays Like Humans](https://arxiv.org/html/2603.23714v1)
- **VERIFIED (score compression).** The same study found LLMs score low essays above humans and high essays below humans in a roughly linear trend, over-rewarding short readable essays and over-penalizing minor errors in strong essays. — [same source](https://arxiv.org/html/2603.23714v1)
- **VERIFIED (fine-tuned Gemma-3-27B; 12,100 TOEFL11 essays; unseen prompts).** QWK 0.702, exact band agreement 77.79%, adjacent agreement 99.98%. Per-band accuracy was low 57.6%, medium 84.9%, high 73.0%. The model assigned the medium band to 60.1% of essays versus 54.3% by ETS. — [Gayed](https://arxiv.org/html/2607.14605)
- **VERIFIED (not English; abstract).** In AP Chinese writing, humans were more reliable overall than seven AI raters, and composite human + AI scores improved reliability, supporting hybrid scoring. — [G-theory study](https://arxiv.org/abs/2507.19980)
- **ASSUMPTION (excerpt only).** On 119 English placement essays, GPT-4 showed excellent intrarater reliability and good validity, but interrater reliability decreased slightly over time. — [Pack et al. 2024](https://www.sciencedirect.com/science/article/pii/S2666920X24000353)

**Bias**
- **VERIFIED (abstract; GPT-4o; 25,000+ essays).** The model can partly infer first-language background. Scoring bias is larger when it identifies that background correctly, and error for non-native speakers rises when it correctly identifies them as non-native. — [Yang et al., AIED 2025](https://arxiv.org/abs/2504.21330)
- **VERIFIED.** Within every band, the fine-tuned Gemma model gave European-L1 essays higher raw scores than East-Asian-L1 essays (+0.21 low, +0.33 medium, +0.30 high; p < .001). The author cannot determine whether this is model bias or genuine within-band proficiency difference. — [Gayed](https://arxiv.org/html/2607.14605)
- **ASSUMPTION (excerpt only).** Non-native phrasing was penalized in essay grading, and the bias persisted despite explicit counter-bias instructions. — [Jadhav 2026](https://arxiv.org/pdf/2603.18765)

**Official IELTS position**
- **VERIFIED.** IELTS describes Writing and Speaking as examiner-rated, with reliability supported by examiner training and certification. Its statistics page does not mention automated or AI marking. — [IELTS test statistics](https://ielts.org/researchers/our-research/test-statistics)
- **VERIFIED.** IELTS reports a Writing inter-rater reliability coefficient of 0.92 based on re-ratings of 2024–2025 performances. This is a re-marking sample, and the coefficient is not directly comparable to a QWK from a product study. — [IELTS test statistics](https://ielts.org/researchers/our-research/test-statistics)
- **VERIFIED.** Examiners award scores on four equally weighted criteria, and Task 2 carries more weight than Task 1. — [IELTS scoring in detail](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED (13 May 2026).** An IELTS article says automarking "must be at least as accurate as a highly trained human examiner," that "AI cannot be the only means of determining results for high-stakes qualifications," and that the priority is a hybrid model with human oversight. It does not state that IELTS uses automarking. — [IELTS on automarking](https://ielts.org/news-and-insights/what-automarking-means-for-language-test-validity-and-integrity)
- **ASSUMPTION (excerpt only; page returned 403).** IELTS Australia advises candidates not to use LLM tools to grade essays because this will not match how human examiners mark. — [IELTS Australia](https://ielts.com.au/australia/about/news-and-articles/article-how-to-effectively-use-ai)

### Inferences
- **HYPOTHESIS.** Koraishi's strong agreement may be optimistic: the essays are few, drawn from public official materials, and could have been present in model training data. The paper does not test this.
- **ASSUMPTION.** The studies are not directly comparable. In particular, TOEFL11's 99.98% adjacent agreement uses only three bands, so it says little about adjacent agreement on IELTS's nine-band, half-step scale.
- **HYPOTHESIS.** Compression would hurt most at the extremes learners care about, such as telling a 6.5 from a 7.0 or recognizing a weak script. It should be measured per band.
- **ASSUMPTION.** A generic LLM prompt should not be treated as a valid IELTS estimator. Any Writing estimate needs local calibration against examiner-quality scores.

### Gaps
- No study found with adequately sized, examiner-scored IELTS data reporting QWK, exact and ±0.5-band agreement for each of the four criteria. **Criterion-level reliability for IELTS remains the largest evidence gap.**
- No reviewed study reported results for Vietnamese L1 writers. This was not searched separately, and local validation is needed.
- No formal IELTS policy document on third-party AI score estimators was found, either permitting or prohibiting them.
- Most scored-model evidence predates the latest frontier models, and results may not transfer in either direction.

## 4. Is real-time scoring during drafting pedagogically or psychometrically sound?

### Takeaway
No direct evidence supports showing a live band score during drafting. Automated writing feedback in general has a positive but highly variable effect, and its timing has not been established as the cause. The defensible design is formative, non-numeric support during drafting, with any band estimate only after a complete submission.

### Cited Findings
- **VERIFIED.** A meta-analysis of 20 studies (84 effects, N = 2,828) found automated writing feedback improved writing, Hedges' g = 0.55 (95% CI 0.19–0.91). The prediction interval was −1.02 to 2.12, so some implementations may have negative effects. — [Fleckenstein et al. 2023](https://pmc.ncbi.nlm.nih.gov/articles/PMC10351274/)
- **VERIFIED.** That meta-analysis did not test feedback timing or real-time delivery as a moderator. The follow-up effect (g = 0.27) was not significantly different from zero, so durable learning is less certain than immediate improvement. — [Fleckenstein et al. 2023](https://pmc.ncbi.nlm.nih.gov/articles/PMC10351274/)
- **VERIFIED.** IELTS awards scores against criteria for each task response, including task achievement/response and coherence. — [IELTS scoring in detail](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)

### Inferences
- **HYPOTHESIS (psychometric).** A partial draft is outside the construct being scored. Task Response and Coherence cannot be judged fairly before the argument is complete, so a live number would have no validity evidence.
- **HYPOTHESIS (psychometric).** Score fluctuation between keystrokes could be read as real progress when it is model noise. This can be measured by re-scoring the same and lightly edited text.
- **HYPOTHESIS (pedagogical).** A live band may shift attention toward chasing the number and local edits, interrupt planning, and increase reliance on AI. No direct study was found.
- **ASSUMPTION: recommended design.** During drafting, offer only learner-requested, non-scored prompts (word count, time, planning checklist). After submission, give a range and criterion feedback. Require a revision step before any re-estimate, and limit repeated re-scoring.

### Gaps
- No RCT found comparing live score display, on-demand feedback and post-submission feedback for IELTS or L2 essays.
- No study found directly measuring cognitive load from real-time scoring during drafting.

## 5. What evaluation methods and acceptance thresholds should be defined before release?

### Takeaway
The only widely used published thresholds are for automated scoring agreement. Treat them as a minimum, not proof of validity. Thresholds for explanations and extraction have no established standard, so the values below are proposed product gates to confirm with an IELTS expert.

### Cited Findings
- **VERIFIED.** Based on Williamson et al. (2012), QWK or correlation of .70 or higher is commonly used as acceptable human-machine concordance, with degradation from human-human agreement under .10 and SMD under .15. — [ETS RM-23-01](https://www.ets.org/Media/Research/pdf/RM-23-01.pdf)
- **VERIFIED.** ETS researchers also propose PRMSE as an alternative to traditional concordance statistics for predicting human true scores. — [ETS RM-23-01](https://www.ets.org/Media/Research/pdf/RM-23-01.pdf)
- **ASSUMPTION (excerpt only).** A 2026 study applies QWK ≥ 0.70, ΔQWK ≥ −0.10 and |SMD| ≤ 0.10, showing that some practice uses a stricter SMD limit than .15. — [AIME-Con 2026](https://aclanthology.org/2026.aimecon-main.16.pdf)
- **VERIFIED.** Selective review should be judged by how many errors it finds at a fixed review budget, and thresholds should be re-measured on new document populations. — [ConfBench](https://arxiv.org/html/2608.01792)

### Inferences
**ASSUMPTION: proposed release gates.** These are product proposals, not published standards.

| Task | Evaluation set | Proposed release gate | Human control |
|---|---|---|---|
| Reading explanations | Expert-labelled golden set, stratified by question type and passage difficulty | 0 contradictions of the key; 100% of quotes exist in the passage; critical error rate ≤ 2% with its 95% upper bound reported; Not Given reported separately | Expert approval for fixed content; learner reports reviewed |
| Answer-key extraction | Real target documents, stratified by digital PDF, clean scan, poor scan and table layout | **0 wrong keys published** in the audit sample after review; field accuracy and review rate reported by document type | Human approval of 100% of keys at launch |
| Writing estimates | Essays independently double-marked by qualified IELTS raters, held out by prompt | QWK ≥ .70 overall **and per criterion**; ΔQWK no worse than −.10 vs human-human; \|SMD\| ≤ .15 overall and ≤ .10 target by subgroup; ±0.5-band agreement no lower than the human-human rate minus 5 points | Blind expert audit; human review for low-confidence or outlier scripts |

- **ASSUMPTION: sample sizing.** Zero errors does not mean zero risk. By the rule of three, 0 errors in 300 items only supports an error rate below about 1% (95% confidence), and 0 in 3,000 supports below about 0.1%.
- **ASSUMPTION: additional Writing checks.** Report per-band bias, score-range compression, test-retest stability on identical text, stability under harmless edits, resistance to memorized or off-topic essays and prompt injection, and subgroup results by L1 and proficiency.
- **ASSUMPTION: release governance.** Pin the model version, re-run all gates on any model or prompt change, monitor drift with a recurring blind human audit, and define rollback criteria before launch.
- **HYPOTHESIS.** Hybrid scoring will outperform AI-only scoring at acceptable reviewer cost. Hybrid reliability evidence exists for AP Chinese, but cost and transfer to IELTS are untested.

### Gaps
- No published acceptance standard exists for AI explanations in language learning.
- No answer-key-specific extraction standard was found.
- The original Williamson et al. (2012) paper was not opened. Its thresholds are cited through ETS.
- Access to reliably examiner-scored IELTS scripts is an unresolved dependency for validating any Writing estimate.

## 6. What should the product tell users about the limits of AI-estimated scores?

### Takeaway
The product should call the result a practice estimate, show it as a range, and state plainly that it is not an official IELTS score and may differ from an examiner's result. The evidence supports these disclosures, while the exact wording and its effect on learners still need testing.

### Cited Findings
- **VERIFIED.** Official IELTS Writing results come from examiners applying the criteria. — [IELTS scoring in detail](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail)
- **VERIFIED.** IELTS states AI cannot be the only means of determining results for high-stakes qualifications. — [IELTS on automarking](https://ielts.org/news-and-insights/what-automarking-means-for-language-test-validity-and-integrity)
- **VERIFIED.** Even where average agreement is high, individual scripts can differ drastically. — [Koraishi 2024](https://files.eric.ed.gov/fulltext/EJ1457168.pdf)
- **VERIFIED.** LLM scoring can compress the range, overrating weak essays and underrating strong ones. — [LLMs Do Not Grade Essays Like Humans](https://arxiv.org/html/2603.23714v1)
- **VERIFIED.** First-language background can be associated with scoring differences. — [Yang et al.](https://arxiv.org/abs/2504.21330); [Gayed](https://arxiv.org/html/2607.14605)

### Inferences
**ASSUMPTION: recommended disclosures.**
- **Name:** use "AI practice estimate," never "IELTS score," "official band" or "examiner score."
- **Format:** show a range derived from measured error, for example "Estimated range: 6.0–7.0." Do not show a precise point score unless validation supports it.
- **Core notice:** "This is an AI practice estimate, not an official IELTS result. It may differ from an examiner's score. Do not use it to decide whether you are ready to book a test or to make study, visa or admission decisions without further evidence."
- **Known limits:** tell users estimates can be less accurate for very high or very low scores, short or off-topic essays, and some writing backgrounds.
- **Evidence:** link each comment to the user's text and criterion so it can be checked. Label low-confidence results and offer teacher review.
- **Claims:** do not advertise "examiner-level accuracy" or a percentage unless it comes from the product's own published validation, with sample and date. Do not imply IELTS, British Council, IDP or Cambridge endorsement.
- **Explanations and keys:** label AI-generated explanations and provide a report action. Show whether an answer key was human-verified.
- **HYPOTHESIS.** Ranges and plain-language limits will reduce over-trust without materially reducing motivation. Test this with learners before launch.

### Gaps
- No study found testing which AI-score disclosure wording best calibrates IELTS learners' trust.
- Legal and consumer-protection requirements for score claims and IELTS trademark use were not researched here and need separate review.
