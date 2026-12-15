"""Stage 2's pure rules (household design §15.2, §7): no Home Assistant, every bound both sides."""

from datetime import datetime

import pytest

from custom_components.vornik import work

H = 3600.0


def _e(label: str, started: float, **kw) -> work.Entry:
    return work.Entry(
        run_ref=f"r-{label}", label=label, workflow="deep-research", area="a", satellite="s",
        deliver="room", started=started, push_token=f"t-{label}", **kw,
    )


# ---------------------------------------------------------------- request and label


def test_request_bounds() -> None:
    assert work.clean_request("  x  ") == "x"
    assert work.clean_request("x" * work.REQUEST_MAX) == "x" * work.REQUEST_MAX
    assert work.clean_request("x" * (work.REQUEST_MAX + 1)) is None
    assert work.clean_request("   ") is None
    assert work.clean_request(None) is None


def test_label_is_first_words_cut_at_a_word() -> None:
    assert work.label_of("find flights to Lisbon in May") == "find flights to Lisbon in May"
    long = "compare the three cheapest electricity tariffs for a family house"
    label = work.label_of(long)
    assert len(label) <= work.LABEL_MAX
    assert long.startswith(label)
    assert not label.endswith(" ")
    assert work.label_of("a" * 60) == "a" * work.LABEL_MAX


# ---------------------------------------------------------------- which


def test_which_latest_and_none_give_newest() -> None:
    now = 100 * H
    entries = [_e("older", now - 2 * H), _e("newer", now - H)]
    for which in (None, "", "latest", " Latest "):
        found, choices = work.resolve(entries, which, now)
        assert found.label == "newer" and choices == []


def test_which_exact_then_prefix_and_never_guesses() -> None:
    now = 100 * H
    entries = [_e("flights to Lisbon", now - 3 * H), _e("flights to Porto", now - 2 * H),
               _e("tariffs", now - H)]
    assert work.resolve(entries, "TARIFFS", now)[0].label == "tariffs"
    assert work.resolve(entries, "flights to porto", now)[0].label == "flights to Porto"
    found, choices = work.resolve(entries, "flights", now)
    assert found is None
    assert [c.label for c in choices] == ["tariffs", "flights to Porto", "flights to Lisbon"]
    found, choices = work.resolve(entries, "weather", now)
    assert found is None and len(choices) == 3


def test_which_sees_seven_days_and_five_entries() -> None:
    now = 100 * 24 * H
    old = _e("old", now - 7 * 24 * H - 1)
    edge = _e("edge", now - 7 * 24 * H)
    assert work.resolve([old], "old", now)[0] is None
    assert work.resolve([edge], "edge", now)[0].label == "edge"
    many = [_e(f"job {i}", now - (10 - i) * H) for i in range(8)]
    assert len(work.resolve(many, "nothing", now)[1]) == work.LIST_MAX


# ---------------------------------------------------------------- the ladder


@pytest.mark.parametrize(
    ("deliver", "attempt", "target"),
    [("room", 1, "room"), ("room", 3, "room"), ("room", 4, "phone"), ("room", 6, "phone"),
     ("phone", 1, "phone"), ("phone", 3, "phone")],
)
def test_ladder_targets(deliver, attempt, target) -> None:
    assert work.target_for(deliver, attempt) == target


@pytest.mark.parametrize(
    ("deliver", "failed", "minutes"),
    [("room", 1, 5), ("room", 2, 15), ("room", 3, 45), ("room", 4, 5), ("room", 5, 15),
     ("room", 6, None), ("phone", 1, 5), ("phone", 2, 15), ("phone", 3, None)],
)
def test_ladder_delays(deliver, failed, minutes) -> None:
    assert work.next_delay(deliver, failed) == minutes


# ---------------------------------------------------------------- the night hold


def _at(hour: int, minute: int = 0, day: int = 15) -> datetime:
    return datetime(2026, 12, day, hour, minute)


EARLY = _at(6)  # the hold began at 06:00, so 09:00 the same day releases it


@pytest.mark.parametrize(
    ("night", "presence", "sat_up", "when", "held_at", "action"),
    [
        (False, "on", True, _at(7), EARLY, "announce"),        # 1
        (False, "on", True, _at(10), EARLY, "announce"),       # 1 wins over 2
        (True, "on", True, _at(9), EARLY, "phone"),            # 2, at 09:00 exactly
        (False, "off", True, _at(9), EARLY, "phone"),          # 2
        (True, "on", True, _at(8, 59), EARLY, "hold"),         # 3
        (False, "on", False, _at(8), EARLY, "phone"),          # 4, satellite down
        (False, "unavailable", True, _at(8), EARLY, "phone"),  # 4
        (False, "unknown", True, _at(8), EARLY, "phone"),      # 4
        (False, None, True, _at(8), EARLY, "phone"),           # 4, no presence sensor
        (False, "off", True, _at(8), EARLY, "hold"),           # 5
        # Issue #2: a hold that begins in the evening waits for the NEXT 09:00.
        (True, "on", True, _at(22, 30), _at(22, 26), "hold"),           # 3, not 2
        (False, "off", True, _at(22, 30), _at(22, 26), "hold"),         # 5, not 2
        (True, "on", True, _at(8, 59, 16), _at(22, 26), "hold"),        # 3, next morning
        (True, "on", True, _at(9, 0, 16), _at(22, 26), "phone"),        # 2, next 09:00
        # A hold that begins before noon belongs to the night just ending: released at once.
        (True, "on", True, _at(9, 31), _at(9, 30), "phone"),            # 2, began 09:30
        (True, "on", True, _at(11, 59), _at(11, 59), "phone"),          # 2, began 11:59
        # From noon on, it belongs to the coming night: the next day's 09:00.
        (True, "on", True, _at(23, 0), _at(12, 0), "hold"),             # 3, began 12:00
        (True, "on", True, _at(9, 0, 16), _at(12, 0), "phone"),         # 2, next 09:00
    ],
)
def test_hold_decision(night, presence, sat_up, when, held_at, action) -> None:
    assert work.hold_decision(night, presence, sat_up, when, held_at) == action


