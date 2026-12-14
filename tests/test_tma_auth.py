from __future__ import annotations

from urllib.parse import urlencode

import pytest

from app.tma_auth import (
    TelegramInitDataError,
    build_data_check_string,
    calculate_init_data_hash,
    parse_init_data,
    validate_telegram_init_data,
)


BOT_TOKEN = "123456789:test-token"

# Synthetic protocol vector: HMAC-SHA256(WebAppData, BOT_TOKEN), then
# HMAC-SHA256(secret, the literal sorted data-check string). Keep this signature
# independent of calculate_init_data_hash so a broken signer cannot bless itself.
SIGNED_FIELDS = {
    "auth_date": "1700000000",
    "query_id": "AAEAAAE",
    "start_param": "test-launch",
    "user": '{"id":123,"first_name":"Eugene"}',
    "hash": "882b4d6498294f6f5e0540757686c9a71b01a7889dd3ab65c700c6ab6e21fe1b",
}


def build_signed_init_data(fields: dict[str, str]) -> str:
    signed_fields = fields.copy()
    signed_fields["hash"] = calculate_init_data_hash(
        signed_fields,
        bot_token=BOT_TOKEN,
    )
    return urlencode(signed_fields)


def test_validate_telegram_init_data_accepts_independent_protocol_vector() -> None:
    validated = validate_telegram_init_data(
        urlencode(SIGNED_FIELDS), bot_token=BOT_TOKEN, now=1_700_000_060
    )

    assert validated.auth_date == 1_700_000_000
    assert validated.user == {"id": 123, "first_name": "Eugene"}
    assert validated.start_param == "test-launch"


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("user", '{"id":456,"first_name":"Eugene"}'),
        ("auth_date", "1700000060"),
        ("start_param", "another-chat-launch"),
        ("query_id", "another-query"),
    ],
)
def test_validate_telegram_init_data_rejects_changed_signed_fields(
    field: str, replacement: str
) -> None:
    fields = {**SIGNED_FIELDS, field: replacement}

    with pytest.raises(TelegramInitDataError, match="init_data hash is invalid"):
        validate_telegram_init_data(
            urlencode(fields), bot_token=BOT_TOKEN, now=1_700_000_060
        )


def test_validate_telegram_init_data_rejects_another_bot_token() -> None:
    with pytest.raises(TelegramInitDataError, match="init_data hash is invalid"):
        validate_telegram_init_data(
            urlencode(SIGNED_FIELDS),
            bot_token="987654321:another-test-token",
            now=1_700_000_060,
        )


@pytest.mark.parametrize("age_seconds", [86_399, 86_400, 86_401])
def test_validate_telegram_init_data_default_lifetime_is_24_hours(
    age_seconds: int,
) -> None:
    # The current contract accepts the exact expiry second.
    if age_seconds <= 86_400:
        validated = validate_telegram_init_data(
            urlencode(SIGNED_FIELDS),
            bot_token=BOT_TOKEN,
            now=1_700_000_000 + age_seconds,
        )
        assert validated.user["id"] == 123
    else:
        with pytest.raises(TelegramInitDataError, match="init_data is expired"):
            validate_telegram_init_data(
                urlencode(SIGNED_FIELDS),
                bot_token=BOT_TOKEN,
                now=1_700_000_000 + age_seconds,
            )


def test_parse_init_data_rejects_empty_value() -> None:
    with pytest.raises(TelegramInitDataError, match="init_data is required."):
        parse_init_data("")


def test_parse_init_data_rejects_duplicate_fields() -> None:
    with pytest.raises(
        TelegramInitDataError,
        match="Duplicate init_data field: auth_date.",
    ):
        parse_init_data("auth_date=100&auth_date=200&hash=abc")


def test_build_data_check_string_sorts_fields_and_excludes_hash() -> None:
    fields = {
        "user": '{"id":123}',
        "hash": "should-be-excluded",
        "auth_date": "1700000000",
        "query_id": "AAEAAAE",
        "signature": "test-signature",
    }

    assert build_data_check_string(fields) == (
        "auth_date=1700000000\n"
        "query_id=AAEAAAE\n"
        "signature=test-signature\n"
        'user={"id":123}'
    )


def test_validate_telegram_init_data_returns_parsed_payload() -> None:
    auth_date = 1_700_000_000
    init_data = build_signed_init_data(
        {
            "auth_date": str(auth_date),
            "query_id": "AAEAAAE",
            "user": '{"id":123,"first_name":"Eugene"}',
            "chat": '{"id":-100,"type":"supergroup","title":"Home"}',
            "chat_type": "supergroup",
            "start_param": "chat_-100",
            "signature": "test-signature",
        }
    )

    validated_data = validate_telegram_init_data(
        init_data,
        bot_token=BOT_TOKEN,
        now=auth_date + 60,
    )

    assert validated_data.auth_date == auth_date
    assert validated_data.user == {
        "id": 123,
        "first_name": "Eugene",
    }
    assert validated_data.chat == {
        "id": -100,
        "type": "supergroup",
        "title": "Home",
    }
    assert validated_data.chat_type == "supergroup"
    assert validated_data.start_param == "chat_-100"


def test_validate_telegram_init_data_rejects_missing_hash() -> None:
    init_data = urlencode(
        {
            "auth_date": "1700000000",
            "user": '{"id":123}',
        }
    )

    with pytest.raises(TelegramInitDataError, match="hash is required."):
        validate_telegram_init_data(
            init_data,
            bot_token=BOT_TOKEN,
        )


@pytest.mark.parametrize("invalid_hash", ["invalid", "я"], ids=["ascii", "non-ascii"])
def test_validate_telegram_init_data_rejects_invalid_hash(invalid_hash: str) -> None:
    init_data = urlencode(
        {
            "auth_date": "1700000000",
            "user": '{"id":123}',
            "hash": invalid_hash,
        }
    )

    with pytest.raises(
        TelegramInitDataError,
        match="init_data hash is invalid.",
    ):
        validate_telegram_init_data(
            init_data,
            bot_token=BOT_TOKEN,
            now=1_700_000_060,
        )


def test_validate_telegram_init_data_rejects_expired_auth_date() -> None:
    auth_date = 1_700_000_000
    init_data = build_signed_init_data(
        {
            "auth_date": str(auth_date),
            "user": '{"id":123}',
        }
    )

    with pytest.raises(TelegramInitDataError, match="init_data is expired."):
        validate_telegram_init_data(
            init_data,
            bot_token=BOT_TOKEN,
            max_age_seconds=60,
            now=auth_date + 61,
        )


def test_validate_telegram_init_data_rejects_invalid_user_json() -> None:
    auth_date = 1_700_000_000
    init_data = build_signed_init_data(
        {
            "auth_date": str(auth_date),
            "user": "not-json",
        }
    )

    with pytest.raises(
        TelegramInitDataError,
        match="user must be a valid JSON object.",
    ):
        validate_telegram_init_data(
            init_data,
            bot_token=BOT_TOKEN,
            now=auth_date + 60,
        )


@pytest.mark.parametrize("payload", ["[]", "null", "123", '"text"'])
@pytest.mark.parametrize("field", ["user", "chat"])
def test_validate_telegram_init_data_rejects_valid_json_that_is_not_an_object(
    field: str, payload: str
) -> None:
    init_data = build_signed_init_data({"auth_date": "1700000000", field: payload})

    with pytest.raises(TelegramInitDataError, match=f"{field} must be a JSON object"):
        validate_telegram_init_data(init_data, bot_token=BOT_TOKEN, now=1_700_000_060)
