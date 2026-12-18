# Master Search

Finds relevant jobs for each candidate across Naukri, LinkedIn and company career portals,
scores them against the candidate's profile, and writes a shortlist to Google Sheets.
You mark rows "Apply"; Naukri applications are sent automatically, others are pre-filled for you to submit.
Full brief and decisions: `CLAUDE.md`.

## Setup (once)
1. Move this folder outside OneDrive, e.g. `C:\MasterSearch`.
2. Open it in VS Code, start Claude Code and say: "Read CLAUDE.md and build phase 1."
3. Fill the TODOs in `DATA\PR-MS\1_preferences.yaml` and check `2_target_companies.csv`.
4. Save the Google service-account key as `%LOCALAPPDATA%\MasterSearch\google-service-account.json`.
   For each candidate, create a blank Google Sheet, share it as Editor with the service-account email,
   put its link in `sheet_url` in their `1_preferences.yaml`, then run `python -m jobhunter setup-sheet <candidate>`.
5. Run `python -m jobhunter login PR-MS` and log in to Naukri and LinkedIn by hand.

## Check the config
After editing any settings or candidate file, run this in PowerShell from the project folder:
```
& "$env:LOCALAPPDATA\MasterSearch\venv\Scripts\python.exe" -m jobhunter check
```
It names the file and field if something is wrong, and lists what is still TODO.

## Find jobs now
`python -m jobhunter collect` reads every company on the lists, filters and scores the jobs, and adds new
ones to each candidate's Google Sheet. It also saves two Excel-readable files per candidate in
`%LOCALAPPDATA%\MasterSearch\output\<candidate>\`: `jobs_<date>.csv`, and `dropped_<date>.csv` with the reason
each job was left out.

Each run also rebuilds `%LOCALAPPDATA%\MasterSearch\output\<candidate>\jobs.html`: every job found so far, with
Open, Mark applied and Skip buttons, notes, search, and Export CSV (importable into Google Sheets). Marks and notes
are saved in that browser only. `python -m jobhunter report` rebuilds the page without collecting.

Companies with nothing useful are read less often so the run stays fast: every day while they have
fitting jobs; after an empty read in 2, then 4, then every 7 days; a site that refuses us waits 7 days, one
the tool cannot read waits 30. The end of each run lists who is resting and until when.
`collect --all` reads every company regardless.

### Adding companies
Add rows to the candidate's `2_target_companies.csv` (`company,country,type,careers_url,notes`). `country` is
the HQ country (it sets the employer tier). A blank `careers_url` is filled from `config\careers_sites.csv`;
otherwise paste the company's careers page link. Run `python -m jobhunter check` afterwards.
New companies are always read on the next run.

## Daily
- 07:30 collect and score; new rows appear in the sheet.
- Review the sheet; set `status` to Apply or Skip.
- 19:00 Apply rows are processed.

## New candidate
Copy `DATA\PR-MS`, rename it, edit its three numbered files and CVs, add it to `config\settings.yaml`.
