# v1.5 release verification

| Check | Result |
| --- | --- |
| Python 3.12.14 regression suite | 32 passed |
| Chromium 156.0.8078.79, all three roles | 183 page and viewport combinations |
| Viewports | 1920×1080, 1366×768 and 960×720 |
| Browser errors in the page sweep | 0 console errors and 0 uncaught exceptions |
| Runtime asset requests outside the loopback server | 0 |
| Byte comparison with the original v1.4 release ZIP | All three protected files identical |

## Application and browser checks

The Python suite exercises login, CSRF, role restrictions, the calibration and hold rules with simulated frames, demerits, quiz grading, entry and approval gates, MYT reports, mock receipts and repeated SQLite migrations. The v1.5 cases cover the following.

- Learner and session CSV headers, current-roster changes, independent sessions, historical transmission class, student denial and spreadsheet escaping.
- Registration with an omitted, blank or supplied IC, class D or DA, duplicate email or ID, missing fields, weak passwords and immediate unassigned-roster eligibility.
- An all-correct mock produces 88.08 percentage points under the default pass mark. The stored attempt and APIs agree, and the rendered Overview shows 88.1%.
- Running the showcase command twice against an existing database preserves its logical contents on the second run and retains the original learner identity and password hash.
- The evaluation command reports the fitted pipeline's confusion counts and coefficients. Backup checks recover committed WAL data and evidence from two distinct timestamped copies.
- Incomplete, unassessed and mandatory-failure sessions receive the appropriate report stamp and history filter outcome.

The browser walkthrough opens 57 page/viewport combinations for the student, 63 for the instructor and 63 for the administrator. Coverage includes the workspace links, sign-in and registration, reports, receipts, available legacy redirects, Swagger UI and ReDoc. Checks exercise question text/explanation and category filters, history filters, booking pills and learner search, the narrow menu and modal bounds, simulated live telemetry, missing optional chart/gauge elements, and registration into an already-open instructor roster. The test checks viewport overflow and overlapping grid items.

The suite uses temporary data and no attached camera. Native Windows batch execution, physical webcam capture and in-cabin audio still require a Windows laptop check. Four dependency deprecation warnings were reported during pytest.

## Showcase and evaluation measurements

| Learner | Chronological compliance | Mock results | Official readiness | Booking |
| --- | --- | --- | ---: | --- |
| Ready Candidate | 66%, 80%, 92%, 100% | 80%, 90% | 95.82% | Approved, receipt printable |
| At-Risk Candidate | 33%, 50% | 40% | 8.00% | Locked |

The fitted practical classifier scored 98.32% accuracy, 85.08% precision, 61.70% recall and 71.53% F1 for the ready class on 10,000 independent synthetic validation examples. The confusion matrix had 9,621 true negatives, 37 false positives, 131 false negatives and 211 true positives. Only 342 examples belonged to the ready class. Predicting unready throughout would yield 96.58% accuracy. These measurements describe synthetic labels. A real-world exam-outcome study is needed to assess predictive validity.

## Source integrity

| File | SHA-256 in v1.4 and v1.5 |
| --- | --- |
| cameras.py | 09c905272d0291c6bfa9e46ba507243c44791d84fca5b84bbdba1a4da078fbc4 |
| vision_engine.py | 4a66d78d4c667a829d4f5974c1529e14cf5200af67a0cb5bf8935a00d7a2a5b3 |
| bank.py | d5e0693b81dc48e748ea241bb40d59fa5d6d4cb0dc87ccdfb1f64066f113bc80 |

## Release file changes

| Area | Modified or added files |
| --- | --- |
| Server, grading and operator commands | `main.py`, `manage.py`, `theory.py`, `ml_predictor.py`, `training_records.py`, `showcase.py`, `csv_exports.py` |
| Windows tools | `start_windows.bat`, `backup_data.bat`, `scripts/python312.cmd`, `scripts/windows_tools.py` |
| Views and local assets | `templates/page.html`, `templates/assessment_view.html`, `templates/developer_log.html`, `templates/report.html`, `static/assets/app.js`, `static/assets/assessment.js`, `static/assets/analytics.js`, `static/assets/app.css`, `static/assets/vendor/` |
| Verification and handoff | `tests/test_system.py`, `tests/browser.cjs`, `.gitignore`, `README.md`, `VALIDATION.md` |

The README gives the exact commands to repeat the tests and regenerate the model tables. [Setup and access matrix](README.md)
