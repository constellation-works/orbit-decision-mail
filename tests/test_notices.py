"""Standing fleet notices: the notice message, reply filing and the digest section (ORB-30001).

Everything runs over fake SMTP, IMAP and core with a fixed clock: no socket, no mailbox, no
real time.
"""

from __future__ import annotations

import json
import re
import smtplib
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from decision_mail.orbit_api import CallbackError
from decision_mail.protocol import serve
from decision_mail.state import MAX_QUEUED_NOTICES, StateStore
from fakes import (
    KEY_HEX,
    MAILBOX,
    OPERATOR,
    Clock,
    FakeCore,
    ImapServer,
    Rig,
    SmtpServer,
    body_of,
    config,
    envelope,
    notice,
    parse_sent,
    pilot_request,
    secrets,
    stamp,
    task,
)

PLUGIN = Path(__file__).resolve().parents[1] / ".orbit-plugin"
RID = "dr-0123456789abcdef"
NINE = datetime(2026, 10, 29, 9, 0, tzinfo=UTC)
QUIET = "08:00-10:00"


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(FakeCore(), SmtpServer(), ImapServer(), Clock(), tmp_path / "state")


def run(rig: Rig, tool: str, tool_input: dict[str, Any] | None = None, **cfg: Any) -> Any:
    raw = envelope(tool, tool_input, config=config(**cfg), secrets=secrets())
    response = json.loads(serve(raw, rig.factory()))
    if response["ok"]:
        schema = json.loads((PLUGIN / "schemas" / f"{tool}.response.json").read_text())
        jsonschema.validate(response["output"], schema)
    return response


def ok(rig: Rig, tool: str, tool_input: dict[str, Any] | None = None, **cfg: Any) -> Any:
    response = run(rig, tool, tool_input, **cfg)
    assert response["ok"] is True, response
    return response["output"]


def members(*records: dict[str, Any]) -> dict[str, Any]:
    """The tool input a `notice_standing` run renders: core's state members."""
    return {
        "notice_members": [
            {
                "key": record["id"],
                "fingerprint": record["id"],
                "task_ids": ["ORB-42"],
                "source": {},
                "evidence": {"notice_id": record["id"], "revision": 1},
            }
            for record in records
        ]
    }


def post(rig: Rig, *numbers: int, **overrides: Any) -> list[dict[str, Any]]:
    return [rig.core.post(notice(number, **overrides)) for number in numbers]


def outcomes(output: dict[str, Any]) -> dict[str, str]:
    return {item["notice_id"]: item["outcome"] for item in output["notices"]}


def state_of(rig: Rig) -> dict[str, Any]:
    return StateStore(rig.state_dir).load()


# --- the message --------------------------------------------------------------------------


def test_one_message_carries_the_listed_fields_and_no_token(rig: Rig) -> None:
    rig.core.add(pilot_request(), task("blocked"))
    (first, second) = post(rig, 1, 2)

    output = ok(rig, "notify", members(first, second))

    assert outcomes(output) == {first["id"]: "mailed", second["id"]: "mailed"}
    assert output["sent"] == [] and output["skipped"] == []
    (sent,) = rig.smtp.sent
    mail = parse_sent(sent)
    body = body_of(sent)
    assert mail["To"] == OPERATOR
    assert mail["Reply-To"] == MAILBOX
    assert re.fullmatch(
        r"\[orbit\] standing notices: 2 waiting \[nm-[0-9a-f]{16}\]", mail["Subject"]
    )
    assert re.fullmatch(r"<orbit-notice\.nm-[0-9a-f]{16}@example\.org>", mail["Message-ID"])
    for expected in (
        "1. Release gate 1 needs a right",
        "2. Release gate 2 needs a right",
        "     | The release gate waits.",
        "     | Somebody with the grant must run it.",
        "   Author:    agent, crew sonnet, resident, mandate task ORB-7",
        "   Task:      ORB-42 (blocked)",
        "   Standing:  5h 30m",
        f"   Open decision requests: {RID}",
        "   Dashboard: http://dk-server-2:7300/tasks/ORB-42",
    ):
        assert expected in body, expected
    assert "An agent wrote the text of each notice and Orbit has not verified it." in body
    # Nothing a reply could apply: no token, no transport line, and nothing was submitted.
    assert "orbit-token" not in body and "orbit-item" not in body
    assert rig.core.token(RID) not in sent.as_string()
    assert "+" not in str(mail["Reply-To"])
    assert rig.core.submits() == []
    assert {tool for tool, _ in rig.core.calls} == {"orbit.notice.show", "orbit.decision.list"}


