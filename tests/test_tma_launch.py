from __future__ import annotations

import base64
import json

import pytest

from app.tma_launch import (
    TmaLaunchTokenError,
    create_tma_launch_token,
    validate_tma_launch_token,
)


SECRET = "test-secret"
NOW = 1_800_000_000


@pytest.mark.parametrize("age_seconds", [2_591_999, 2_592_000, 2_592_001])
def test_launch_token_default_lifetime_is_30_days(age_seconds: int) -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        secret=SECRET,
        now=NOW,
    )

    # Preserve the existing inclusive expiry boundary for already issued links.
    if age_seconds <= 2_592_000:
        context = validate_tma_launch_token(token, secret=SECRET, now=NOW + age_seconds)
        assert context.chat_id == -1001234567890
    else:
        with pytest.raises(TmaLaunchTokenError, match="expired"):
            validate_tma_launch_token(token, secret=SECRET, now=NOW + age_seconds)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("chat_id", -1009999999999),
        ("chat_type", "group"),
        ("chat_title", "Another chat"),
        ("expires_at", NOW + 60 * 24 * 60 * 60),
    ],
)
def test_launch_token_rejects_validly_encoded_payload_tampering(
    field: str, replacement: object
) -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        chat_title="Original chat",
        secret=SECRET,
        now=NOW,
    )
    envelope = json.loads(base64.b32decode(token + "=" * (-len(token) % 8)))
    envelope["payload"][field] = replacement
    # Keep the original signature, but retain a valid envelope and encoding:
    # rejection must come from signature validation, not malformed JSON/base32.
    tampered = (
        base64.b32encode(
            json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode()
        )
        .decode()
        .rstrip("=")
    )
    assert len(tampered) <= 512

    with pytest.raises(TmaLaunchTokenError, match="invalid"):
        validate_tma_launch_token(tampered, secret=SECRET, now=NOW)


def test_launch_token_round_trip() -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        chat_title="Футбольные прогнозы",
        secret=SECRET,
        now=NOW,
    )

    context = validate_tma_launch_token(
        token,
        secret=SECRET,
        now=NOW + 60,
    )

    assert context.chat_id == -1001234567890
    assert context.chat_type == "supergroup"
    assert context.chat_title == "Футбольные прогнозы"


def test_launch_token_works_without_chat_title() -> None:
    token = create_tma_launch_token(
        chat_id=123456789,
        chat_type="private",
        secret=SECRET,
        now=NOW,
    )

    context = validate_tma_launch_token(
        token,
        secret=SECRET,
        now=NOW,
    )

    assert context.chat_id == 123456789
    assert context.chat_type == "private"
    assert context.chat_title is None


def test_launch_token_omits_title_when_it_would_exceed_limit() -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        chat_title="Я" * 128,
        secret=SECRET,
        now=NOW,
    )

    context = validate_tma_launch_token(
        token,
        secret=SECRET,
        now=NOW,
    )

    assert len(token) <= 512
    assert context.chat_id == -1001234567890
    assert context.chat_type == "supergroup"
    assert context.chat_title is None


@pytest.mark.parametrize(
    "invalid_signature", ["invalid", "я"], ids=["ascii", "non-ascii"]
)
def test_launch_token_rejects_malformed_signature_as_domain_error(
    invalid_signature: str,
) -> None:
    envelope = {
        "payload": {
            "chat_id": -1001234567890,
            "chat_type": "supergroup",
            "expires_at": NOW + 60,
        },
        "signature": invalid_signature,
    }
    token = (
        base64.b32encode(json.dumps(envelope, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )

    # An invalid signature is an authentication error, not an uncaught TypeError.
    with pytest.raises(TmaLaunchTokenError, match="invalid"):
        validate_tma_launch_token(token, secret=SECRET, now=NOW)


def test_launch_token_rejects_wrong_secret() -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        secret=SECRET,
        now=NOW,
    )

    with pytest.raises(TmaLaunchTokenError, match="invalid"):
        validate_tma_launch_token(
            token,
            secret="another-secret",
            now=NOW,
        )


def test_launch_token_rejects_expired_token() -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        secret=SECRET,
        now=NOW,
        max_age_seconds=60,
    )

    with pytest.raises(TmaLaunchTokenError, match="expired"):
        validate_tma_launch_token(
            token,
            secret=SECRET,
            now=NOW + 61,
        )


def test_launch_token_rejects_tampered_value() -> None:
    token = create_tma_launch_token(
        chat_id=-1001234567890,
        chat_type="supergroup",
        secret=SECRET,
        now=NOW,
    )
    tampered_token = f"{token[:-1]}{'A' if token[-1] != 'A' else 'B'}"

    with pytest.raises(TmaLaunchTokenError, match="invalid"):
        validate_tma_launch_token(
            tampered_token,
            secret=SECRET,
            now=NOW,
        )
