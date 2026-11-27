# Rent Agreement Agent

Agentic system that drafts Indian residential rent / leave-and-licence agreements in English,
Hindi or both, computes the exact stamp duty from per-state config, attaches real e-stamps and
collects Aadhaar eSign from every landlord and tenant. It is built so that drafting costs ~₹0;
the only real spend is government stamp duty and the per-signature eSign fee.

| Layer | What happens | Cost |
| --- | --- | --- |
| **Free layer** | Pydantic intake → statutory checks + stamp duty (pure Python + YAML) → template drafting → PDF (WeasyPrint) | ₹0 (LLM only for unusual custom clauses, cached) |
| **Paid layer** | Human approval gate → e-stamp (Digio or SHCIL certificate) → Aadhaar eSign (Digio or Setu) → signed PDF + audit trail | Stamp duty + provider fees |

Supported states today: **Delhi, Karnataka, Maharashtra (leave & licence), Tamil Nadu**. Adding a
state is one YAML file (see below).

> **Legal status of the bundled rules.** Duty rates in `legal/states/*.yaml` are reference values
> with their statutory sources. Each state stays marked `verified_on: null` (logged as a warning at
> API start-up and exposed as `verified` in `GET /states`) until a practitioner confirms it. Agreements longer than 11 months, every
> Maharashtra L&L, and Tamil Nadu tenancies need registration in addition to eSign; the system
> detects this and says so.

---

## Run it

```bash
cp .env.example .env          # works as-is in demo mode; add keys later to go live
docker compose up -d          # Postgres, Redis, API :8000, UI :8501
```

Then open the UI at http://localhost:8501 (API docs: http://localhost:8000/docs).

Optional local LLM (free inference for custom clauses):

```bash
docker compose --profile local-llm up -d   # adds Ollama and pulls OLLAMA_MODEL
# then set OLLAMA_BASE_URL=http://ollama:11434 in .env
```

### Demo mode → live in one step

With an empty `.env` the complete workflow runs in **demo mode**:

| Step | Demo mode (no keys) | Live (keys in `.env`) |
| --- | --- | --- |
| Draft, stamp duty, compliance | Real: templates, clause library, YAML rules | Same |
| Custom clauses | Library matches as normal; others included verbatim and flagged | Same, or drafted by an LLM once `OLLAMA_BASE_URL` / an LLM key is set |
| e-Stamp | Specimen certificate (SHCIL layout, `DEMO-…` number) | Digio e-stamp papers or uploaded SHCIL certificate |
| Aadhaar eSign | Hosted OTP screen (`/demo/esign/…`), any 6 digits | Digio or Setu Aadhaar eSign |
| Signed PDF | e-stamp + agreement + signature certificate | Provider-signed PDF |

Every demo artefact is watermarked **SPECIMEN** and says it is not legally valid; the UI shows a
demo banner. Providers default to `auto`, so **adding credentials is the only switch**:
`DIGIO_CLIENT_ID` + `DIGIO_CLIENT_SECRET` turns on Digio e-stamp and eSign; Setu keys alone turn on
Setu eSign with SHCIL-certificate upload. Restart the API (`docker compose up -d`) after editing
`.env`; `GET /health` reports `"mode": "live"` and the active providers.

Render the bundled examples (no network or keys needed):

```bash
docker compose run --rm -v "$PWD/examples:/app/examples" api python scripts/generate_examples.py
```

Checks (the same ones CI runs): `pip install -e ".[dev]"`, then `ruff check .`, `mypy rentagreement`
and `pytest`.

---

## API keys