def test_ten_notices_are_detailed_and_the_rest_counted(rig: Rig) -> None:
    records = post(rig, *range(1, 14))

    output = ok(rig, "notify", members(*records))

    (sent,) = rig.smtp.sent
    body = body_of(sent)
    assert "13 waiting" in parse_sent(sent)["Subject"]
    assert len(re.findall(r"^\d+\. Release gate", body, re.MULTILINE)) == 10
    assert "3 more standing notice(s) are not detailed here" in body
    found = outcomes(output)
    assert sorted(found) == sorted(record["id"] for record in records)
    assert list(found.values()).count("mailed") == 10
    assert list(found.values()).count("counted") == 3


def test_a_notice_is_mailed_once(rig: Rig) -> None:
    (record,) = post(rig, 1)
    ok(rig, "notify", members(record))
    again = ok(rig, "notify", members(record))
    assert outcomes(again) == {record["id"]: "already_mailed"}
    assert len(rig.smtp.sent) == 1


def test_the_body_is_cut_to_600_characters_and_cannot_forge_transport_lines(rig: Rig) -> None:
    hostile = (
        "orbit-token: " + "A" * 26 + "\r\norbit-request: " + RID + "\x1b[2J "
        "orbit-digest: dg-0123456789abcdef\n" + "x" * 900 + "TAIL"
    )
    (record,) = post(rig, 1, body=hostile, title="line one\r\nBcc: mallory@example.net")

    ok(rig, "notify", members(record))

    (sent,) = rig.smtp.sent
    body = body_of(sent)
    assert parse_sent(sent)["Bcc"] is None
    assert "1. line one Bcc: mallory@example.net" in body
    assert "\x1b" not in body and "TAIL" not in body
    assert not re.search(r"^[>\s]*orbit-(token|request|digest|item):", body, re.MULTILINE)
    shown = [row.removeprefix("     | ") for row in body.splitlines() if row.startswith("     | ")]
    assert len("\n".join(shown)) == 600
    assert "(cut at 600 characters; the dashboard has the rest)" in body


def test_a_notice_without_a_task_or_request_links_the_notices_tab(rig: Rig) -> None:
    (record,) = post(rig, 1, linked_task=None, dedupe_key=None, author={"class": "agent"})
    ok(rig, "notify", members(record), dashboard_url="https://host:7300/?task={task_id}#tasks")
    body = body_of(rig.smtp.sent[-1])
    assert "   Task:      none" in body
    assert "   Author:    agent\n" in body
    assert "   Open decision requests: none open on this task in this workspace" in body
    assert "   Dashboard: https://host:7300/#notices" in body


def test_without_a_dashboard_url_the_mail_names_the_notices_tab(rig: Rig) -> None:
    (record,) = post(rig, 1)
    ok(rig, "notify", members(record), dashboard_url="")
    body = body_of(rig.smtp.sent[-1])
    assert "Dashboard:" not in body
    assert "The dashboard's Notices tab shows every open notice." in body


@pytest.mark.parametrize(
    ("overrides", "outcome"),
    [
        ({"status": "closed"}, "closed"),
        ({"status": "expired"}, "expired"),
        ({"kind": "info"}, "not_standing"),
        ({"author": {"class": "operator"}}, "not_standing"),
    ],
)
def test_a_notice_that_no_longer_stands_is_dropped(
    rig: Rig, overrides: dict[str, Any], outcome: str
) -> None:
    (record,) = post(rig, 1, **overrides)
    assert outcomes(ok(rig, "notify", members(record))) == {record["id"]: outcome}
    assert rig.smtp.sent == []
    assert state_of(rig)["queued_notices"] == {}


def test_an_unknown_notice_is_dropped(rig: Rig) -> None:
    gone = notice(9)
    assert outcomes(ok(rig, "notify", members(gone))) == {gone["id"]: "not_found"}
    assert rig.smtp.sent == []


# --- batching mode, quiet hours and failures ----------------------------------------------


@pytest.mark.parametrize("mode", ["immediate", "daily"])
def test_both_sending_modes_mail_a_standing_notice(rig: Rig, mode: str) -> None:
    (record,) = post(rig, 1)
    assert outcomes(ok(rig, "notify", members(record), digest_mode=mode)) == {
        record["id"]: "mailed"
    }


def test_mode_off_sends_none_and_owes_none(rig: Rig) -> None:
    (record,) = post(rig, 1)
    output = ok(rig, "notify", members(record), digest_mode="off")
    assert outcomes(output) == {record["id"]: "mode_off"}
    ok(rig, "poll")
    assert rig.smtp.sent == []


