import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.access_control import router as access_control_router
from app.ai_assistance_access import router as ai_assistance_router
from app.ai_assistance_config import AiAssistanceConfig
from app.ai_assistance_contract import install_contract_openapi
from app.ai_assistance_health import router as ai_assistance_health_router
from app.ai_assistance_routes import router as ai_assistance_execution_router
from app.ai_assistance_telemetry import initialize as initialize_assistance_telemetry
from app.approvals import router as approvals_router
from app.audit import router as audit_router
from app.auth.config import configured_allowed_origins
from app.auth.routes import router as auth_router
from app.deployment_environment import resolve_api_docs_enabled
from app.errors import install_error_handlers
from app.execution_monitoring import router as monitoring_router
from app.feedback import router as feedback_router
from app.gerp_routes import router as gerp_router
from app.gmes_routes import router as gmes_router
from app.http_security import HttpSecurityConfig, HttpSecurityMiddleware
from app.imports import router as imports_router
from app.nfp_routes import router as nfp_router
from app.notification_templates import router as notification_templates_router
from app.notifications import router as notifications_router
from app.observability import configure_logging
from app.observability.routes import router as observability_router
from app.profile import router as profile_router
from app.queries import router as queries_router
from app.rate_limiting import RateLimitMiddleware
from app.report_email_routes import router as report_email_router
from app.reports import router as reports_router
from app.request_context import CorrelationIdMiddleware
from app.users import router as users_router


def create_app() -> FastAPI:
    api_docs_enabled = resolve_api_docs_enabled(os.environ, default_env="development")
    AiAssistanceConfig.from_environment(os.environ)
    configure_logging()
    initialize_assistance_telemetry()
    application = FastAPI(
        title="SYNERGIA API",
        version="0.27.0",
        description=(
            "Contratos estáveis para importação, acompanhamento, consultas, "
            "pendências, relatórios, notificações, reprocessamento, identidade "
            "e perfil do SYNERGIA."
        ),
        docs_url="/docs" if api_docs_enabled else None,
        redoc_url="/redoc" if api_docs_enabled else None,
        openapi_url="/openapi.json" if api_docs_enabled else None,
    )
    application.add_middleware(RateLimitMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(configured_allowed_origins()),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["Content-Disposition", "X-Correlation-ID"],
        max_age=600,
    )
    application.add_middleware(CorrelationIdMiddleware)
    application.add_middleware(
        HttpSecurityMiddleware, config=HttpSecurityConfig.from_env()
    )
    install_error_handlers(application)
    application.include_router(auth_router)
    application.include_router(ai_assistance_router)
    application.include_router(ai_assistance_execution_router)
    application.include_router(ai_assistance_health_router)
    application.include_router(audit_router)
    application.include_router(feedback_router)
    application.include_router(imports_router)
    application.include_router(nfp_router)
    application.include_router(gerp_router)
    application.include_router(gmes_router)
    # Register /executions/summary before the dynamic /executions/{execution_id}.
    application.include_router(monitoring_router)
    application.include_router(queries_router)
    application.include_router(users_router)
    application.include_router(access_control_router)
    application.include_router(profile_router)
    # Register /reports/schedules before the dynamic /reports/{report_id}.
    application.include_router(report_email_router)
    application.include_router(reports_router)
    application.include_router(notifications_router)
    application.include_router(notification_templates_router)
    application.include_router(approvals_router)
    application.include_router(observability_router)

    install_contract_openapi(application)
    return application


app = create_app()
