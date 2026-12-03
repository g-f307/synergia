"""LG multipart transport: explicit endpoint allowlist, no redirects or retries."""

import html
import http.client
import math
import os
import re
import ssl
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from app.email_config import normalize_smtp_mailbox
from app.email_contracts import (
    ConfigurationEmailError,
    EmailMessage,
    PermanentEmailError,
    TemporaryEmailError,
    UncertainEmailError,
)

SAFE_LG_FAILURE_CODES = frozenset(
    {
        "lg_email_configuration_invalid",
        "lg_email_envelope_invalid",
        "lg_email_recipient_not_allowed",
        "lg_email_content_invalid",
        "lg_email_rejected",
        "lg_email_connection_unavailable",
        "lg_email_confirmation_unknown",
    }
)


@dataclass(frozen=True)
class LgEmailApiConfig:
    endpoint: str = field(repr=False)
    allowed_endpoints: frozenset[str] = field(repr=False)
    allowed_recipients: frozenset[str] = field(repr=False)
    default_cc: tuple[str, ...] = field(default=(), repr=False)
    allow_insecure_http: bool = False
    timeout_seconds: float = 20

    def __post_init__(self):
        try:
            url = urlsplit(self.endpoint)
            port = url.port
            valid = (
                url.scheme in {"http", "https"}
                and url.hostname
                and len(url.hostname) <= 253
                and all(
                    re.fullmatch(
                        r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label
                    )
                    for label in url.hostname.split(".")
                )
                and url.path == "/SMTP"
                and not url.query
                and not url.fragment
                and not url.username
                and not url.password
                and (port is None or 1 <= port <= 65535)
                and self.endpoint in self.allowed_endpoints
                and (url.scheme == "https" or self.allow_insecure_http is True)
                and not any(c.isspace() or ord(c) < 32 for c in self.endpoint)
            )
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError("Invalid EMAIL_LG_API_ENDPOINT or endpoint allowlist")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, float | int)
            or not math.isfinite(self.timeout_seconds)
            or not 0 < self.timeout_seconds <= 30
        ):
            raise ValueError("Invalid EMAIL_LG_API_TIMEOUT_SECONDS")
        allowed = frozenset(
            normalize_smtp_mailbox(value) for value in self.allowed_recipients
        )
        cc = tuple(
            dict.fromkeys(normalize_smtp_mailbox(value) for value in self.default_cc)
        )
        if not allowed or not cc or not set(cc) <= allowed or len(cc) > 19:
            raise ValueError("Explicit allowed recipients and default CC required")
        object.__setattr__(self, "allowed_recipients", allowed)
        object.__setattr__(self, "default_cc", cc)

    @classmethod
    def from_env(cls):
        try:
            return cls(
                endpoint=os.getenv("EMAIL_LG_API_ENDPOINT", ""),
                allowed_endpoints=frozenset(
                    os.getenv("EMAIL_LG_API_ALLOWED_ENDPOINTS", "").split(",")
                ),
                allowed_recipients=frozenset(
                    os.getenv("EMAIL_LG_API_ALLOWED_RECIPIENTS", "").split(",")
                ),
                default_cc=tuple(os.getenv("EMAIL_LG_API_DEFAULT_CC", "").split(",")),
                allow_insecure_http=os.getenv("EMAIL_LG_API_ALLOW_HTTP", "false")
                == "true",
                timeout_seconds=float(os.getenv("EMAIL_LG_API_TIMEOUT_SECONDS", "20")),
            )
        except (TypeError, ValueError):
            raise ValueError("Invalid LG email API configuration") from None


def compose_lg_multipart(
    message: EmailMessage, config: LgEmailApiConfig
) -> tuple[str, bytes]:
    try:
        to = tuple(
            dict.fromkeys(
                normalize_smtp_mailbox(v)
                for v in (message.recipient, *message.additional_to)
            )
        )
        cc = tuple(
            v
            for v in dict.fromkeys(
                normalize_smtp_mailbox(v) for v in (message.cc or config.default_cc)
            )
            if v not in to
        )
    except (TypeError, ValueError):
        raise PermanentEmailError("lg_email_envelope_invalid") from None
    if not cc or len(to) + len(cc) > 20:
        raise PermanentEmailError("lg_email_envelope_invalid")
    if not set(to + cc) <= config.allowed_recipients:
        raise PermanentEmailError("lg_email_recipient_not_allowed")
    body = (
        message.html_body
        if message.html_body is not None
        else "<pre>" + html.escape(message.body) + "</pre>"
    )
    if (
        not isinstance(message.delivery_id, UUID)
        or not isinstance(body, str)
        or not isinstance(message.subject, str)
        or not message.subject.strip()
        or any(ord(c) < 32 or ord(c) == 127 for c in message.subject)
        or len(message.subject.encode("utf-8")) > 998
        or len(body.encode("utf-8")) > 256 * 1024
    ):
        raise PermanentEmailError("lg_email_content_invalid")
    boundary = "SynergiaBoundary" + uuid4().hex
    fields = {
        "Subject": message.subject,
        "Body": body,
        "To": ",".join(to),
        "CC": ",".join(cc),
    }
    chunks = []
    for name, value in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"\r\n\r\n{value}\r\n'
            ).encode()
        )
    for item in message.attachments:
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="Files"; '
                f'filename="{item.filename}"\r\n'
                f"Content-Type: {item.media_type}\r\n\r\n"
            ).encode("ascii")
            + item.content
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


class LgHttpTransport:
    def post(
        self, endpoint: str, content_type: str, payload: bytes, timeout: float
    ) -> int:
        url = urlsplit(endpoint)
        if url.scheme == "https":
            connection = http.client.HTTPSConnection(
                url.hostname,
                url.port,
                timeout=min(timeout, 5),
                context=ssl.create_default_context(),
            )
        else:
            connection = http.client.HTTPConnection(
                url.hostname, url.port, timeout=min(timeout, 5)
            )
        try:
            try:
                connection.connect()
            except ssl.SSLError:
                raise ConfigurationEmailError(
                    "lg_email_configuration_invalid"
                ) from None
            except OSError:
                raise TemporaryEmailError("lg_email_connection_unavailable") from None
            connection.sock.settimeout(timeout)
            # From this point a failure may follow transmission. Never retry it.
            try:
                connection.request(
                    "POST",
                    "/SMTP",
                    body=payload,
                    headers={"Content-Type": content_type},
                )
                return connection.getresponse().status
            except Exception:
                raise UncertainEmailError("lg_email_confirmation_unknown") from None
        finally:
            connection.close()


class LgEmailApiProvider:
    name = "lg_email_api"

    def __init__(self, config: LgEmailApiConfig, transport=None):
        self.config = config
        self.transport = transport if transport is not None else LgHttpTransport()

    def send(self, message: EmailMessage) -> str:
        content_type, payload = compose_lg_multipart(message, self.config)
        try:
            status = self.transport.post(
                self.config.endpoint, content_type, payload, self.config.timeout_seconds
            )
        except (TemporaryEmailError, ConfigurationEmailError, UncertainEmailError):
            raise
        except Exception:
            raise UncertainEmailError("lg_email_confirmation_unknown") from None
        if status == 200:
            return f"lg-email-{message.delivery_id}"
        if status in {400, 401, 403, 404, 405, 413, 415, 422}:
            raise PermanentEmailError("lg_email_rejected")
        raise UncertainEmailError("lg_email_confirmation_unknown")
