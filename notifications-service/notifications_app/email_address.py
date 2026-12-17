"""Small, dependency-free email address validation helpers."""

from __future__ import annotations

import re


class InvalidEmailAddress(ValueError):
    """Raised when a value cannot safely be used as an email address."""


_LOCAL_PART_FORBIDDEN = set('<>()[]\\":;,')


def validate_email_address(value: str, *, field_name: str = "email") -> str:
    """Validate and return an address suitable for an RFC 5322 header.

    This intentionally validates the address shape only. SMTP remains the
    authority for whether a mailbox exists or accepts a message.
    """

    if not isinstance(value, str):
        raise InvalidEmailAddress(f"{field_name} must be a string")
    address = value.strip()
    if not address or len(address) > 254 or "\r" in address or "\n" in address:
        raise InvalidEmailAddress(f"{field_name} is invalid")
    if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", address):
        raise InvalidEmailAddress(f"{field_name} is invalid")

    local_part, domain = address.rsplit("@", 1)
    if len(local_part) > 64 or len(domain) > 253:
        raise InvalidEmailAddress(f"{field_name} is invalid")
    if not local_part or any(char in _LOCAL_PART_FORBIDDEN for char in local_part):
        raise InvalidEmailAddress(f"{field_name} is invalid")
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise InvalidEmailAddress(f"{field_name} is invalid")
    try:
        domain.encode("idna")
    except UnicodeError as exc:
        raise InvalidEmailAddress(f"{field_name} is invalid") from exc
    return address
