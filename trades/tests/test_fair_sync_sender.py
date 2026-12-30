"""mt5/fair_sync_sender.py: sends the check-ins the FAIR Sync EA saves when SendFromFile is on."""
import importlib.util
import json
import os

import pytest
from django.conf import settings
from django.urls import reverse

spec = importlib.util.spec_from_file_location("fair_sync_sender", settings.BASE_DIR / "mt5" / "fair_sync_sender.py")
sender = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sender)

T0 = 1_800_000_000


class Rig:
    def __init__(self, path):
        self.path, self.sent, self.logs, self.answer = path, [], [], (200, '{"ok": true}')
        self.s = sender.Sender({"url": "https://x/", "key": "SECRET", "file": str(path)}, self.post, self.logs.append)

    def post(self, url, key, body):
        self.sent.append((url, key, json.loads(body)))
        return self.answer

    def save(self, at, deal=1):
        self.path.write_text(json.dumps({"login": 5, "last_open_utc": T0 - 60, "deal": deal}))
        os.utime(self.path, (at, at))

    def step(self, at, deal=1):
        self.save(at, deal)
        self.s.step(at)
        return len(self.sent)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path / "checkin.json")


def test_sends_at_start_on_a_new_trade_and_every_15_minutes(rig):
    assert rig.step(T0) == 1
    assert rig.step(T0 + 60) == 1
    assert rig.step(T0 + 70, deal=2) == 2
    assert rig.step(T0 + 70 + 899, deal=2) == 2
    assert rig.step(T0 + 70 + 900, deal=2) == 3
    assert rig.sent[0][:2] == ("https://x/", "SECRET")


def test_sends_nothing_when_mt5_is_closed_then_resumes(rig):
    rig.save(T0)
    rig.s.step(T0 + 181)
    assert rig.sent == [] and "closed or offline" in rig.logs[0]
    assert rig.step(T0 + 300) == 1


def test_missing_or_broken_file_is_not_sent(rig):
    rig.s.step(T0)
    rig.path.write_text('{"login": 5')
    rig.s.step(T0)
    assert rig.sent == []


def test_network_failure_retries_each_minute_but_a_new_trade_goes_at_once(rig):
    rig.answer = (0, "timed out")
    assert rig.step(T0) == 1
    assert rig.step(T0 + 59) == 1
    assert rig.step(T0 + 60) == 2
    assert rig.step(T0 + 70, deal=2) == 3
    assert len(rig.logs) == 1
    rig.answer = (200, "ok")
    assert rig.step(T0 + 130, deal=2) == 4
    assert rig.logs[-1] == "synced. ok"


@pytest.mark.parametrize("status", [401, 404])
def test_a_wrong_key_or_account_waits_for_the_heartbeat(rig, status):
    rig.answer = (status, "no")
    assert rig.step(T0) == 1
    assert rig.step(T0 + 899) == 1
    assert rig.step(T0 + 900) == 2
    assert "SECRET" not in " ".join(rig.logs)


@pytest.mark.django_db
def test_real_request_reaches_the_endpoint_and_a_redirect_is_not_followed(live_server, user, tmp_path):
    key, body = user.get_or_create_mt5_sync_key(), b'{"login": 999, "last_open_utc": null, "deal": 0}'
    status, text = sender.post(live_server.url + reverse("mt5_sync"), key, body)
    assert status == 404 and "999" in text                 # the key was accepted; no such account
    assert sender.post(live_server.url + reverse("mt5_sync"), "wrong", body)[0] == 401
    assert sender.post(live_server.url + reverse("accounts:profile"), key, body)[0] in (302, 403)


def test_ea_file_mode_is_off_by_default():
    source = (settings.BASE_DIR / "mt5" / "FAIR_Sync.mq5").read_text(encoding="utf-8")
    assert "input bool   SendFromFile     = false;" in source
