"""Enter official results through the shipped TMA and verify real API storage."""

from __future__ import annotations

from datetime import timedelta

import pytest


def _expect(locator):
    from playwright.sync_api import expect

    return expect(locator)


def _open_management_contest(app):
    app.page.goto("http://testserver/tma/")
    app.page.get_by_role("button", name="Открыть управление", exact=True).click()
    app.page.get_by_role(
        "button", name=f"{app.contest['name']}. Активен", exact=True
    ).click()
    _expect(app.page.get_by_role("button", name="Матчи", exact=True)).to_have_attribute(
        "aria-current", "page"
    )


def _advance_past_matches(app, monkeypatch):
    # Control only time: authorization, validation, persistence and scoring stay real.
    after_start = app.now + timedelta(days=2)
    monkeypatch.setattr("app.tma_api._utc_now", lambda: after_start)
    monkeypatch.setattr(
        "app.contest_service._resolve_now_utc",
        lambda now_utc: now_utc or after_start,
    )
    app.page.clock.set_system_time(after_start)


def _result_section(app, match_id):
    return app.page.locator(".match-result-section").filter(
        has=app.page.locator(f"#match-{match_id}-result-home-score")
    )


def _fill_match_result(app, match_id, home, away):
    section = _result_section(app, match_id)
    if section.locator("details").get_attribute("open") is None:
        section.locator("summary").click()
    section.locator(f"#match-{match_id}-result-home-score").fill(str(home))
    section.locator(f"#match-{match_id}-result-away-score").fill(str(away))
    return section


def _submit_match_result(app, match_id, expected, *, created):
    path = f"{app.contest_path}/matches/{match_id}/result"
    section = _result_section(app, match_id)
    with app.page.expect_response(
        lambda response: (
            response.url.endswith(path) and response.request.method == "PUT"
        )
    ) as response_info:
        section.get_by_role(
            "button",
            name="Сохранить результат" if created else "Сохранить изменения",
            exact=True,
        ).click()
    response = response_info.value
    assert response.status == (201 if created else 200)
    assert response.json() == {"result": expected, "was_created": created}
    expected_payload = dict(expected)
    if expected_payload["advancing_team_id"] is None:
        del expected_payload["advancing_team_id"]
    assert app.saves(path)[-1].payload == expected_payload
    _expect(section.locator(".form-message")).to_have_text(
        "Результат сохранён." if created else "Результат обновлён."
    )
    _expect(section.locator(".match-result-summary-title")).to_have_text(
        f"Счёт после 90 минут: {expected['home_score']} : {expected['away_score']}"
    )
    _expect(section.locator("xpath=..").locator(".match-status")).to_have_text(
        "Завершён"
    )
    if expected["advancing_team_id"] is not None:
        _expect(section.locator("input[type=radio]:checked")).to_have_value(
            str(expected["advancing_team_id"])
        )
    stored = next(m for m in app.refresh_contest()["matches"] if m["id"] == match_id)
    assert stored["status"] == "finished"
    assert stored["result"] == expected
    return stored