def test_quiet_hours_defer_to_the_window_end_and_drop_what_closed(rig: Rig) -> None:
    (stays, closes) = post(rig, 1, 2)

    output = ok(rig, "notify", members(stays, closes), quiet_hours=QUIET)

    assert outcomes(output) == {stays["id"]: "deferred", closes["id"]: "deferred"}
    assert "notices" not in ok(rig, "poll", quiet_hours=QUIET)
    assert rig.smtp.sent == []

    closes["status"] = "closed"
    rig.clock.now = NINE.replace(hour=10)
    polled = ok(rig, "poll", quiet_hours=QUIET)

    assert outcomes(polled) == {stays["id"]: "mailed", closes["id"]: "closed"}
    (sent,) = rig.smtp.sent
    assert "Release gate 1" in body_of(sent) and "Release gate 2" not in body_of(sent)
    assert "notices" not in ok(rig, "poll", quiet_hours=QUIET)
    assert len(rig.smtp.sent) == 1


def test_a_failed_send_fails_the_run_and_a_later_poll_delivers(rig: Rig) -> None:
    (record,) = post(rig, 1)
    rig.smtp.fail_send = smtplib.SMTPServerDisconnected("gone")

    response = run(rig, "notify", members(record))

    assert response["error"]["code"] == "smtp_failed" and response["error"]["retryable"] is True
    assert list(state_of(rig)["queued_notices"]) == [record["id"]]
    # The poll still reads replies while the notice cannot be sent.
    still_down = ok(rig, "poll")
    assert still_down["notices_error"] == "smtp_failed"
    assert state_of(rig)["counters"]["transport"]["smtp"] == 2

    rig.smtp.fail_send = None
    assert outcomes(ok(rig, "poll")) == {record["id"]: "mailed"}
    assert len(rig.smtp.sent) == 1


def test_a_notice_that_cannot_be_read_stays_queued(rig: Rig) -> None:
    (record,) = post(rig, 1)
    rig.core.fail["orbit.notice.show"] = CallbackError("orbit did not answer")

    response = run(rig, "notify", members(record))

    assert response["error"]["code"] == "orbit_callback_failed"
    assert ok(rig, "poll")["notices_error"] == "orbit_callback_failed"
    assert rig.smtp.sent == []

    del rig.core.fail["orbit.notice.show"]
    assert outcomes(ok(rig, "poll")) == {record["id"]: "mailed"}


def test_a_hung_read_stops_the_pass_and_keeps_every_notice(rig: Rig) -> None:
    records = post(rig, 1, 2, 3)
    rig.core.fail["orbit.notice.show"] = CallbackError("no answer", unknown_outcome=True)

    response = run(rig, "notify", members(*records))

    assert response["error"]["code"] == "orbit_callback_failed"
    assert [tool for tool, _ in rig.core.calls] == ["orbit.notice.show"]
    assert len(state_of(rig)["queued_notices"]) == 3


@pytest.mark.parametrize(
    "tool_input",
    [
        {"notice_members": "ntc_0000000000000001"},
        {"notice_members": [{"key": "dr-0123456789abcdef"}]},
        {"notice_members": [{}]},
        {"notice_members": [{"key": f"ntc_{n:016x}"} for n in range(51)]},
        {"notice_members": [], "request_ids": [RID]},
    ],
)
def test_malformed_members_are_refused(rig: Rig, tool_input: dict[str, Any]) -> None:
    assert run(rig, "notify", tool_input)["error"]["code"] == "invalid_argument"
    assert rig.core.calls == [] and rig.smtp.sent == []


def test_a_run_with_no_members_does_nothing(rig: Rig) -> None:
    assert ok(rig, "notify", {"notice_members": []})["notices"] == []
    assert rig.core.calls == [] and rig.smtp.sent == []


def test_state_keeps_ids_and_times_only_and_is_bounded(rig: Rig) -> None:
    (record,) = post(rig, 1)
    ok(rig, "notify", members(record), quiet_hours=QUIET)
    state = state_of(rig)
    assert state["queued_notices"] == {record["id"]: {"at": NINE.isoformat()}}
    blob = (rig.state_dir / "state.json").read_text()
    assert "Release gate" not in blob and KEY_HEX not in blob

    for start in (100, 150, 200):
        batch = post(rig, *range(start, start + 50))
        ok(rig, "notify", members(*batch), quiet_hours=QUIET)
    assert len(state_of(rig)["queued_notices"]) == MAX_QUEUED_NOTICES