| Key(s) | Needed for | Where to get it |
| --- | --- | --- |
| `DIGIO_CLIENT_ID`, `DIGIO_CLIENT_SECRET` | e-stamp **and** Aadhaar eSign (default) | [digio.in](https://www.digio.in) → sales onboarding; sandbox keys first. Configure e-stamp **tags** per state/denomination in the Digio dashboard and copy the names into `legal/states/<CODE>.yaml → estamp.digio_tags`. |
| `DIGIO_WEBHOOK_SECRET` | Instant completion updates (optional, polling is the fallback) | Digio dashboard → Webhooks; URL `{PUBLIC_BASE_URL}/webhooks/digio` |
| `SETU_CLIENT_ID`, `SETU_CLIENT_SECRET`, `SETU_PRODUCT_INSTANCE_ID` | Aadhaar eSign via Setu (used automatically when Digio keys are absent) | [setu.co/data/esign](https://setu.co/data/esign) → Bridge console |
| `OPENAI_API_KEY` | LLM fallback (optional) | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| `ANTHROPIC_API_KEY` | Second LLM fallback (optional) | [console.anthropic.com](https://console.anthropic.com/settings/keys) |

Two supported live configurations (selected automatically from the keys present, or explicitly
via `STAMPING_PROVIDER` / `ESIGN_PROVIDER`):

- **Digio e-stamp + Digio eSign** (fully automated). Digio attaches pre-procured state e-stamp
  papers to the signing document in the same API call. Nothing is consumed unless the sign
  request is created.
- **SHCIL certificate + Setu eSign** (cheapest). The operator buys the e-stamp certificate on
  [shcilestamp.com](https://www.shcilestamp.com) and uploads it in the UI. The system checks the
  number format, state, amount ≥ duty and age, then annexes it as page 1.

Every variable is documented in [`.env.example`](.env.example).

---

## Cost breakdown

Per agreement (Delhi example: ₹28,000 × 11 months, 1 landlord + 1 tenant). Provider prices are
approximate public or quoted ranges; confirm them with your provider.

| Item | Paid to | Approx. |
| --- | --- | --- |
| Agreement drafting (templates + clause library) | — | **₹0** |
| Custom clause not in library: Ollama / GPT-4o-mini / Claude Haiku 4.5 | — / OpenAI / Anthropic | ₹0 / ~₹0.03 / ~₹0.22 per *uncached* clause |
| Stamp duty (2% of total rent) | State government | ₹6,160 (pass-through) |
| e-Stamp service fee | Digio or SHCIL | ~₹30–100 per paper (Digio) / ~₹10–50 per certificate (SHCIL) |
| Aadhaar eSign | Digio / Setu | ~₹15–30 / ~₹10–25 per signer |
| **Platform cost excluding duty** | | **SHCIL + Setu ≈ ₹30–100 · Digio ≈ ₹60–160 + per extra paper** |

Digio charges per stamp paper, so a duty made of many small papers costs more. With the sample
Delhi tags (largest ₹1,000) the ₹6,160 duty needs 9 papers. Set `ESTAMP_FEE_PER_PAPER` to your
contracted fee and the planner trades a little overpayment for fewer papers; stocking larger
tags (₹5,000, ₹10,000) avoids the trade-off entirely.

Infrastructure: one 2 vCPU / 4 GB VM (~₹800–1,500/month) runs everything. Ollama needs ~16 GB RAM
for `qwen2.5:14b-instruct` on CPU, or use the hosted fallback and skip it.

### How little LLM is used

| Part of the agreement | Produced by | Tokens |
| --- | --- | --- |
| Parties, recitals, schedule, annexure, signature blocks | Jinja2 template | 0 |
| 18 standard clauses (EN + HI) | Versioned YAML clause set | 0 |
| State-specific clauses (e.g. MH s.24 licence, DL police verification, TN Rent Authority) | State YAML overrides | 0 |
| Stamp duty, registration, deposit caps, s.269ST / s.194-IB checks | Pure Python | 0 |
| Common custom requests (pets, smoking, parking, painting, HRA receipts, NOC…) | Pre-approved clause library, deterministic matcher | 0 |
| Unusual custom request, first time ever | Ollama → GPT-4o-mini → Claude Haiku, JSON-schema validated | ~1,000 |
| Same request again (any state, any user) | Redis cache | 0 |

Every draft reports `llm_calls`, `llm_cache_hits`, `llm_cost_inr` and `deterministic_share`
(usually `1.0`). LLM output is never trusted blindly. If it adds, drops or changes a number
from the request, or rates its own clause as risky, the clause is flagged and payment needs
explicit acknowledgement. If every LLM is down, the request goes in verbatim and is flagged.

---

## Add a new state

1. Create `legal/states/<CODE>.yaml` (copy `DL.yaml`). The file is validated by
   `rentagreement/states/schema.py` at startup:

```yaml
code: UP
name: { en: Uttar Pradesh, hi: उत्तर प्रदेश }
rules_version: UP-2026.1
effective_from: 2024-01-01
verified_on: null                # set once a practitioner confirms
sources: ["Indian Stamp Act, 1899 (UP) — Schedule I-B, Article 35"]
governing_law:
  en: "the Uttar Pradesh Urban Premises Tenancy Act, 2021"
  hi: "उत्तर प्रदेश नगरीय परिसर किरायेदारी विनियमन अधिनियम, 2021"
max_deposit_months: 2           # optional statutory cap -> blocks drafting if exceeded
stamp_duty:
  article: Article 35 (Lease)
  brackets:                     # first bracket with max_months >= term applies
    - { max_months: 11, basis: total_rent, rate_percent: 2, deposit: { mode: exclude } }
    - { max_months: 60, basis: average_annual_rent, rate_percent: 2 }
  rounding: { mode: ceil, step: 10 }
registration: { mandatory: false, required_above_months: 11, authority: Sub-Registrar }
estamp:
  digio_tags: { 100: UP100, 500: UP500, 1000: UP1000 }   # names from your Digio dashboard
  certificate_prefix: IN-UP
clauses:                        # optional: replace / add / remove standard clauses
  add: []
```

2. Add a test case with a hand-calculated duty in `tests/test_stamp_duty.py`.
3. Restart the API. The state appears in `/states` and in the UI dropdown.

Supported duty bases: `total_rent`, `average_annual_rent`, `monthly_rent`, `none` (fixed). Deposit
modes: `exclude`, `include`, `notional_interest` (Maharashtra-style). You can also set
`minimum`, `maximum`, `fixed_amount`, `include_maintenance`, rounding (`ceil`/`round` to any
step), and area-specific registration fees.

---

## Architecture

```mermaid
flowchart LR
    UI[Streamlit UI] -->|REST| API[FastAPI]
    API --> SUP{{LangGraph Supervisor}}

    subgraph FREE["Free layer — no money moves"]
        IN[IntakeAgent<br/>Pydantic + sanity rules] --> CO[ComplianceAgent<br/>YAML stamp-duty engine<br/>statutory checks]
        CO --> DR[DraftingAgent<br/>Jinja2 clauses + library<br/>LLM only on miss]
    end

    subgraph PAID["Paid legal layer — after human approval"]
        ST[StampingAgent<br/>denomination planner /<br/>certificate verifier] --> ES[ESignAgent<br/>execution copy + sign request]
        ES --> PO[ESignStatusAgent<br/>webhook / redirect / poller] --> FI[FinalizeAgent]
    end

    SUP --> IN
    DR -->|gate: operator approves payment| ST
    DR -. cache miss .-> LLM[(Ollama → GPT-4o-mini → Claude Haiku)]
    LLM <--> RD[(Redis cache)]
    ST --> DG[Digio e-Stamp / SHCIL cert / demo specimen]
    ES --> SIGN[Digio / Setu / demo Aadhaar eSign]
    SUP --> PG[(Postgres: state + hash-chained audit)]
```

```mermaid
stateDiagram-v2
    [*] --> received
    received --> validated: intake
    validated --> assessed: compliance
    assessed --> drafted: drafting
    drafted --> stamped: stamping (requires approval)
    stamped --> awaiting_signatures: esign
    awaiting_signatures --> signed: esign_status (all signed)
    awaiting_signatures --> failed: expired / declined
    signed --> completed: finalize
```

How it behaves under failure:

- **One supervisor, lean agents.** Agents never call each other. Each one reads the typed state
  and returns a JSON patch. The supervisor routes, retries transient failures with exponential
  backoff (up to `MAX_AGENT_RETRIES`), and stops at the two human gates.
- **Money-safe retries.** Status and download calls retry on 429/5xx/network errors. Create calls
  retry only when the request provably never left the server. Before creating a sign request, an
  `esign_inflight` marker is saved. If the outcome is ambiguous, the agreement moves to
  `action_required` and must be reconciled (`POST /agreements/{id}/reconcile`). It is never
  silently re-charged.
- **Durable by default.** State is saved after every node, and Postgres advisory locks serialise
  work per agreement across workers.
- **Tamper-evident audit.** Each audit row hashes the previous row's hash. `GET /agreements/{id}/audit`
  re-verifies the chain. Aadhaar numbers are never collected (the ESP handles OTP), and mobile
  numbers are masked in logs.
- **Reproducible documents.** Template version, clause-set version, rules version and the
  SHA-256 of the draft, execution and signed PDFs are recorded.

### Main endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/quote` | Instant duty + compliance preview (stateless) |
| `POST` | `/agreements` | Run the free layer; returns draft, quote, LLM stats |
| `POST` | `/agreements/{id}/certificate` | Upload SHCIL certificate (certificate mode) |
| `POST` | `/agreements/{id}/approve` | Human payment gate → stamp + eSign |
| `POST` | `/agreements/{id}/refresh` | Poll signature status, finalize when complete |
| `GET`  | `/agreements/{id}/documents/{draft\|execution\|signed}` | PDFs |
| `GET`  | `/agreements/{id}/preview` | Draft as HTML (inline preview) |
| `GET`  | `/agreements/{id}/audit` | Audit trail + chain verification |
| `GET`  | `/demo/esign/{request_id}/{signer}` | Demo Aadhaar OTP screen (demo mode only) |
| `GET`  | `/health` | Mode (`demo`/`live`) and active providers |
| `GET`  | `/metrics/llm` | Calls, cache hit rate, tokens, ₹ spent |

---

## Examples

`examples/requests/*.json` are complete inputs. `examples/output/` holds the generated draft
PDFs, HTML and a `*.summary.json` with each quote and LLM stats:

- `delhi_bilingual` — English + Hindi, Delhi police-verification override, 3 library clauses
- `maharashtra_leave_licence` — Licensor/Licensee terminology, 2 + 2 parties, compulsory registration
- `karnataka_hindi` — Hindi-only, Karnataka ₹500 duty cap

## Provider integration notes

The Setu adapter follows the [public eSign quickstart](https://docs.setu.co/data/esign/quickstart).
The Digio adapter follows the v2 document API (`/v2/client/document/uploadpdf` with
`estamp_request`). During Digio onboarding, confirm the exact `estamp_request` sub-fields, the
webhook signature header (`x-digio-checksum` here), and your account's tag names. Then run one
sandbox agreement end to end before switching `DIGIO_BASE_URL` to production.

## License

[MIT](LICENSE)