# ---------------------------------------------------------------- broker inputs


def test_broker_inputs_fill_one_string_field() -> None:
    schema = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}
    assert work.broker_inputs(schema, "what is due") == {"question": "what is due"}


def test_broker_inputs_one_required_string_among_optionals() -> None:
    schema = {"type": "object",
              "properties": {"topic": {"type": "string"}, "limit": {"type": "integer"}},
              "required": ["topic"]}
    assert work.broker_inputs(schema, "invoices") == {"topic": "invoices"}


def test_broker_inputs_no_fields_takes_nothing() -> None:
    assert work.broker_inputs({"type": "object", "properties": {}}, "x") == {}
    assert work.broker_inputs(None, "x") == {}


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
         "required": ["a", "b"]},
        {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]},
        {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}},
    ],
    ids=["two required", "required not a string", "two optional strings"],
)
def test_broker_inputs_refuses_what_it_cannot_fill(schema) -> None:
    assert work.broker_inputs(schema, "x") is None


# ---------------------------------------------------------------- results and states


def test_result_text_ordinary_artifacts() -> None:
    speech, text = work.result_text(
        {"status": "COMPLETED", "artifacts": [{"name": "report.md", "content": "Findings."},
                                             {"name": "notes.md", "content": "More."}]})
    assert speech is None
    assert "Findings." in text and "More." in text


def test_result_text_broker_output_with_speech() -> None:
    speech, text = work.result_text(
        {"status": "COMPLETED", "output": {"speech": "Two invoices are unpaid.", "items": [1, 2]}})
    assert speech == "Two invoices are unpaid."
    assert "items" in text


def test_speech_is_bounded() -> None:
    speech, _ = work.result_text({"output": {"speech": "x" * 500}})
    assert speech is not None and len(speech) <= work.SPEECH_MAX


@pytest.mark.parametrize(
    ("status", "kind"),
    [("COMPLETED", "end"), ("FAILED", "end"), ("CANCELLED", "end"), ("CLOSED", "end"),
     ("AWAITING_INPUT", "waiting"), ("AWAITING_APPROVAL", "waiting"), ("PAUSED", "waiting"),
     ("RUNNING", "running"), ("QUEUED", "running"), ("AWAITING_EXTERNAL", "running"),
     ("", "running")],
)
def test_status_kind(status, kind) -> None:
    assert work.status_kind(status) == kind


def test_entry_round_trips() -> None:
    e = _e("x", 5.0, task_id="t1", state="waiting", attempts=2, retry_at=9.0, waiting_since=7.0)
    assert work.Entry.from_dict(e.to_dict()) == e


def test_final_states() -> None:
    now = 100 * H
    assert work.is_final(_e("a", now, state="delivered"), now)
    assert work.is_final(_e("a", now, state="undelivered"), now)
    assert not work.is_final(_e("a", now - 23 * H, state="unconfirmed"), now)
    assert work.is_final(_e("a", now - 24 * H, state="unconfirmed"), now)
    for state in ("pending", "running", "waiting", "held"):
        assert not work.is_final(_e("a", now - 29 * 24 * H, state=state), now)


@pytest.mark.parametrize(
    ("output", "speech", "text"),
    [
        ('<untrusted_content source="broker_egress">\nFlights to Lisbon start at 80 euros.\n</untrusted_content>',
         None, "Flights to Lisbon start at 80 euros."),
        ({"speech": '<untrusted_content source="broker_egress">Two invoices are due.</untrusted_content>'},
         "Two invoices are due.", None),
        ("Plain text stays as it is.", None, "Plain text stays as it is."),
    ],
    ids=["wrapped string", "wrapped speech", "plain"],
)
def test_vornik_untrusted_wrapper_is_not_spoken_or_sent(output, speech, text) -> None:
    # Vornik labels broker egress for a model; a phone or a speaker must not show the tags.
    got_speech, got_text = work.result_text({"output": output}, for_people=True)
    assert got_speech == speech
    assert "untrusted_content" not in got_text
    if text is not None:
        assert got_text == text


@pytest.mark.parametrize(
    ("service", "said"),
    [("mobile_app_kitchen_tablet", "kitchen tablet"), ("mobile_app_x", "x"), ("pixel_7", "pixel 7")],
)
def test_phone_name(service, said) -> None:
    assert work.phone_name(service) == said
