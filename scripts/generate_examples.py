"""Render the free layer (intake -> compliance -> drafting) for every request in examples/requests.

    docker compose run --rm -v "$PWD/examples:/app/examples" api python scripts/generate_examples.py

(WeasyPrint needs Pango, which the Docker image provides.)

Uses a throwaway SQLite DB; no credentials or network required.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from rentagreement.agents import AgreementSupervisor
from rentagreement.bootstrap import build_services
from rentagreement.config import Settings

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = ROOT / "examples" / "requests"
OUTPUT = ROOT / "examples" / "output"


def main() -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            database_url=f"sqlite:///{tmp}/examples.db",
            redis_url=None,
            storage_dir=Path(tmp) / "docs",
            legal_dir=ROOT / "legal",
            log_json=False,
        )
        supervisor = AgreementSupervisor(build_services(settings))
        failures = 0
        for path in sorted(REQUESTS.glob("*.json")):
            state = supervisor.start(json.loads(path.read_text(encoding="utf-8")))
            if state["stage"] != "drafted":
                failures += 1
                print(f"✗ {path.stem}: {state.get('last_error')}")
                continue
            doc = state["draft"]["document"]
            shutil.copy(supervisor.s.store.path(doc["path"]), OUTPUT / f"{path.stem}.pdf")
            shutil.copy(
                supervisor.s.store.path(doc["path"].replace(".pdf", ".html")), OUTPUT / f"{path.stem}.html"
            )
            summary = {
                "reference": state["reference"],
                "quote": state["quote"],
                "compliance": state["compliance"],
                "draft_stats": state["draft"]["stats"],
                "clause_sources": {c["id"]: c["source"] for c in state["draft"]["clauses"]},
                "pdf_sha256": doc["sha256"],
            }
            (OUTPUT / f"{path.stem}.summary.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            stats = state["draft"]["stats"]
            print(
                f"✓ {path.stem}: duty ₹{state['quote']['stamp_duty']} · {stats['total_clauses']} clauses · "
                f"{stats['llm_calls']} LLM calls · ₹{stats['llm_cost_inr']} generation cost"
            )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
