"""The phone site: pages are encrypted, the admin PIN opens all, a person's PIN only theirs."""
import json

import pytest

from jobhunter import publish


def test_admin_and_own_pin_open_the_page_others_do_not():
    box = publish.seal("<p>jobs</p>", {"admin": "9876", "PR-MS": "4321"})
    assert publish.unseal(box, "9876") == "<p>jobs</p>"
    assert publish.unseal(box, "4321") == "<p>jobs</p>"
    with pytest.raises(ValueError):
        publish.unseal(box, "0000")


def test_nothing_readable_in_the_published_file():
    box = publish.seal("<p>Engineering Manager at Acme</p>", {"admin": "9876"})
    text = json.dumps(box)
    assert "Acme" not in text and "9876" not in text and box["rounds"] >= 600_000


def test_same_salt_across_days_so_phones_stay_unlocked():
    salt = b"s" * 16
    a = publish.seal("day 1", {"admin": "9876"}, {"admin": salt})
    b = publish.seal("day 2", {"admin": "9876"}, {"admin": salt})
    assert a["locks"][0]["salt"] == b["locks"][0]["salt"] and a["data"] != b["data"]
