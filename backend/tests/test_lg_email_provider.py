from dataclasses import replace
from email import policy
from email.parser import BytesParser
from uuid import uuid4

import pytest

from app.email_contracts import EmailMessage, PermanentEmailError, UncertainEmailError


def config(**overrides):
    from app.lg_email_provider import LgEmailApiConfig

    return replace(
        LgEmailApiConfig(
            endpoint="http://mail.example.invalid:9300/SMTP",
            allowed_endpoints=frozenset({"http://mail.example.invalid:9300/SMTP"}),
            allowed_recipients=frozenset(
                {"team@example.invalid", "manager@example.invalid"}
            ),
            default_cc=("manager@example.invalid",),
            allow_insecure_http=True,
        ),
        **overrides,
    )


def message(**overrides):
    return replace(
        EmailMessage(
            uuid4(),
            "team@example.invalid",
            "sender@example.invalid",
            "Relatório sintético",
            "Conteúdo de teste",
            "pt-BR",
            uuid4(),
        ),
        **overrides,
    )


def test_multipart_has_html_cc_and_exact_attachment_bytes():
    from app.email_contracts import EmailAttachment
    from app.lg_email_provider import compose_lg_multipart

    attachment = EmailAttachment("report.csv", "text/csv", b"id;value\r\n1;3\r\n")
    content_type, payload = compose_lg_multipart(
        message(html_body="<h1>Relatório</h1>", attachments=(attachment,)), config()
    )
    parsed = BytesParser(policy=policy.default).parsebytes(
        ("Content-Type: " + content_type + "\r\nMIME-Version: 1.0\r\n\r\n").encode()
        + payload
    )
    parts = list(parsed.iter_parts())
    fields = {p.get_param("name", header="content-disposition"): p for p in parts}
    assert fields["To"].get_payload(decode=True) == b"team@example.invalid"
    assert fields["CC"].get_payload(decode=True) == b"manager@example.invalid"
    assert fields["Body"].get_payload(decode=True) == "<h1>Relatório</h1>".encode()
    assert fields["Files"].get_filename() == "report.csv"
    assert fields["Files"].get_payload(decode=True) == attachment.content
    assert (
        attachment.sha256
        == "08c781c6e9b13b832cac1e16cd12e413cde52b59d7458ba13bc104e94e8e3ef7"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"endpoint": "https://evil.example.invalid/SMTP"},
        {"endpoint": "http://user:secret@mail.example.invalid:9300/SMTP"},
        {"allow_insecure_http": False},
        {"timeout_seconds": 0},
        {"timeout_seconds": float("nan")},
        {"default_cc": ()},
        {
            "endpoint": "https://mail..example.invalid/SMTP",
            "allowed_endpoints": frozenset({"https://mail..example.invalid/SMTP"}),
        },
    ],
)
def test_provider_configuration_is_deny_by_default(change):
    with pytest.raises(ValueError):
        config(**change)


def test_unlisted_recipient_fails_before_network():
    from app.lg_email_provider import LgEmailApiProvider

    with pytest.raises(PermanentEmailError):
        LgEmailApiProvider(config()).send(message(recipient="external@example.invalid"))


@pytest.mark.parametrize("filename", [None, 42, "../report.csv", "report\r\n.csv"])
def test_attachment_rejects_invalid_filename_with_domain_error(filename):
    from app.email_contracts import EmailAttachment

    with pytest.raises(PermanentEmailError, match="invalid_email_attachment"):
        EmailAttachment(filename, "text/csv", b"synthetic")


@pytest.mark.parametrize(
    "status,exception",
    [
        (302, UncertainEmailError),
        (500, UncertainEmailError),
        (400, PermanentEmailError),
        (403, PermanentEmailError),
    ],
)
def test_http_failures_are_classified_without_response_content(status, exception):
    from app.lg_email_provider import LgEmailApiProvider

    class Transport:
        def post(self, endpoint, content_type, payload, timeout):
            return status

    with pytest.raises(exception) as failure:
        LgEmailApiProvider(config(), transport=Transport()).send(message())
    assert "example.invalid" not in str(failure.value)


def test_timeout_is_uncertain_and_never_retried():
    from app.lg_email_provider import LgEmailApiProvider

    class Transport:
        calls = 0

        def post(self, endpoint, content_type, payload, timeout):
            self.calls += 1
            raise TimeoutError("private response must not escape")

    transport = Transport()
    with pytest.raises(UncertainEmailError, match="lg_email_confirmation_unknown"):
        LgEmailApiProvider(config(), transport=transport).send(message())
    assert transport.calls == 1


def test_explicit_200_returns_only_stable_local_reference():
    from app.lg_email_provider import LgEmailApiProvider

    class Transport:
        def post(self, endpoint, content_type, payload, timeout):
            return 200

    mail = message()
    assert (
        LgEmailApiProvider(config(), transport=Transport()).send(mail)
        == f"lg-email-{mail.delivery_id}"
    )