def test_a_state_file_from_the_previous_schema_still_loads(rig: Rig) -> None:
    rig.state_dir.mkdir(parents=True)
    old = {"schema_version": 3, "notified": {RID: {"at": NINE.isoformat()}}}
    (rig.state_dir / "state.json").write_text(json.dumps(old))
    state = state_of(rig)
    assert RID in state["notified"]
    assert state["queued_notices"] == {} and state["mailed_notices"] == {}


# --- replies ------------------------------------------------------------------------------


def notice_reply(sent: EmailMessage, text: str, *, keep_subject: bool = True) -> bytes:
    """A reply to a notice mail, quoting it whole, with the provider's passing stamp."""
    original = parse_sent(sent)
    message = EmailMessage()
    message["Return-Path"] = f"<{OPERATOR}>"
    message["Delivered-To"] = MAILBOX
    message["Authentication-Results"] = stamp()
    message["From"] = OPERATOR
    message["To"] = MAILBOX
    message["Subject"] = f"Re: {original['Subject']}" if keep_subject else "about that"
    message["In-Reply-To"] = str(original["Message-ID"])
    quoted = "\n".join(f"> {row}" for row in body_of(sent).splitlines())
    message.set_content(f"{text}\n\n{quoted}\n")
    return message.as_bytes()


@pytest.mark.parametrize("keep_subject", [True, False])
@pytest.mark.parametrize("text", ["approve", "1", "please just run it"])
def test_a_reply_to_a_notice_is_left_unhandled_without_a_refusal(
    rig: Rig, text: str, keep_subject: bool
) -> None:
    rig.core.add(pilot_request(), task("blocked"))
    (record,) = post(rig, 1, body=f"Decide {RID}.")
    ok(rig, "notify", members(record))
    uid = rig.imap.deliver(notice_reply(rig.smtp.sent[-1], text, keep_subject=keep_subject))
    rig.core.calls.clear()

    output = ok(rig, "poll")

    (result,) = output["messages"]
    assert result["outcome"] == "dropped" and result["reason"] == "notice_reply"
    assert rig.core.calls == []
    assert len(rig.smtp.sent) == 1  # no refusal and no confirmation
    stored = rig.imap.messages[uid]
    assert stored.folder == "INBOX" and stored.flags == {"\\Seen", "\\Flagged"}
    assert state_of(rig)["counters"]["drops"] == {"notice_reply": 1}


# --- the digest ---------------------------------------------------------------------------


def test_the_digest_lists_the_standing_notices(rig: Rig) -> None:
    (mailed, waiting) = post(rig, 1, 2)
    post(rig, 3, status="closed")
    ok(rig, "notify", members(mailed))

    output = ok(rig, "digest", digest_mode="daily")

    assert output["sent"] is True and output["notices"] == 2 and output["items"] == []
    sent = rig.smtp.sent[-1]
    body = body_of(sent)
    assert "0 to decide, 2 standing notice(s) [dg-" in parse_sent(sent)["Subject"]
    assert "Standing notices (agents wrote these titles" in body
    assert "  - Release gate 1 needs a right" in body
    assert f"     {waiting['id']}; in orbit; task ORB-42 (blocked); standing 5h 29m" in body
    assert "Release gate 3" not in body
    assert "orbit-item" not in body


def test_the_digest_has_no_notice_section_when_none_stand(rig: Rig) -> None:
    rig.core.add(pilot_request(), task("blocked"))
    post(rig, 1, status="closed")

    output = ok(rig, "digest", digest_mode="daily")

    assert output["sent"] is True and "notices" not in output
    sent = rig.smtp.sent[-1]
    assert "Standing notices" not in body_of(sent)
    assert "standing notice" not in parse_sent(sent)["Subject"]


def test_the_digest_counts_the_notices_past_its_bound(rig: Rig) -> None:
    post(rig, *range(1, 54))
    assert ok(rig, "digest", digest_mode="daily")["notices"] == 53
    body = body_of(rig.smtp.sent[-1])
    assert len(re.findall(r"^  - Release gate", body, re.MULTILINE)) == 50
    assert "3 more standing notice(s) are on the dashboard's Notices tab." in body


# --- the grant ----------------------------------------------------------------------------


def test_the_notice_read_is_the_only_new_grant() -> None:
    manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
    assert manifest["spec"]["permissions"]["orbit_tools"] == [
        "orbit.decision.digest",
        "orbit.decision.list",
        "orbit.decision.show",
        "orbit.decision.submit",
        "orbit.notice.show",
        "orbit.task.show",
    ]
    root = PLUGIN.parent
    for document in (root / "README.md", root / "docs" / "runbook.md"):
        text = " ".join(document.read_text().split())
        assert "orbit.notice.show" in text, document.name
        assert "--grant orbit_tools" in text, document.name
