from types import SimpleNamespace

import pytest

from jobhunter import sheet
from jobhunter.config import ConfigError, load_settings


class FakeTab:
    def __init__(self, title, rows=(), id=0):
        self.title, self.rows, self.id = title, [list(r) for r in rows], id

    def row_values(self, n):
        return self.rows[n - 1] if len(self.rows) >= n else []

    def get_all_values(self):
        return self.rows

    def update(self, values, _range):
        self.rows = [list(v) for v in values]


class FakeBook:
    title = "Test book"

    def __init__(self, *tabs):
        self.tabs, self.requests = list(tabs), []

    def worksheets(self):
        return list(self.tabs)

    def add_worksheet(self, title, rows, cols):
        self.tabs.append(FakeTab(title, id=len(self.tabs)))
        return self.tabs[-1]

    def batch_update(self, body):
        self.requests += body["requests"]


SETTINGS = load_settings()


def test_blank_sheet_gets_all_tabs_once():
    book = FakeBook(FakeTab("Sheet1"))
    assert sheet.set_up(book, SETTINGS) == ["Jobs", "Add jobs", "Notes"]
    assert book.tabs[1].rows == [SETTINGS.google.sheet_columns]
    rule = next(r["setDataValidation"] for r in book.requests if "setDataValidation" in r)
    assert rule["range"]["startColumnIndex"] == SETTINGS.google.sheet_columns.index("status")
    book.tabs[1].rows.append(["human edit"])
    assert sheet.set_up(book, SETTINGS) == []
    assert book.tabs[1].rows[1] == ["human edit"]


@pytest.mark.parametrize("tab", [
    FakeTab("Holdings", [["INFY", "100"]]),          # some other workbook
    FakeTab("Jobs", [["my", "own", "columns"]]),
])
def test_workbook_with_other_content_is_left_alone(tab):
    book = FakeBook(tab)
    with pytest.raises(ConfigError, match="Nothing was changed"):
        sheet.set_up(book, SETTINGS)
    assert book.tabs == [tab] and not book.requests


def test_blank_sheet_url_is_explained():
    candidate = SimpleNamespace(id="X", prefs=SimpleNamespace(sheet_id=None))
    settings = SimpleNamespace(service_account_path=SimpleNamespace(is_file=lambda: True))
    with pytest.raises(ConfigError, match="sheet_url is blank"):
        sheet.open_sheet(candidate, settings)