def _assert_leaderboard(app, *, points, calculated, match_predictions):
    entries = app.refresh_contest()["leaderboard"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["place"] == 1
    assert entry["total_points"] == points
    assert entry["calculated_predictions_count"] == calculated
    assert entry["match_predictions_count"] == match_predictions
    app.open("leaderboard")
    _expect(app.page.locator(".leaderboard-row")).to_have_count(1)
    _expect(app.page.locator(".leaderboard-place")).to_have_text("1.")
    _expect(app.page.locator(".leaderboard-points")).to_have_text(
        f"{points} " + ("балла" if points in {3, 4} else "баллов")
    )
    _expect(app.page.locator(".leaderboard-predictions")).to_have_text(
        f"Прогнозов: {calculated}+0 из {calculated}"
    )


def test_official_result_form_is_unavailable_before_match_start(browser_app):
    app = browser_app
    _open_management_contest(app)
    section = app.page.locator(".match-result-section")
    _expect(section).to_contain_text("Результат можно внести после начала матча.")
    _expect(section.locator("form")).to_have_count(0)
    assert app.refresh_contest()["matches"][0]["result"] is None
    assert app.saves(f"{app.contest_path}/matches/{app.matches[0]['id']}/result") == []


@pytest.mark.parametrize(
    ("initial_score", "initial_side", "corrected_score", "corrected_side", "points"),
    [
        ((2, 1), "home", (0, 2), "away", 0),
        ((1, 1), "away", (1, 1), "home", 3),
    ],
    ids=["score-and-winner-correction", "draw-winner-correction"],
)
def test_single_match_result_and_correction_preserve_input_and_recalculate_points(
    browser_app,
    monkeypatch,
    initial_score,
    initial_side,
    corrected_score,
    corrected_side,
    points,
):
    app = browser_app
    match = app.matches[0]
    match_id = match["id"]
    predicted = {
        "predicted_home_score": initial_score[0],
        "predicted_away_score": initial_score[1],
        "predicted_advancing_team_id": match[f"{initial_side}_team_id"],
    }
    response = app.request(
        "PUT", f"{app.contest_path}/matches/{match_id}/prediction", json=predicted
    )
    assert response.status_code == 201, response.text
    saved_prediction = response.json()["prediction"]
    _advance_past_matches(app, monkeypatch)
    _open_management_contest(app)
    path = f"{app.contest_path}/matches/{match_id}/result"
    section = _fill_match_result(app, match_id, *initial_score)
    app.advance()
    assert app.saves(path) == [], "Official results must wait for explicit submit"
    if initial_score == (1, 1):
        section.get_by_role("button", name="Сохранить результат", exact=True).click()
        _expect(section.locator(".form-message")).to_contain_text(
            "При ничейном счёте после 90 минут выберите победителя"
        )
        assert app.saves(path) == []
        assert app.refresh_contest()["matches"][0]["result"] is None
        section.locator(f"#match-{match_id}-result-advancing-{initial_side}").check()

    stored = _submit_match_result(
        app,
        match_id,
        {
            "home_score": initial_score[0],
            "away_score": initial_score[1],
            "advancing_team_id": match[f"{initial_side}_team_id"],
        },
        created=True,
    )
    assert stored["prediction"] == saved_prediction
    assert stored["prediction_score"] == {
        "total_points": 4,
        "awards": [
            {"type": "exact_score", "points": 3},
            {"type": "advancing_team", "points": 1},
        ],
    }
    _assert_leaderboard(app, points=4, calculated=1, match_predictions=1)

    _open_management_contest(app)
    section = _fill_match_result(app, match_id, *corrected_score)
    if corrected_score == (1, 1):
        section.locator(f"#match-{match_id}-result-advancing-{corrected_side}").check()
    app.advance()
    assert len(app.saves(path)) == 1, "Editing must not autosave an official result"
    stored = _submit_match_result(
        app,
        match_id,
        {
            "home_score": corrected_score[0],
            "away_score": corrected_score[1],
            "advancing_team_id": match[f"{corrected_side}_team_id"],
        },
        created=False,
    )
    assert len(app.saves(path)) == 2
    assert stored["prediction"] == saved_prediction
    # Explicit business outcomes, independent of the production scoring helpers:
    # wrong score and winner = 0; the same exact draw with wrong winner = 3.
    assert stored["prediction_score"] == {
        "total_points": points,
        "awards": [{"type": "exact_score", "points": 3}] if points == 3 else [],
    }
    _assert_leaderboard(app, points=points, calculated=1, match_predictions=1)


@pytest.mark.parametrize("resolution", ["extra_time", "penalties"])
def test_pair_result_and_correction_keep_ninety_minute_scores_and_recalculate_passage(
    browser_app, monkeypatch, resolution
):
    app = browser_app
    response = app.request(
        "POST",
        f"{app.contest_path}/two-legged-ties",
        json={
            "first_team_id": app.teams[2]["id"],
            "second_team_id": app.teams[3]["id"],
            "first_leg_starts_at_utc": app.iso_after(seconds=3600),
            "second_leg_starts_at_utc": app.iso_after(seconds=86400),
            "round_key": "playoff",
        },
    )
    assert response.status_code == 201, response.text
    tie = response.json()["two_legged_tie"]
    tie_path = f"{app.contest_path}/two-legged-ties/{tie['id']}"
    leg_ids = [tie["first_leg_match_id"], tie["second_leg_match_id"]]
    for match_id in leg_ids:
        prediction = app.request(
            "PUT",
            f"{app.contest_path}/matches/{match_id}/prediction",
            json={"predicted_home_score": 1, "predicted_away_score": 0},
        )
        assert prediction.status_code == 201, prediction.text
    prediction = app.request(
        "PUT",
        f"{tie_path}/prediction",
        json={"predicted_advancing_team_id": tie["first_team"]["id"]},
    )
    assert prediction.status_code == 201, prediction.text
    _advance_past_matches(app, monkeypatch)
    _open_management_contest(app)
    for match_id in leg_ids:
        section = _fill_match_result(app, match_id, 1, 0)
        _expect(section.get_by_role("radio")).to_have_count(0)
        _submit_match_result(
            app,
            match_id,
            {"home_score": 1, "away_score": 0, "advancing_team_id": None},
            created=True,
        )

    # First-leg home is A; second-leg home is B. Regulation aggregate is 1:1.
    # ET 0:1 or penalties 4:5 in the second leg advances A; reversing it advances B.
    for correction, winner_side, points in [
        (False, "first_team", 7),
        (True, "second_team", 6),
    ]:
        if correction:
            _open_management_contest(app)
        section = app.page.locator(".two-legged-tie-result-section")
        section.locator("summary").click()
        section.get_by_role("combobox", name="Прошла дальше", exact=True).select_option(
            ""
        )
        extra_time = (1, 0) if correction else (0, 1)
        if resolution == "penalties":
            extra_time = (0, 0)
        penalties = (5, 4) if correction else (4, 5)
        if resolution == "extra_time":
            penalties = (None, None)
        grids = section.locator(".two-legged-tie-score-grid")
        for grid, scores in [(grids.nth(0), extra_time), (grids.nth(1), penalties)]:
            for team, value in zip([tie["second_team"], tie["first_team"]], scores):
                grid.get_by_label(team["name"], exact=True).fill(
                    "" if value is None else str(value)
                )
        app.advance()
        assert len(app.saves(f"{tie_path}/result")) == int(correction)
        payload = {
            "advancing_team_id": None,
            "second_leg_extra_time_home_score": extra_time[0],
            "second_leg_extra_time_away_score": extra_time[1],
            "second_leg_home_penalty_score": penalties[0],
            "second_leg_away_penalty_score": penalties[1],
        }
        with app.page.expect_response(
            lambda response: (
                response.url.endswith(f"{tie_path}/result")
                and response.request.method == "PUT"
            )
        ) as response_info:
            section.get_by_role(
                "button",
                name="Сохранить исправление" if correction else "Сохранить итог пары",
                exact=True,
            ).click()
        expected_result = {
            **payload,
            "advancing_team_id": tie[winner_side]["id"],
            "aggregate_first_team_score": 1,
            "aggregate_second_team_score": 1,
            "resolution_method": resolution,
        }
        assert response_info.value.status == (200 if correction else 201)
        assert response_info.value.json() == {
            "result": expected_result,
            "was_created": not correction,
        }
        assert app.saves(f"{tie_path}/result")[-1].payload == payload
        _expect(section.locator(".match-prediction-closed")).to_contain_text(
            f"Сумма за 90 минут: 1 : 1. Прошла дальше: {tie[winner_side]['name']}"
        )
        contest = app.refresh_contest()
        saved_tie = next(t for t in contest["two_legged_ties"] if t["id"] == tie["id"])
        assert saved_tie["result"] == expected_result
        assert saved_tie["awarded_points"] == (0 if correction else 1)
        assert saved_tie["prediction"] == {"advancing_team_id": tie["first_team"]["id"]}
        saved_legs = [m for m in contest["matches"] if m["id"] in leg_ids]
        assert {match["id"] for match in saved_legs} == set(leg_ids)
        for match in saved_legs:
            assert match["status"] == "finished"
            assert match["result"] == {
                "home_score": 1,
                "away_score": 0,
                "advancing_team_id": None,
            }
            assert match["prediction"] == {
                "home_score": 1,
                "away_score": 0,
                "advancing_team_id": None,
            }
            assert match["prediction_score"] == {
                "total_points": 3,
                "awards": [{"type": "exact_score", "points": 3}],
            }
        _assert_leaderboard(app, points=points, calculated=3, match_predictions=2)
