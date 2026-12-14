"""Exercise management visibility and navigation with real API responses."""

from __future__ import annotations

import pytest

from app.tma_api import get_telegram_administrators_client


def _expect(locator):
    from playwright.sync_api import expect

    return expect(locator)


def _open_management(app):
    app.page.goto("http://testserver/tma/")
    app.page.get_by_role("button", name="Открыть управление", exact=True).click()
    _expect(
        app.page.get_by_role("heading", name="Управление", exact=True)
    ).to_be_visible()


@pytest.mark.parametrize("role", ["participant", "telegram_admin", "supermoderator"])
def test_management_navigation_follows_verified_capabilities(browser_app, role):
    app = browser_app
    if role == "supermoderator":
        assigned = app.request("PUT", "/api/tma/access/supermoderators/123")
        assert assigned.status_code == 200, assigned.text
    if role != "telegram_admin":

        class NoTelegramAdministrators:
            async def get_chat_administrators(self, chat_id):
                return []

        app.client.app.dependency_overrides[get_telegram_administrators_client] = (
            NoTelegramAdministrators
        )
    app.page.goto("http://testserver/tma/")
    navigation = app.page.get_by_role("button", name="Открыть управление", exact=True)
    if role == "participant":
        _expect(navigation).to_have_count(0)
    else:
        navigation.click()
        _expect(
            app.page.get_by_role("button", name="Журнал действий", exact=False)
        ).to_be_visible()
        role_button = app.page.get_by_role(
            "button", name="Супермодераторы", exact=False
        )
        _expect(role_button).to_have_count(1 if role == "telegram_admin" else 0)
        _expect(
            app.page.get_by_role("button", name="Создать", exact=True)
        ).to_be_visible()
        app.page.get_by_role("button", name="← К конкурсам", exact=True).click()

    # Participant predictions use the same screen for administrators, too.
    app.page.get_by_role("button", name=app.contest["name"], exact=True).click()
    app.page.get_by_role("button", name="Матчи", exact=True).click()
    _expect(app.page.locator(".match-prediction-form")).to_have_count(1)
    _expect(
        app.page.get_by_role("button", name="Удалить конкурс", exact=True)
    ).to_have_count(0)
    _expect(
        app.page.get_by_role("button", name="Добавить матч", exact=True)
    ).to_have_count(0)


@pytest.mark.parametrize("rejected", [False, True], ids=["success", "error"])
def test_late_audit_response_does_not_reopen_history_after_return(
    browser_app, rejected
):
    app = browser_app
    _open_management(app)
    pending = app.hold_next("/api/tma/audit-events", method="GET")
    app.page.get_by_role("button", name="Журнал действий", exact=False).click()
    pending.wait()
    app.page.get_by_role("button", name="← К управлению", exact=True).click()
    _expect(
        app.page.get_by_role("heading", name="Управление", exact=True)
    ).to_be_visible()
    if rejected:
        pending.respond(json={"detail": "История недоступна"}, status=500)
    else:
        pending.release()
    app.advance()
    _expect(
        app.page.get_by_role("heading", name="Управление", exact=True)
    ).to_be_visible()
    _expect(
        app.page.get_by_role("heading", name="Журнал действий", exact=True)
    ).to_have_count(0)


def test_late_chat_settings_save_preserves_the_contest_list(browser_app):
    app = browser_app
    _open_management(app)
    pending = app.hold_next("/api/tma/management/chat-settings", persist=True)
    app.page.get_by_role("textbox", name="Текст кнопки", exact=False).fill(
        "Наши прогнозы"
    )
    app.page.locator(".chat-settings-card").get_by_role(
        "button", name="Сохранить", exact=True
    ).click()
    pending.wait()
    app.page.get_by_role("button", name="← К конкурсам", exact=True).click()
    _expect(
        app.page.get_by_role("heading", name="Активные конкурсы", exact=True)
    ).to_be_visible()
    pending.release()
    app.advance()
    _expect(
        app.page.get_by_role("heading", name="Активные конкурсы", exact=True)
    ).to_be_visible()
    assert (
        app.request("GET", "/api/tma/management/contests").json()["chat_settings"][
            "app_button_text"
        ]
        == "Наши прогнозы"
    )


