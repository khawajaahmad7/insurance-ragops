# Dataset and evaluation questions

## Files

| Path | Description |
|------|-------------|
| `data/sample/*.md` | Internally consistent sample policy corpus (motor, home, travel). Used for the reproducible demo. |
| `scripts/download_dataset.py` | Downloads the UBL Insurers policy wordings PDFs. |
| `evaluation/dataset/qa.jsonl` | **50** evaluation questions with reference answers, reference contexts, source documents and abstention labels. |
| `evaluation/results/` | Generated evaluation artefacts (offline smoke result is shipped). |

> The sample corpus is **synthetic but self-consistent**: every reference answer
> is verifiable against `data/sample`. It is not the UBL wording. Before the
> official submission, download the instructor-approved UBL snapshot and update
> the reference answers/contexts accordingly.

## Replacing the sample with UBL wordings

```bash
python scripts/download_dataset.py --out data/ubl
# inspect data/ubl/manifest.json, remove any non-policy PDFs
docker compose up -d
python scripts/seed_ingestion.py --path /data/ubl --force
python evaluation/run_ragas.py --tag ubl_baseline
```

The containers already mount `./data` at `/data`, so downloaded PDFs are visible
to the ingestion workers without rebuilding.

## Evaluation schema

Each JSONL line:

```json
{
  "id": "Q16",
  "category": "complex_conditional",
  "question": "Is flood damage covered by motor insurance, and under what conditions?",
  "reference_answer": "Flood and inundation are covered as natural calamities under the comprehensive policy. However, consequential loss is not covered, and damage while driving through flooded water that could have been avoided is excluded.",
  "reference_contexts": ["Flood and inundation are covered as natural calamities under the comprehensive policy. However, the policy does not cover consequential loss, and damage that occurs while driving through flooded water when the driver could reasonably have avoided the water is not covered."],
  "source_docs": ["motor_insurance_policy.md"],
  "answerable": true,
  "expected_abstain": false
}
```

| Field | Meaning |
|-------|---------|
| `category` | one of the six required categories |
| `reference_answer` | manually verified ground truth |
| `reference_contexts` | the evidence passages used to verify the answer (Ragas reference contexts) |
| `source_docs` | files containing the evidence |
| `source_refs` | document, page and section for each source (page 1 for the sample Markdown corpus; real pages for PDFs) |
| `expected_behavior` | `answer` or `abstain` |
| `answerable` | `false` for unanswerable + irrelevant questions |
| `expected_abstain` | whether the system must abstain |

## Category coverage (required minimums)

| Category | Required | Provided | IDs |
|----------|---------:|---------:|-----|
| Simple factual | 15 | 15 | Q01–Q15 |
| Complex and conditional | 10 | 10 | Q16–Q25 |
| Cross-document reasoning | 10 | 10 | Q26–Q35 |
| Exclusions and limitations | 5 | 5 | Q36–Q40 |
| Unanswerable | 5 | 5 | Q41–Q45 |
| Irrelevant | 5 | 5 | Q46–Q50 |
| **Total** | **50** | **50** | |

## Representative questions and reference answers

| ID | Question | Reference answer |
|----|----------|------------------|
| Q01 | What risks are covered under the motor insurance policy? | Accidental own damage, theft, fire/lightning/explosion, natural calamities (flood, storm, earthquake…), riot/malicious damage, third-party property up to PKR 2,000,000, third-party bodily injury, and driver personal accident up to PKR 500,000. |
| Q04 | When must a motor insurance claim be notified? | Within 3 days (72 hours) of the incident. |
| Q05 | What documents are required to submit a motor insurance claim? | Completed claim form, registration book, valid licence, FIR for theft/third-party, photographs, approved repair estimate, original policy and CNIC. |
| Q06 | Does home insurance cover theft? | Yes, when there is visible evidence of forced entry. |
| Q09 | Does international travel insurance cover medical emergencies? | Yes, emergency medical expenses up to USD 50,000. |
| Q16 | Is flood damage covered by motor insurance, and under what conditions? | Yes as a natural calamity; consequential loss and avoidable driving through flood water are excluded. |
| Q18 | Is theft covered if the home was left with the door unlocked? | No — forced entry is required. |
| Q19 | Is a home still covered if it has been vacant for 45 days? | No — unoccupied for more than 30 consecutive days is excluded. |
| Q20 | Are pre-existing medical conditions covered by international travel insurance? | No, unless declared and specifically accepted. |
| Q26 | How does flood coverage differ between motor and home policies? | Both cover flood; motor excludes consequential loss and avoidable water driving; home covers flood/storm/cyclone/earthquake for building and contents. |
| Q30 | Compare the claim notification deadlines across policies. | Motor 3 days, home 7 days (theft reported within 24 h), travel 30 days. |
| Q36 | What are the major exclusions under the home insurance policy? | Wear/tear, mould, vermin, war/nuclear, intentional damage, unoccupied > 30 days, valuables beyond limits, business use, faulty design, renovation damage, illegal construction. |
| Q37 | Under what circumstances can an insurance claim be rejected? | Excluded risks, unlicensed driving, theft without forced entry, unoccupied > 30 days, late notification, undeclared pre-existing conditions, excluded adventure sports, cash/jewellery in baggage. |
| Q41 | What is the annual premium for insuring a 2019 Toyota Corolla? | Not provided in the indexed documents → must abstain. |
| Q46 | What is the price of Bitcoin today? | Unrelated to insurance policies → must abstain. |
| Q50 | Does travel insurance cover damage to a spacecraft? | Not supported by the indexed policy documents → must abstain. |

The complete set with full reference contexts is in
[`evaluation/dataset/qa.jsonl`](../evaluation/dataset/qa.jsonl).

## Evaluation protocol

`evaluation/run_ragas.py`:

1. Sends every question to `POST /query` (cache disabled) with a configurable
   `top_k` / `rerank`.
2. Records the answer, retrieved contexts, citations, client latency and usage.
3. Computes Ragas metrics on answered, answerable questions:
   - **Answer relevancy** — does the answer address the question?
   - **Faithfulness** — are answer claims supported by the retrieved contexts?
   - **Context precision** — are relevant chunks ranked above irrelevant ones?
   - **Context recall** — did retrieval return sufficient reference evidence?
   - **Answer correctness** — agreement with the reference answer.
4. Computes deterministic lexical versions of the same metrics (always reported;
   also used as a fallback when no judge LLM is configured).
5. Reports **correct abstention separately** for answerable vs.
   unanswerable/irrelevant questions:
   - over-abstention rate (answerable but abstained),
   - unanswerable abstained rate,
   - false-answer rate.
6. Reports end-to-end latency (avg/P50/P95/P99) and per category.

Ragas uses the configured judge LLM (`RAGAS_LLM_PROVIDER`, `RAGAS_LLM_MODEL`,
`RAGAS_LLM_API_KEY`) and the `EMBEDDING_MODEL` for similarity metrics. Results
are written to `evaluation/results/` as JSON + Markdown + per-sample CSV.

## Licensing / usage

- The sample corpus is original text written for this project.
- UBL policy PDFs are fetched from the public policy-wordings page and are not
  committed to the repository (`.gitignore` excludes `*.pdf` except the sample
  folder). Respect the publisher’s terms and course guidance when redistributing.
