from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.email_delivery import (  # noqa: E402
    EmailConfig,
    EmailDeliveryRepository,
    EmailDeliveryService,
    build_provider,
)
from app.observability import configure_logging  # noqa: E402
from app.observability.telemetry import safe_log  # noqa: E402


def _run() -> int:
    config = EmailConfig.from_env()
    if not config.enabled:
        safe_log(
            logging.INFO,
            "email_worker.completed",
            outcome="disabled",
            processed_count=0,
            delivery_count=0,
            failed_count=0,
        )
        return 0
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is required when email delivery is enabled")
    preparation = os.getenv("EMAIL_REPORT_PREPARATION_ENABLED", "false")
    preparation_failures = 0
    if preparation not in {"true", "false"}:
        raise ValueError("Invalid EMAIL_REPORT_PREPARATION_ENABLED")
    if preparation == "true":
        from app.report_email_pipeline import ReportEmailPipeline
        from app.report_email_scheduler import ReportEmailScheduler

        ReportEmailScheduler(database_url).enqueue_due_routines(
            limit=min(config.batch_size, 100)
        )
        prepared = ReportEmailPipeline(
            database_url,
            public_base_url=os.getenv("EMAIL_REPORT_PUBLIC_BASE_URL", ""),
        ).prepare_pending(provider=config.provider, limit=min(config.batch_size, 100))
        preparation_failures = sum(
            item["state"] in {"blocked", "failed"} for item in prepared
        )
    result = EmailDeliveryService(
        config,
        EmailDeliveryRepository(database_url),
        build_provider(config),
    ).run_once()
    failures = result["failed"] + preparation_failures
    safe_log(
        logging.INFO if failures == 0 else logging.WARNING,
        "email_worker.completed",
        outcome="success" if failures == 0 else "partial",
        processed_count=result["processed"] + preparation_failures,
        delivery_count=result["sent"],
        failed_count=failures,
    )
    return 0 if failures == 0 else 1


def main() -> int:
    configure_logging()
    try:
        return _run()
    except ValueError:
        safe_log(
            logging.ERROR,
            "email_worker.failed",
            error_code="email_configuration_invalid",
            outcome="failure",
        )
        return 2
    except Exception:
        safe_log(
            logging.ERROR,
            "email_worker.failed",
            error_code="email_state_unavailable",
            outcome="failure",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
