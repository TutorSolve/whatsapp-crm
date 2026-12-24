from datetime import datetime, timezone
import uuid
from dataclasses import dataclass, field
from typing import Optional
from app.core.message_search import build_message_search_tokens

def generate_uuid():
    return str(uuid.uuid4())

@dataclass
class Message:
    conversation_id: str
    sender_type: str
    message_type: str
    # None for INTERNAL_NOTE messages -- they're never sent over WhatsApp, so
    # they aren't "from" or "to" the customer the way real messages are.
    direction: Optional[str]
    delivery_status: str
    id: str = field(default_factory=generate_uuid)
    meta_message_id: Optional[str] = None
    sender_id: Optional[str] = None
    text_body: Optional[str] = None
    media_url: Optional[str] = None
    media_mime_type: Optional[str] = None
    media_filename: Optional[str] = None
    reply_to_message_id: Optional[str] = None
    reply_to_preview: Optional[dict] = None
    is_pinned: bool = False
    pin_expires_at: Optional[datetime] = None
    order_details: Optional[dict] = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    search_tokens: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.search_tokens:
            self.search_tokens = build_message_search_tokens(self.text_body, self.media_filename)

    def to_dict(self):
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "meta_message_id": self.meta_message_id,
            "sender_type": self.sender_type,
            "sender_id": self.sender_id,
            "message_type": self.message_type,
            "text_body": self.text_body,
            "media_url": self.media_url,
            "media_mime_type": self.media_mime_type,
            "media_filename": self.media_filename,
            "reply_to_message_id": self.reply_to_message_id,
            "reply_to_preview": self.reply_to_preview,
            "is_pinned": self.is_pinned,
            "pin_expires_at": self.pin_expires_at,
            "order_details": self.order_details,
            "direction": self.direction,
            "delivery_status": self.delivery_status,
            "timestamp": self.timestamp,
            "search_tokens": self.search_tokens,
        }