def test_environment_selects_lg_provider_without_network(monkeypatch):
    from app.email_config import EmailConfig
    from app.email_delivery import build_provider

    for key, value in {
        "EMAIL_DELIVERY_ENABLED": "true",
        "EMAIL_PROVIDER": "lg_email_api",
        "EMAIL_FROM_ADDRESS": "sender@example.invalid",
        "EMAIL_LG_API_ENDPOINT": "http://mail.example.invalid:9300/SMTP",
        "EMAIL_LG_API_ALLOWED_ENDPOINTS": "http://mail.example.invalid:9300/SMTP",
        "EMAIL_LG_API_ALLOW_HTTP": "true",
        "EMAIL_LG_API_ALLOWED_RECIPIENTS": (
            "team@example.invalid,manager@example.invalid"
        ),
        "EMAIL_LG_API_DEFAULT_CC": "manager@example.invalid",
    }.items():
        monkeypatch.setenv(key, value)
    provider = build_provider(EmailConfig.from_env(load_secret=False))
    assert provider.name == "lg_email_api"
    from app.notification_templates import _external_delivery

    assert _external_delivery() == "lg_email_api"


@pytest.mark.parametrize("status", [200, 302, 500])
def test_real_http_transport_posts_once_and_never_follows_redirects(status):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from app.email_contracts import EmailAttachment
    from app.lg_email_provider import LgEmailApiProvider

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            requests.append((self.path, self.rfile.read(length)))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/must-not-follow")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/SMTP"
    provider = LgEmailApiProvider(
        config(endpoint=endpoint, allowed_endpoints=frozenset({endpoint}))
    )
    mail = message(
        attachments=(
            EmailAttachment("a.csv", "text/csv", b"x\r\n1\r\n"),
            EmailAttachment("b.json", "application/json", b'{"test":true}'),
        )
    )
    try:
        if status == 200:
            assert provider.send(mail) == f"lg-email-{mail.delivery_id}"
        else:
            with pytest.raises(UncertainEmailError):
                provider.send(mail)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert len(requests) == 1
    assert requests[0][0] == "/SMTP"
    assert requests[0][1].count(b'name="Files"') == 2


def test_worker_does_not_retry_unexpected_lg_exception_or_finalize_failure():
    from app.email_config import EmailConfig
    from app.email_delivery import EmailDeliveryService

    class Repository:
        failures = []

        def owns_attempt(self, delivery_id, attempt, provider):
            return True

        def complete(self, *args):
            raise RuntimeError("database unavailable after accepted POST")

        def fail(self, delivery_id, attempt, **kwargs):
            self.failures.append(kwargs)
            return True

    class Provider:
        name = "lg_email_api"
        fail = False

        def send(self, msg):
            if self.fail:
                raise RuntimeError("private error")
            return f"lg-email-{msg.delivery_id}"

    repo, provider = Repository(), Provider()
    service = EmailDeliveryService(
        EmailConfig(
            enabled=True,
            provider="lg_email_api",
            sender="sender@example.invalid",
            lg_api=config(),
        ),
        repo,
        provider,
    )
    delivery = {
        "id": uuid4(),
        "recipient": "team@example.invalid",
        "attempt_count": 1,
        "subject_template": "Test",
        "body_template": "Body",
        "parameters": {},
        "locale": "pt-BR",
        "correlation_id": uuid4(),
    }
    service._process(delivery)
    provider.fail = True
    service._process(delivery)
    assert len(repo.failures) == 2
    assert all(
        item["retry"] is False and item["code"] == "lg_email_confirmation_unknown"
        for item in repo.failures
    )


def test_smtp_and_capture_preserve_attachment_and_html(tmp_path):
    import json

    from app.email_config import SMTPConfig
    from app.email_contracts import EmailAttachment
    from app.email_delivery import LocalCaptureEmailProvider
    from app.smtp_email_provider import compose_smtp_message

    mail = message(
        html_body="<p>Resumo</p>",
        attachments=(EmailAttachment("report.csv", "text/csv", b"a;b\r\n1;3\r\n"),),
    )
    smtp = SMTPConfig(
        host="smtp.example.invalid",
        sender=mail.sender,
        allowed_recipients=frozenset({mail.recipient}),
        auth_mode="none",
    )
    _, _, payload = compose_smtp_message(mail, smtp)
    parsed = BytesParser(policy=policy.default).parsebytes(payload)
    files = list(parsed.iter_attachments())
    assert len(files) == 1
    assert files[0].get_payload(decode=True) == b"a;b\r\n1;3\r\n"
    assert "<p>Resumo</p>" in parsed.get_body(preferencelist=("html",)).get_content()
    path = tmp_path / "capture.jsonl"
    LocalCaptureEmailProvider(path).send(mail)
    record = json.loads(path.read_text())
    assert record["attachments"][0]["filename"] == "report.csv"
    assert record["html_body"] == "<p>Resumo</p>"
