# JPJ Blindspot Training System · v1.5

A local final-year project for Malaysian driving-school training. KPP 03 practical sessions combine pre-drive checklists, webcam head-pose tracking, instructor demerits and printable evidence. KPP 01 Undang mocks supply theory progress. Learners, instructors and administrators share an offline workspace with different permissions. Exam bookings and receipts simulate a school workflow.

## Quick start on Windows

Extract the ZIP. Open PowerShell in the directory containing `main.py` and install the dependencies once with 64-bit Python 3.12.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start_windows.bat
```

After setup, double-click **start_windows.bat**. It finds Python 3.12, checks for Uvicorn, starts one worker on the loopback interface and opens the default browser when the login page is ready. Press Ctrl+C in the server window to stop. The application, charts, API documentation and camera processing run locally. Dependency installation needs an internet connection or a prepared wheelhouse.

For manual startup on Windows, run the following command from the same directory.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

On Linux or macOS, create an environment with `python3.12 -m venv .venv`, install with `.venv/bin/python -m pip install -r requirements.txt`, then use `.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1`. One worker owns the camera. Open the local [workspace](http://127.0.0.1:8000).

## Demo accounts and defense walkthrough

| Account | Email | Password |
| --- | --- | --- |
| Administrator | admin@jpj.local | Admin123! |
| Instructor | instructor@jpj.local | Instructor123! |
| Demo Student | student@jpj.local | Student123! |
| Ready Candidate, Class DA | ready.student@jpj.local | Student123! |
| At-Risk Candidate, Class D | risk.student@jpj.local | Student123! |

Default startup creates the first three accounts. The last two are created only by the showcase command. Run the following commands using the project's Python environment. On Windows, replace `python` with `.\.venv\Scripts\python.exe` if the environment is inactive.

```console
python manage.py seed-showcase
python manage.py eval-model
python manage.py create-user --role instructor --email instructor@example.edu --name "Driving Instructor"
```

1. Run `seed-showcase`. Sign in as **Ready Candidate**. On **Test readiness**, four sessions show 66%, 80%, 92% and 100% compliance. Two Undang mocks scored 80% and 90%. Open **Exam bookings** to print the approved mock receipt.
2. Sign in as **At-Risk Candidate**. Two sessions show 33% and 50% compliance, recorded demerits and a 40% mock. **What should I improve?** explains the locked booking. Under the default standards, official readiness is 95.82% for Ready Candidate and 8.00% for At-Risk Candidate.
3. Sign in as the demo instructor. Both showcase learners are in **Student roster**. A newly self-registered learner appears immediately under **Unassigned learners**. Registration and **My profile** support Class D or DA and an optional IC / Student ID.
4. Use **Question bank** to search stems or explanations by category, **Session history** to filter session type and outcome, and **Exam bookings** to find a learner or status. Staff download the session audit from **Session history** and learner summaries from **Student exam details**.
5. Run `eval-model` for the Chapter 5 tables. To save the Markdown locally use `python manage.py eval-model > model-evaluation.md`.

The seeder uses one transaction and skips existing showcase emails, including their current passwords, pairings and records. It adds graded answers, checklists, events and demerits, then calls the application's readiness calculation before recording approval. Showcase data is fictional and contains no photos. The seeder expects an active demo instructor and administrator and at least ten active questions. For a demonstration alongside a school installation, use a separate extracted folder with its own database and snapshot directory. Set `JPJ_DEMO_ACCOUNTS=0` before first startup on a non-demo installation. On an existing installation, change passwords or deactivate demo accounts separately.

## Laptop and USB webcam guide

1. Open the camera shutter and allow desktop camera access in Windows Settings. Close other camera applications. For a laptop with a closed built-in webcam, set the USB index before launching.
   ```powershell
   $env:CAMERA_INDEX = "1"
   .\start_windows.bat
   ```
   The default index is 0. Use **Scan cameras** in Live training to try indices 0–4. Windows capture tries DirectShow, Media Foundation and the automatic backend. The scanner falls back to lower resolution when frames are unusable. The browser remembers the last working device.
2. Complete all four pre-drive checklist items for the selected learner and transmission. A checklist is valid for one session within 30 minutes. Students can practise independently while stationary. In a supervised session the instructor operates the controls.
3. Start the camera and look straight ahead for 30 tracked calibration frames. Trigger a turn or lane change. Default scoring requires a 40° head turn sustained for 0.4 seconds within a five-second check window. The 32° release threshold and a brief tracking-gap allowance stabilize the hold. The gauge uses the calibrated baseline. A missed check can create a timestamped JPEG.
4. Finish the current check before using **Apply camera**, then recalibrate. Click the page once to enable browser sound. The audio control remembers mute preferences. End the session to print the MYT KPP 03 report or save a PDF.

## Architecture and calculations

| Layer | Project files | Responsibility |
| --- | --- | --- |
| Web and access | `main.py`, `templates/`, `static/assets/` | FastAPI routes, session authentication, CSRF, role checks, Jinja views, local charts, browser controls and offline API docs |
| Persistence | `database.py`, `models.py`, `migration.py` | SQLite, SQLAlchemy, idempotent upgrades and evidence references |
| Camera and scoring | `cameras.py`, `vision_engine.py` | OpenCV capture, MediaPipe Face Mesh, solvePnP yaw, filtering, hold timing, MJPEG, WebSocket telemetry and polling fallback |
| Learning and evaluation | `bank.py`, `theory.py`, `ml_predictor.py`, `training_records.py` | KPP 01 questions, graded attempts, readiness prediction, booking eligibility and session outcomes |
| School operations | `manage.py`, `showcase.py`, `csv_exports.py`, `scripts/`, both root batch files | Account provisioning, showcase histories, model evaluation, CSV exports, launch and backup |

**Official readiness.** A scikit-learn pipeline standardizes four normalized features and fits logistic regression on synthetic data. The inputs are blind-spot compliance, checklist completion, practice minutes (saturating at 300), and mean instructor demerits (saturating at 100). A completed supervised session must contain a scored check. A mandatory failure on the latest supervised session locks booking until a newer clean assessment. Before the first theory attempt, readiness uses the practical score. Afterward, overall readiness weights practical at 80% and mean theory score at 20%. Booking uses the higher of 80% or the school's threshold and rechecks eligibility on approval.

**Provisional practice.** Before supervised evidence, the provisional practical component weights compliance at 60%, checklist completion at 20% and practice time at 20%. The displayed provisional score weights that component at 80% and theory average at 20%. Booking uses official readiness.

**Theory pass estimate.** The default bank contains 24 questions across four categories. A mock draws ten active items by default. The estimate combines the last five scores with the weakest observed topic. Adjusted score = 0.8 × recent mean + 0.2 × weakest category accuracy − 0.2 × recent standard deviation + 0.15 × mean change per attempt. The logistic transform of (adjusted score − school pass mark) / 10 is converted once to percentage points. The saved attempt’s `predicted_pass_prob`, progress API’s `probability`, and readiness API’s `theory_pass_estimate` (also available as `theory_probability`) all use that unit. The UI displays one decimal and shows a pending label before the first mock.

**Model evaluation.** Training uses 6,000 synthetic examples with seed 42. Evaluation reuses the fitted scaler and classifier on 10,000 separate examples with seed 2026. The Markdown includes learned coefficients on normalized inputs, intercept, class prevalence, accuracy, precision, recall, F1 and a confusion matrix. The reported metrics measure agreement with the synthetic label generator. Predictive accuracy on real JPJ exams has yet to be measured.

## Role permissions

| Action | Student | Instructor | Administrator |
| --- | --- | --- | --- |
| Self-register | Creates learner account | — | — |
| Overview, Help, Developer log, own profile and password | Own workspace | Own workspace | Own workspace |
| Assessment standards and question bank | Read and search | Read and search | Read, search and edit |
| Take Undang mock, review answers and progress | Own | — | — |
| Claim or release unassigned learners | — | Own roster | — |
| Student exam details, licence, dates, remarks and assignments | 403 | View and edit directory | Read directory |
| Verify pre-drive checklist | Own | Current roster | School-wide |
| Scan available cameras / read session defaults | Yes | Yes | Yes |
| Start, calibrate, switch, trigger and end a training session | Own independent session | Operated supervised session | — |
| Record manual or mandatory demerits | — | Operated supervised session | — |
| View live feed, telemetry, session history, evidence and KPP 03 report | Own sessions | Sessions they supervised | All sessions |
| View readiness | Own | Current roster | All learners |
| Request exam / choose preferred date | Own, when eligible | — | — |
| View bookings and print receipts | Own | Current roster, read-only | All |
| Approve or reject, schedule and add review notes | — | — | Yes |
| Export learner summaries and session audit CSVs | 403 | Current roster, including its independent sessions | All learners |
| Legacy combined CSV/XLSX, user creation, editing and deletion | — | — | Yes |

The learner export uses each learner's latest booking. An empty theory average means no completed attempt. The session CSV gives MYT start and end times, pass and violation totals, peak delta yaw and recorded demerits. An unfinished session has a blank end time. History filters use the printable report's outcome. An unfinished session or an ended session with no scored checks appears under **All**. A mandatory failure or scored violation on an ended session appears under **Fail**.

## Backups, upgrades and GitHub

Run **backup_data.bat** from the project folder. It writes `backups/<timestamp>-<unique suffix>/jpj.db` and the matching `static/snapshots/` tree. It uses SQLite's online backup API to capture committed database changes, including write-ahead-log pages. Finish active camera sessions before backup to capture the latest evidence. The script backs up the default local `jpj.db`. Back up a custom `DATABASE_URL` separately.

To upgrade a laptop, stop the old server, make a backup, and replace only the application files. Preserve the database, `.session-secret`, and existing snapshots. Startup applies the SQLite migration and preserves historical booking rows and receipt codes. Start with the same database URL and working directory.

`.gitignore` excludes local databases and journals, private snapshots, the session key, caches, virtual environments and backups. A clean checkout includes an empty snapshots directory via `.gitkeep`. Check `git status --ignored` before committing local work. Previously tracked private files require removal from Git tracking.

## Automated verification

```console
python -m pytest -q
```

Pytest creates temporary databases and simulates camera frames. The browser suite starts its own loopback server, seeds a temporary database and exercises all three roles at 1920×1080, 1366×768 and 960×720. To repeat it, install Node.js, Playwright and Chromium on the development machine, activate the Python environment and run the commands below. They are development dependencies.

```console
npm install --no-save --package-lock=false playwright@1.62.1
npx playwright install chromium
node tests/browser.cjs
```

Set `JPJ_PYTHON` or `JPJ_CHROMIUM` to an absolute executable path to select an existing installation. The release verification record includes measured results and hardware limits. [Verification record](VALIDATION.md)

Interactive API docs are served locally at `/docs` and `/redoc`. Bundled Swagger UI 5.24.0 and ReDoc 2.5.0 retain their licenses in `static/assets/vendor/`. ReDoc's logo is served from the same directory.
