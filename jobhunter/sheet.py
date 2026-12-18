"""Each candidate's own Google Sheet.

Tabs: "Jobs" (written by the tool; `status` and `notes` belong to the human), "Add jobs"
(the human pastes jobs found elsewhere) and "Notes" (never touched after creation).
"""
from __future__ import annotations

import json

import gspread

from .config import Candidate, ConfigError, Settings

JOBS, ADD_JOBS, NOTES = "Jobs", "Add jobs", "Notes"
# The human fills url or description (the rest is optional); the tool fills result.
ADD_JOBS_COLUMNS = ["url", "title", "company", "location", "description", "notes", "result"]
NOTES_COLUMNS = ["date", "topic", "details"]
ROWS = 2000
WIDTHS = {"title": 260, "company": 170, "url": 240, "reason": 320, "cover_note": 320,
          "description": 420, "notes": 260, "details": 520, "location": 160,
          "matched_good_to_have": 200, "result": 200}


def open_sheet(candidate: Candidate, settings: Settings) -> gspread.Spreadsheet:
    key_file = settings.service_account_path
    if not key_file.is_file():
        raise ConfigError(f"{key_file}: Google service account key not found")
    if not candidate.prefs.sheet_id:
        raise ConfigError(f"{candidate.id}: sheet_url is blank in 1_preferences.yaml")
    account = json.loads(key_file.read_text(encoding="utf-8"))["client_email"]
    try:
        return gspread.service_account(filename=key_file).open_by_key(candidate.prefs.sheet_id)
    except (PermissionError, gspread.SpreadsheetNotFound):
        raise ConfigError(f"{candidate.id}: cannot open the sheet. Check sheet_url, and share "
                          f"the sheet as Editor with {account}") from None
    except gspread.exceptions.APIError as e:
        raise ConfigError(f"{candidate.id}: Google refused to open the sheet: {e}. If it is an "
                          "uploaded Excel file, use File > Save as Google Sheets.") from None


def set_up(book: gspread.Spreadsheet, settings: Settings) -> list[str]:
    """Add missing tabs and return their names. Existing tabs are never changed."""
    wanted = {JOBS: settings.google.sheet_columns, ADD_JOBS: ADD_JOBS_COLUMNS,
              NOTES: NOTES_COLUMNS}
    tabs = {ws.title: ws for ws in book.worksheets()}

    # Check everything before writing anything. The service account can open other
    # sheets too, so a wrong link must not add tabs to an unrelated workbook.
    for name in (JOBS, ADD_JOBS):
        if name in tabs and (found := tabs[name].row_values(1)) != wanted[name]:
            raise ConfigError(f"'{book.title}', tab '{name}': the header row is {found}, "
                              f"expected {wanted[name]}. Nothing was changed.")
    if JOBS not in tabs:
        for name, ws in tabs.items():
            if any(any(row) for row in ws.get_all_values()):
                raise ConfigError(f"'{book.title}' already has data in tab '{name}'. "
                                  "Use a new blank sheet. Nothing was changed.")

    added = []
    for name, columns in wanted.items():
        if name not in tabs:
            ws = book.add_worksheet(name, rows=ROWS, cols=len(columns))
            ws.update([columns], "A1")
            book.batch_update({"requests": _format(ws.id, columns, settings)})
            added.append(name)
    return added


def append_jobs(book: gspread.Spreadsheet, rows: list[dict], settings: Settings) -> int:
    """Add jobs whose link is not on the Jobs tab yet. Existing rows are never touched."""
    columns = settings.google.sheet_columns
    tab = book.worksheet(JOBS)
    if (found := tab.row_values(1)) != columns:
        raise ConfigError(f"'{book.title}', tab '{JOBS}': the header row is {found}, "
                          f"expected {columns}. No jobs were added.")
    known = set(tab.col_values(columns.index("url") + 1))
    new = [[r.get(c, "") for c in columns] for r in rows if r["url"] not in known]
    if new:
        # RAW: text from job ads must never run as a formula.
        tab.append_rows(new, value_input_option="RAW", table_range="A1")
    return len(new)


def _format(sheet_id: int, columns: list[str], settings: Settings) -> list[dict]:
    requests = [
        {"updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {
                "textFormat": {"bold": True},
                "backgroundColor": {"red": 0.89, "green": 0.92, "blue": 0.96}}},
            "fields": "userEnteredFormat(textFormat,backgroundColor)"}},
        {"repeatCell": {  # long text is cut off, so one pasted description keeps a normal row
            "range": {"sheetId": sheet_id, "startRowIndex": 1},
            "cell": {"userEnteredFormat": {"wrapStrategy": "CLIP", "verticalAlignment": "TOP"}},
            "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}},
    ]
    for i, column in enumerate(columns):
        if column in WIDTHS:
            requests.append({"updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                          "startIndex": i, "endIndex": i + 1},
                "properties": {"pixelSize": WIDTHS[column]}, "fields": "pixelSize"}})
        if column == "status":
            requests.append({"setDataValidation": {
                "range": {"sheetId": sheet_id, "startRowIndex": 1,
                          "startColumnIndex": i, "endColumnIndex": i + 1},
                "rule": {"condition": {"type": "ONE_OF_LIST", "values": [
                             {"userEnteredValue": v} for v in settings.google.status_values]},
                         "strict": True, "showCustomUi": True}}})
    return requests
