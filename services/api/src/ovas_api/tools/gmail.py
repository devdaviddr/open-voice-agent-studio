"""The `gmail_raw` body format (integrations plan DD-5).

Gmail's send endpoint wants `{"raw": <RFC 822 message, base64url>}`, which a template cannot
produce. A tool with `body_format: "gmail_raw"` renders a plain JSON object instead and the
executor turns it into the message here.
"""

import base64
import json
from email.message import EmailMessage
from email.policy import SMTP
from typing import Any

ADDRESS_FIELDS = {"to": "To", "cc": "Cc", "bcc": "Bcc", "reply_to": "Reply-To"}


class InvalidMessage(ValueError):
    """The rendered body is not a usable message. The message is safe to show."""


def _addresses(name: str, value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return ", ".join(v.strip() for v in value if v.strip())
    raise InvalidMessage(f"{name} must be an email address or a list of them")


def gmail_raw(rendered: str) -> str:
    """`{"to", "subject", "body", "cc"?, "bcc"?, "reply_to"?}` → `{"raw": "<base64url>"}` as
    JSON. Raises InvalidMessage for a body that is not such an object, or a header value with a
    line break (header injection)."""
    try:
        fields = json.loads(rendered)
    except json.JSONDecodeError as e:
        raise InvalidMessage(f"The email body is not valid JSON: {e.msg}") from e
    if not isinstance(fields, dict):
        raise InvalidMessage("The email body must be a JSON object with to, subject and body")
    msg = EmailMessage(policy=SMTP)
    try:
        for key, header in ADDRESS_FIELDS.items():
            if fields.get(key) in (None, "", []):
                continue
            value = _addresses(key, fields[key])
            if value:
                msg[header] = value
        if "To" not in msg:
            raise InvalidMessage("The email needs a recipient (to)")
        subject = fields.get("subject", "")
        text = fields.get("body", "")
        if not isinstance(subject, str) or not isinstance(text, str):
            raise InvalidMessage("subject and body must be text")
        msg["Subject"] = subject
        msg.set_content(text)
        raw = msg.as_bytes()
    except InvalidMessage:
        raise
    except ValueError as e:  # the email package refuses CR/LF in headers and bad addresses
        raise InvalidMessage(f"The email cannot be built: {e}") from e
    return json.dumps({"raw": base64.urlsafe_b64encode(raw).decode()})
