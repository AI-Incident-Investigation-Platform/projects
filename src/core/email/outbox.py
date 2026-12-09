from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

from aiip_kit.messaging.message import Actor, MessageV1
from aiip_kit.messaging.topology import Destination

from src.core.config import cfg
from src.core.email.dto import EmailLetter


def letter_outbox_entry(
    letter: EmailLetter, *, project_id: UUID, actor_id: UUID
) -> tuple[MessageV1, Destination]:
    """Письмо как команда для outbox: уйдёт в `email`, только если транзакция закоммитилась."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=letter.ttl_seconds)
    data: dict[str, object] = {
        "message_id": str(uuid7()),
        "template": letter.template.value,
        "to": letter.to,
        "locale": cfg.email.locale,
        "params": dict(letter.params),
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
    }
    if letter.collapse_key is not None:
        data["collapse_key"] = letter.collapse_key
    message = MessageV1.command(
        "letter.send",
        "projects",
        data,
        project_id=project_id,
        lifecycle_version=1,
        expires_at=expires_at,
        actor=Actor(kind="user", id=str(actor_id)),
    )
    return message, Destination.email()