def test_audit_load_more_keeps_previous_page_and_filter_restarts_first_page(
    browser_app,
):
    app = browser_app
    for index in range(32):
        response = app.request(
            "PUT",
            "/api/tma/management/chat-settings",
            json={"app_button_text": f"Прогнозы {index:02d}"},
        )
        assert response.status_code == 200, response.text
    all_events = app.request("GET", "/api/tma/audit-events?limit=100").json()["events"]
    _open_management(app)
    app.page.get_by_role("button", name="Журнал действий", exact=False).click()
    cards = app.page.locator(".audit-event-card")
    _expect(cards).to_have_count(30)
    first_page = cards.all_text_contents()
    app.page.get_by_role("button", name="Показать ещё", exact=True).click()
    _expect(cards).to_have_count(len(all_events))
    assert cards.all_text_contents()[:30] == first_page
    _expect(
        app.page.get_by_role("button", name="Показать ещё", exact=True)
    ).to_have_count(0)
    app.page.get_by_role("combobox", name="Тип действия", exact=True).select_option(
        "match_created"
    )
    _expect(cards).to_have_count(1)
    _expect(cards.first).to_contain_text("Создан матч")


def test_notification_preference_rolls_back_on_failed_save_and_can_retry(browser_app):
    app = browser_app
    path = "/api/tma/me/notification-preferences"
    app.page.goto("http://testserver/tma/")
    checkbox = app.page.get_by_role(
        "checkbox", name="Упоминать меня в напоминаниях этого чата"
    )
    app.fail_next(path)
    # A rejected response may roll back before Playwright.check() verifies its
    # own checked-state postcondition; click leaves that outcome to our oracle.
    checkbox.click()
    _expect(
        app.page.locator(".notification-preferences-card [role=alert]")
    ).to_be_visible()
    _expect(checkbox).not_to_be_checked()
    _expect(checkbox).to_be_enabled()
    assert (
        app.request("GET", "/api/tma/bootstrap").json()["notification_preferences"][
            "mention_in_prediction_reminders"
        ]
        is False
    )
    checkbox.check()
    _expect(
        app.page.locator(".notification-preferences-card .form-message")
    ).to_have_text("Настройка сохранена.")
    assert (
        app.request("GET", "/api/tma/bootstrap").json()["notification_preferences"][
            "mention_in_prediction_reminders"
        ]
        is True
    )
    assert len(app.saves(path)) == 2


def test_bracket_opens_latest_materialized_round_and_supports_keyboard_navigation(
    browser_app,
):
    app = browser_app
    # The common fixture's standalone match occupies the final; leave only the
    # two earlier rounds so selecting the latest round requires scanning them.
    removed = app.request(
        "DELETE", f"{app.contest_path}/matches/{app.matches[0]['id']}"
    )
    assert removed.status_code == 204, removed.text
    for index, round_key in [(2, "round_of_16"), (4, "quarterfinal")]:
        response = app.request(
            "POST",
            f"{app.contest_path}/two-legged-ties",
            json={
                "first_team_id": app.teams[index]["id"],
                "second_team_id": app.teams[index + 1]["id"],
                "first_leg_starts_at_utc": app.iso_after(seconds=3600),
                "second_leg_starts_at_utc": app.iso_after(seconds=86400),
                "round_key": round_key,
            },
        )
        assert response.status_code == 201, response.text
    app.page.goto("http://testserver/tma/")
    app.page.get_by_role("button", name=app.contest["name"], exact=True).click()
    _expect(app.page.get_by_role("button", name="Матчи", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    quarterfinal = app.page.get_by_role("tab", name="1/4 финала", exact=True)
    _expect(quarterfinal).to_have_attribute("aria-selected", "true")
    _expect(app.page.locator(".two-legged-tie-prediction-form")).to_have_count(2)
    quarterfinal.focus()
    for key, name in [
        ("ArrowRight", "1/2 финала"),
        ("ArrowLeft", "1/4 финала"),
        ("Home", "Стыковые матчи"),
        ("End", "Финал"),
    ]:
        app.page.keyboard.press(key)
        tab = app.page.get_by_role("tab", name=name, exact=True)
        _expect(tab).to_have_attribute("aria-selected", "true")
        _expect(tab).to_be_focused()
