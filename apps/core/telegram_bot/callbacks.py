"""Opaque Telegram `callback_data` builder/parser enforcing <= 64 UTF-8 bytes."""

import re

from careops_schemas import ApprovalDecision

MAX_CALLBACK_DATA_BYTES = 64
VALID_ACTION_CODES: frozenset[str] = frozenset({"A", "R", "E", "I"})
_NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,54}$")

ACTION_TO_DECISION: dict[str, ApprovalDecision] = {
    "A": ApprovalDecision.APPROVE,
    "R": ApprovalDecision.REJECT,
    "E": ApprovalDecision.ESCALATE,
    "I": ApprovalDecision.INFO,
}


def build_callback_data(action_code: str, nonce: str) -> str:
    """Return `apv:{A|R|E|I}:{nonce}`, strictly <= 64 UTF-8 bytes with no SQL IDs or PII."""
    if action_code not in VALID_ACTION_CODES:
        raise ValueError(f"Invalid callback action code: {action_code!r}")
    if not _NONCE_PATTERN.fullmatch(nonce):
        raise ValueError("Callback nonce must be 8-54 URL-safe opaque characters.")
    encoded = f"apv:{action_code}:{nonce}"
    byte_len = len(encoded.encode("utf-8"))
    if byte_len > MAX_CALLBACK_DATA_BYTES:
        raise ValueError(
            f"callback_data exceeds {MAX_CALLBACK_DATA_BYTES} UTF-8 bytes ({byte_len})."
        )
    return encoded


def parse_callback_data(raw: str) -> tuple[str, str]:
    """Strictly parse and validate `apv:{A|R|E|I}:{nonce}` callback payloads."""
    prefix, action_code, nonce = parse_any_callback_data(raw)
    if prefix != "apv":
        raise ValueError("callback_data must match 'apv:{A|R|E|I}:{nonce}'")
    return action_code, nonce


def build_wo_callback_data(nonce: str) -> str:
    """Return `wo:C:{nonce}`, strictly <= 64 UTF-8 bytes with no SQL IDs or PII."""
    if not _NONCE_PATTERN.fullmatch(nonce):
        raise ValueError("Callback nonce must be 8-54 URL-safe opaque characters.")
    encoded = f"wo:C:{nonce}"
    byte_len = len(encoded.encode("utf-8"))
    if byte_len > MAX_CALLBACK_DATA_BYTES:
        raise ValueError(
            f"callback_data exceeds {MAX_CALLBACK_DATA_BYTES} UTF-8 bytes ({byte_len})."
        )
    return encoded


def parse_any_callback_data(raw: str) -> tuple[str, str, str]:
    """Parse either `apv:{A|R|E|I}:{nonce}` or `wo:C:{nonce}` -> `(prefix, action, nonce)`."""
    if not isinstance(raw, str):
        raise ValueError("callback_data must be a string")
    if len(raw.encode("utf-8")) > MAX_CALLBACK_DATA_BYTES:
        raise ValueError(f"callback_data exceeds {MAX_CALLBACK_DATA_BYTES} UTF-8 bytes.")
    parts = raw.split(":")
    if len(parts) != 3:
        raise ValueError("callback_data must have exactly 3 colon-separated parts")
    prefix, action_code, nonce = parts
    if prefix == "apv":
        if action_code not in VALID_ACTION_CODES:
            raise ValueError(f"Unknown callback action code: {action_code!r}")
    elif prefix == "wo":
        if action_code != "C":
            raise ValueError(f"Unknown work-order callback action code: {action_code!r}")
    else:
        raise ValueError("callback_data prefix must be 'apv' or 'wo'")
    if not _NONCE_PATTERN.fullmatch(nonce):
        raise ValueError("Invalid opaque nonce format in callback_data.")
    return prefix, action_code, nonce

