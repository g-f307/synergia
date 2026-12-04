"""Provider-independent message and delivery outcomes; no transport or storage."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Protocol
from uuid import UUID


class TemporaryEmailError(RuntimeError):
    """Known non-acceptance that may be retried within the attempt budget."""


class PermanentEmailError(RuntimeError):
    """Known rejection that must not be retried automatically."""


class ConfigurationEmailError(PermanentEmailError):
    """Operator action is required before another delivery can be attempted."""


class UncertainEmailError(RuntimeError):
    """Acceptance is unknown: reconcile explicitly, never retry automatically."""


@dataclass(frozen=True)
class EmailAttachment:
    """Immutable generated artifact; never a caller-controlled filesystem path."""

    filename: str
    media_type: str
    content: bytes = field(repr=False)

    def __post_init__(self) -> None:
        extension = {"text/csv": ".csv", "application/json": ".json"}.get(
            self.media_type
        )
        if (
            not extension
            or not isinstance(self.filename, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", self.filename)
            or ".." in self.filename
            or not self.filename.endswith(extension)
            or not isinstance(self.content, bytes)
            or not 0 < len(self.content) <= 5 * 1024 * 1024
        ):
            raise PermanentEmailError("invalid_email_attachment")

    @property
    def sha256(self) -> str:
        return sha256(self.content).hexdigest()


@dataclass(frozen=True)
class EmailMessage:
    delivery_id: UUID
    recipient: str = field(repr=False)
    sender: str = field(repr=False)
    subject: str = field(repr=False)
    body: str = field(repr=False)
    locale: str
    correlation_id: UUID | None
    additional_to: tuple[str, ...] = field(default=(), repr=False)
    cc: tuple[str, ...] = field(default=(), repr=False)
    attachments: tuple[EmailAttachment, ...] = field(default=(), repr=False)
    html_body: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.attachments, tuple)
            or not all(isinstance(item, EmailAttachment) for item in self.attachments)
            or len({item.filename for item in self.attachments})
            != len(self.attachments)
            or sum(len(item.content) for item in self.attachments) > 10 * 1024 * 1024
            or not isinstance(self.additional_to, tuple)
            or not isinstance(self.cc, tuple)
        ):
            raise PermanentEmailError("invalid_email_attachments_or_recipients")


class EmailProvider(Protocol):
    """Stable delivery ID for correlation, not a promise of remote deduplication.

    Return an opaque reference after confirmed acceptance. Report known failures
    with Temporary/Permanent/ConfigurationEmailError, and unknown acceptance
    with UncertainEmailError. Transport responses must not enter logs or audit.
    """

    name: str

    def send(self, message: EmailMessage) -> str: ...
