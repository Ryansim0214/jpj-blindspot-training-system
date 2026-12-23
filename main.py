import asyncio
import csv
import io
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import timedelta, timezone, datetime
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, FileResponse, JSONResponse
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select, or_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field, field_validator
from pwdlib import PasswordHash
from database import Base, engine, get_db, SessionLocal
from models import User, Pairing, Checklist, DrivingSession, CheckEvent, DemeritType, Demerit, ExamBooking, now
from training_records import readiness, serialize, summary
from models import ExamStandard, ExamInfo, TheoryQuestion
from csv_exports import learner_export, session_export, spreadsheet_value
from manage import seed_defaults
from migration import migrate
from bank import CATEGORIES
from datetime import date
import theory
import cameras
from vision_engine import vision, SNAPSHOT_DIR

ROOT = Path(__file__).parent
passwords = PasswordHash.recommended()
write_lock = threading.RLock()
login_attempts = defaultdict(deque)
secret = os.getenv('SESSION_SECRET')
if not secret:
    keyfile = ROOT / '.session-secret'
    if not keyfile.exists():
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as output:
            output.write(secrets.token_hex(32))
    secret = keyfile.read_text().strip()

@asynccontextmanager
async def lifespan(app):
    migrate(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_defaults(db)
        # A restart cannot resume calibration or a camera check reliably.
        for session in db.scalars(select(DrivingSession).where(DrivingSession.ended_at.is_(None))):
            session.ended_at = now()
        for event in db.scalars(select(CheckEvent).where(CheckEvent.outcome == 'pending')):
            event.outcome, event.completed_at = 'violation', now()
        db.commit()
    yield
    vision.stop()

app = FastAPI(title='JPJ Blind-Spot Training', version='1.5', lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get('/docs', include_in_schema=False)
def api_docs():
    return get_swagger_ui_html(openapi_url=app.openapi_url, title='JPJ API documentation',
                               swagger_js_url='/assets/vendor/swagger-ui-dist/swagger-ui-bundle.js',
                               swagger_css_url='/assets/vendor/swagger-ui-dist/swagger-ui.css',
                               swagger_favicon_url='/assets/mark.svg', oauth2_redirect_url='/docs/oauth2-redirect',
                               swagger_ui_parameters={'validatorUrl': None})


@app.get('/docs/oauth2-redirect', include_in_schema=False)
def docs_redirect():
    return get_swagger_ui_oauth2_redirect_html()


@app.get('/redoc', include_in_schema=False)
def reference_docs():
    return get_redoc_html(openapi_url=app.openapi_url, title='JPJ API reference',
                          redoc_js_url='/assets/vendor/redoc/redoc.standalone.js',
                          redoc_favicon_url='/assets/mark.svg', with_google_fonts=False)


@app.middleware('http')
async def csrf_protection(request: Request, call_next):
    if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        token = request.headers.get('X-CSRF-Token', '')
        expected = request.session.get('csrf', '')
        if not token or not expected or not secrets.compare_digest(token, expected):
            return JSONResponse({'detail': 'Invalid CSRF token. Refresh the page.'}, status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'same-origin'
    if not request.url.path.startswith('/assets/'):
        response.headers['Cache-Control'] = 'no-store'
    return response

app.add_middleware(SessionMiddleware, secret_key=secret, same_site='strict', https_only=os.getenv('COOKIE_SECURE') == '1', max_age=8 * 3600)
# Snapshots are deliberately excluded from the public static mount.
app.mount('/assets', StaticFiles(directory=ROOT / 'static' / 'assets'), name='assets')
templates = Jinja2Templates(directory=ROOT / 'templates')

def current_user(request: Request, db: Session = Depends(get_db)):
    user = db.get(User, request.session.get('uid', 0))
    if not user or not user.active or request.session.get('version') != user.auth_version:
        raise HTTPException(401, 'Please sign in')
    return user

def roles(user, *allowed):
    if user.role not in allowed:
        raise HTTPException(403, 'This action is not available for your role')

def student_access(db, user, student_id):
    student = db.get(User, student_id)
    if not student or student.role != 'student':
        raise HTTPException(404, 'Student not found')
    pairing = db.get(Pairing, student_id)
    if user.role == 'admin' or (user.role == 'student' and user.id == student_id) or (user.role == 'instructor' and pairing and pairing.instructor_id == user.id):
        return student
    raise HTTPException(403, 'Student is outside your roster')

def session_access(db, user, session_id):
    session = db.get(DrivingSession, session_id)
    if not session:
        raise HTTPException(404, 'Session not found')
    if user.role == 'admin' or session.student_id == user.id or session.instructor_id == user.id:
        return session
    raise HTTPException(403, 'Session access denied')

def operator(db, user, session_id):
    session = session_access(db, user, session_id)
    if session.ended_at:
        raise HTTPException(409, 'Session has ended')
    if (session.instructor_id and session.instructor_id != user.id) or (not session.instructor_id and session.student_id != user.id):
        raise HTTPException(403, 'Only this session’s operator can change camera controls')
    return session

def public_user(user):
    return dict(id=user.id, email=user.email, name=user.name, role=user.role, student_id=user.student_id, license_class=user.license_class, active=user.active)

class LearnerIdentity(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    student_id: str | None = Field(default=None, max_length=30)
    license_class: Literal['D', 'DA'] = 'DA'

    @field_validator('name', 'student_id', mode='before')
    @classmethod
    def trim_identity(cls, value, info):
        if isinstance(value, str):
            value = value.strip()
            if info.field_name == 'student_id' and not value:
                return None
        return value


class RegisterInput(LearnerIdentity):
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    password: str = Field(min_length=12, max_length=128)

    @field_validator('email', mode='before')
    @classmethod
    def trim_email(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('student_id')
    @classmethod
    def check_id(cls, value):
        if value is not None and len(value) < 2:
            raise ValueError('Use at least 2 characters for the ID')
        return value

class LoginInput(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)

@app.get('/api/auth/csrf')
def csrf(request: Request):
    request.session.setdefault('csrf', secrets.token_hex(32))
    return {'csrf': request.session['csrf']}

@app.post('/api/register', status_code=201)
def register(data: RegisterInput, db: Session = Depends(get_db)):
    user = User(email=data.email.strip().lower(), name=data.name.strip(), password_hash=passwords.hash(data.password), role='student', student_id=data.student_id, license_class=data.license_class)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(User.id).where(User.email == data.email.lower())):
            raise HTTPException(409, dict(field='email', message='This email is already registered.'))
        raise HTTPException(409, dict(field='student_id', message='This IC / Student ID is already registered.'))
    return public_user(user)

@app.post('/api/login')
def login(data: LoginInput, request: Request, db: Session = Depends(get_db)):
    key = request.client.host if request.client else 'local'
    with write_lock:
        attempts = login_attempts[key]
        while attempts and time.monotonic() - attempts[0] > 300:
            attempts.popleft()
        if len(attempts) >= 10:
            raise HTTPException(429, 'Too many attempts. Wait five minutes.')
        attempt_time = time.monotonic()
        attempts.append(attempt_time)
    user = db.scalar(select(User).where(User.email == data.email.strip().lower()))
    # Always verify a hash, including unknown accounts.
    valid = passwords.verify(data.password, user.password_hash if user else DUMMY_HASH)
    if not valid or not user or not user.active:
        raise HTTPException(401, 'Invalid credentials')
    with write_lock:
        if attempt_time in attempts:
            attempts.remove(attempt_time)
    request.session.clear()
    request.session.update(uid=user.id, version=user.auth_version, csrf=secrets.token_hex(32))
    return dict(user=public_user(user), csrf=request.session['csrf'])

DUMMY_HASH = passwords.hash(secrets.token_hex(32))

@app.post('/api/logout')
def logout(request: Request):
    request.session.clear()
    return {'ok': True}

@app.get('/api/me')
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = public_user(user)
    pairing = db.get(Pairing, user.id)
    result['assigned_instructor'] = db.get(User, pairing.instructor_id).name if pairing else None
    return result

class ProfileInput(LearnerIdentity):
    license_class: Literal['D', 'DA']
    current_password: str = Field(default='', max_length=128)
    new_password: str = Field(default='', max_length=128)

@app.patch('/api/profile')
def profile_update(data: ProfileInput, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if data.license_class != user.license_class and db.scalar(select(DrivingSession).where(DrivingSession.student_id == user.id, DrivingSession.ended_at.is_(None))):
        raise HTTPException(409, 'End your active session before changing license class')
    user.name, user.student_id, user.license_class = data.name.strip(), data.student_id or None, data.license_class
    if data.new_password:
        if len(data.new_password) < 12 or not passwords.verify(data.current_password, user.password_hash):
            raise HTTPException(400, 'Current password must match and new password needs at least 12 characters')
        user.password_hash = passwords.hash(data.new_password)
        user.auth_version += 1
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Student ID already exists')
    request.session['version'] = user.auth_version
    return public_user(user)

@app.get('/api/students')
def students(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(User).where(User.role == 'student', User.active.is_(True))
    if user.role == 'student':
        query = query.where(User.id == user.id)
    elif user.role == 'instructor':
        query = query.join(Pairing, Pairing.student_id == User.id).where(Pairing.instructor_id == user.id)
    return [public_user(item) for item in db.scalars(query)]

@app.get('/api/rookies')
def rookies(user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'instructor')
    return [public_user(item) for item in db.scalars(select(User).where(User.role == 'student', User.active.is_(True), ~User.id.in_(select(Pairing.student_id))))]

@app.post('/api/rookies/{student_id}/claim')
def claim(student_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'instructor')
    student = db.get(User, student_id)
    if not student or student.role != 'student' or not student.active:
        raise HTTPException(404, 'Student not found')
    db.add(Pairing(student_id=student_id, instructor_id=user.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Student already paired')
    return {'ok': True}

@app.delete('/api/rookies/{student_id}/claim')
def release(student_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'instructor')
    with write_lock:
        pairing = db.get(Pairing, student_id)
        if not pairing or pairing.instructor_id != user.id:
            raise HTTPException(403, 'Pairing is not yours')
        if db.scalar(select(DrivingSession).where(DrivingSession.student_id == student_id, DrivingSession.ended_at.is_(None))):
            raise HTTPException(409, 'End the active session first')
        db.delete(pairing)
        db.commit()
    return {'ok': True}

class ChecklistInput(BaseModel):
    student_id: int
    transmission: Literal['D', 'DA']
    mirrors: bool
    posture: bool
    seatbelt: bool
    handbrake: bool

@app.post('/api/checklists', status_code=201)
def checklist(data: ChecklistInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    student = student_access(db, user, data.student_id)
    if data.transmission != student.license_class:
        raise HTTPException(400, 'Transmission class must match the student profile')
    item = Checklist(**data.model_dump(), verified_by=user.id)
    db.add(item)
    db.commit()
    return dict(id=item.id, verified=all([item.mirrors, item.posture, item.seatbelt, item.handbrake]))

class StartInput(BaseModel):
    checklist_id: int
    camera_index: int | None = Field(default=None, ge=0, le=4)


@app.post('/api/sessions', status_code=201)
def start_session(data: StartInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'student', 'instructor')
    with write_lock:
        item = db.get(Checklist, data.checklist_id)
        if not item:
            raise HTTPException(404, 'Checklist not found')
        student_access(db, user, item.student_id)
        if item.verified_by != user.id or not all([item.mirrors, item.posture, item.seatbelt, item.handbrake]) or now() - item.created_at > timedelta(minutes=30):
            raise HTTPException(409, 'Complete your own fresh checklist (within 30 minutes)')
        if db.scalar(select(DrivingSession).where(or_(DrivingSession.checklist_id == item.id, DrivingSession.ended_at.is_(None)))) or vision.session_id:
            raise HTTPException(409, 'Checklist already used or laptop camera busy')
        standard = db.get(ExamStandard, 1)
        session = DrivingSession(checklist_id=item.id, student_id=item.student_id, instructor_id=user.id if user.role == 'instructor' else None, target_angle=standard.target_angle, hold_seconds=standard.hold_seconds)
        db.add(session)
        db.commit()
        try:
            if data.camera_index is not None:
                vision.camera_index = data.camera_index
            vision.margin = standard.margin
            vision.start(session)
        except ValueError as exc:
            session.ended_at = now()
            db.commit()
            raise HTTPException(409, str(exc))
        return summary(db, session)

@app.get('/api/sessions')
def history(student_id: int | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(DrivingSession).order_by(DrivingSession.id.desc())
    if user.role == 'student':
        query = query.where(DrivingSession.student_id == user.id)
    elif user.role == 'instructor':
        query = query.where(DrivingSession.instructor_id == user.id)
    if student_id:
        student_access(db, user, student_id)
        query = query.where(DrivingSession.student_id == student_id)
    return [summary(db, item) for item in db.scalars(query)]

@app.get('/api/sessions/{session_id}')
def get_session(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return summary(db, session_access(db, user, session_id))

@app.post('/api/sessions/{session_id}/calibrate')
def calibrate(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    operator(db, user, session_id)
    if vision.session_id != session_id:
        raise HTTPException(409, 'Camera session is not running')
    try:
        vision.calibrate()
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {'ok': True}

class TriggerInput(BaseModel):
    maneuver: Literal['Left turn', 'Right turn', 'Lane change']
    window_seconds: float = Field(default=5, ge=2, le=15)

@app.post('/api/sessions/{session_id}/trigger')
def trigger(session_id: int, data: TriggerInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    with write_lock, vision.lock:
        operator(db, user, session_id)
        if vision.session_id != session_id:
            raise HTTPException(409, 'Camera session is not running')
        if vision.baseline is None or vision.event_id or vision.calibrating or not vision.status.get('face'):
            raise HTTPException(409, 'A visible face, completed calibration and no pending check are required')
        event = CheckEvent(session_id=session_id, maneuver=data.maneuver, deadline=now() + timedelta(seconds=db.get(ExamStandard, 1).window_seconds))
        db.add(event)
        db.commit()
        vision.trigger(event)
    return serialize(event)

@app.post('/api/sessions/{session_id}/end')
def end_session(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    with write_lock:
        session = operator(db, user, session_id)
        if vision.session_id == session_id:
            try:
                vision.stop()
            except ValueError as exc:
                raise HTTPException(409, str(exc))
        session.ended_at = now()
        db.commit()
    return summary(db, session)

@app.get('/api/demerit-types')
def demerit_types(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [serialize(item) for item in db.scalars(select(DemeritType))]

class DemeritInput(BaseModel):
    type_id: int

@app.post('/api/sessions/{session_id}/demerits')
def add_demerit(session_id: int, data: DemeritInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'instructor')
    session = operator(db, user, session_id)
    if not db.get(DemeritType, data.type_id):
        raise HTTPException(404, 'Demerit type not found')
    db.add(Demerit(session_id=session.id, type_id=data.type_id, points_at_entry=db.get(DemeritType,data.type_id).points, recorded_by=user.id))
    db.commit()
    return summary(db, session)

@app.get('/api/readiness/{student_id}')
def get_readiness(student_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    student_access(db, user, student_id)
    return readiness(db, student_id)

MYT = timezone(timedelta(hours=8))
def local_time(value):
    if value is None:
        return '—'
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(MYT).strftime('%d %b %Y, %I:%M %p MYT')

templates.env.filters['myt'] = local_time

class BookingRequest(BaseModel):
    preferred_date: date

@app.post('/api/bookings')
def book(data: BookingRequest | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'student')
    with write_lock:
        result = readiness(db, user.id)
        if not result['eligible']:
            raise HTTPException(403, dict(message=f"Readiness must reach {result['booking_gate']:g}% before booking", readiness=result))
        if db.scalar(select(ExamBooking).where(ExamBooking.student_id == user.id, ExamBooking.status.in_(['pending', 'approved']))):
            raise HTTPException(409, 'A pending or approved booking already exists')
        if data is None or data.preferred_date < datetime.now(MYT).date():
            raise HTTPException(400, 'Choose a preferred exam date today or later')
        item = ExamBooking(student_id=user.id, readiness_score=result['score'],
                           license_class=user.license_class, preferred_date=data.preferred_date)
        db.add(item)
        db.flush()
        year = item.requested_at.replace(tzinfo=timezone.utc).astimezone(MYT).year
        item.receipt_code = f'JPJ-MOCK-{year}-{item.id:04d}'
        db.commit()
    return booking_record(item)

def booking_record(item):
    return dict(**serialize(item), created_at=item.created_at, reviewed_by_id=item.reviewed_by_id)

@app.get('/api/bookings')
def bookings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(ExamBooking).order_by(ExamBooking.id.desc())
    if user.role == 'student':
        query = query.where(ExamBooking.student_id == user.id)
    elif user.role == 'instructor':
        query = query.where(ExamBooking.student_id.in_(select(Pairing.student_id).where(Pairing.instructor_id == user.id)))
    return [dict(**booking_record(item), student_name=db.get(User, item.student_id).name) for item in db.scalars(query)]

class DecisionInput(BaseModel):
    scheduled_date: date | None = None
    reviewer_notes: str = Field(default='', max_length=2000)
    status: Literal['approved', 'rejected']

@app.patch('/api/bookings/{booking_id}')
def decide(booking_id: int, data: DecisionInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    with write_lock:
        item = db.get(ExamBooking, booking_id)
        if not item:
            raise HTTPException(404, 'Booking not found')
        if item.status != 'pending':
            raise HTTPException(409, 'Booking already reviewed')
        if data.status == 'approved' and (not db.get(User, item.student_id).active or not readiness(db, item.student_id)['eligible']):
            raise HTTPException(409, 'Student no longer passes the readiness gate')
        if data.status == 'approved' and (not data.scheduled_date or data.scheduled_date < datetime.now(MYT).date()):
            raise HTTPException(400, 'Choose a scheduled exam date today or later')
        item.scheduled_date = data.scheduled_date if data.status == 'approved' else None
        item.reviewer_notes = data.reviewer_notes.strip()
        item.status, item.reviewed_by, item.reviewed_at = data.status, user.id, now()
        db.commit()
    return booking_record(item)

class AdminCreate(RegisterInput):
    student_id: str = Field(min_length=2, max_length=30)
    role: Literal['student', 'instructor', 'admin']

class AdminEdit(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    license_class: Literal['D', 'DA']
    active: bool

@app.get('/api/admin/users')
def users(user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    return [public_user(item) for item in db.scalars(select(User).order_by(User.id))]

@app.post('/api/admin/users', status_code=201)
def create_user(data: AdminCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    item = User(email=data.email.lower().strip(), name=data.name.strip(), password_hash=passwords.hash(data.password), role=data.role, student_id=data.student_id, license_class=data.license_class)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Email or student ID already exists')
    return public_user(item)

@app.patch('/api/admin/users/{user_id}')
def edit_user(user_id: int, data: AdminEdit, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    item = db.get(User, user_id)
    if not item:
        raise HTTPException(404, 'User not found')
    if item.id == user.id and not data.active:
        raise HTTPException(409, 'You cannot deactivate your own account')
    if db.scalar(select(DrivingSession).where(DrivingSession.ended_at.is_(None), or_(DrivingSession.student_id == user_id, DrivingSession.instructor_id == user_id))):
        raise HTTPException(409, 'End this user’s active session first')
    for key, value in data.model_dump().items():
        setattr(item, key, value.strip().lower() if key == 'email' else value)
    item.auth_version += 1
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Email already exists')
    return public_user(item)

@app.delete('/api/admin/users/{user_id}')
def delete_user(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    if user.id == user_id:
        raise HTTPException(409, 'You cannot delete yourself')
    item = db.get(User, user_id)
    if not item:
        raise HTTPException(404, 'User not found')
    db.delete(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'User has audit records or pairings. Deactivate to preserve records, or release pairing first.')
    return {'ok': True}

@app.get('/api/export/learners.csv')
def export_learners(user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin', 'instructor')
    return learner_export(db, user)


@app.get('/api/export/sessions.csv')
def export_sessions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin', 'instructor')
    return session_export(db, user, local_time)


@app.get('/api/admin/export.{extension}')
def export(extension: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    roles(user, 'admin')
    if extension not in {'csv', 'xlsx'}:
        raise HTTPException(404, 'Use csv or xlsx')
    columns = ['student_id', 'name', 'license_class', 'readiness_score', 'exam_status', 'session_id', 'started_at', 'duration_minutes', 'passes', 'violations', 'demerit_points', 'mandatory_failure']
    rows = []
    for student in db.scalars(select(User).where(User.role == 'student')):
        score = readiness(db, student.id)['score']
        booking = db.scalar(select(ExamBooking).where(ExamBooking.student_id == student.id).order_by(ExamBooking.id.desc()))
        sessions = list(db.scalars(select(DrivingSession).where(DrivingSession.student_id == student.id)))
        for session in sessions or [None]:
            info = summary(db, session) if session else {}
            rows.append(dict(student_id=student.student_id, name=student.name, license_class=student.license_class, readiness_score=score, exam_status=booking.status if booking else 'none', session_id=session.id if session else '', started_at=session.started_at.isoformat() if session else '', **{key: info.get(key, '') for key in columns[7:]}))
    # Neutralize spreadsheet formulas in user-controlled strings for both formats.
    rows = [{k: spreadsheet_value(value) for k, value in row.items()} for row in rows]
    if extension == 'csv':
        buffer = io.StringIO(newline='')
        writer = csv.DictWriter(buffer, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
        payload, media = buffer.getvalue().encode('utf-8-sig'), 'text/csv'
    else:
        import pandas as pd
        buffer = io.BytesIO()
        pd.DataFrame(rows, columns=columns).to_excel(buffer, index=False, engine='openpyxl')
        payload, media = buffer.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return StreamingResponse(iter([payload]), media_type=media, headers={'Content-Disposition': f'attachment; filename="jpj-training.{extension}"'})

@app.get('/static/snapshots/{filename}')
def snapshot(filename: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    event = db.scalar(select(CheckEvent).where(CheckEvent.snapshot_file == filename))
    if not event or Path(filename).name != filename:
        raise HTTPException(404, 'Snapshot not found')
    session_access(db, user, event.session_id)
    path = SNAPSHOT_DIR / filename
    if not path.is_file():
        raise HTTPException(404, 'Snapshot file unavailable')
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

@app.get('/api/sessions/{session_id}/telemetry')
def telemetry(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session_access(db, user, session_id)
    if vision.session_id != session_id:
        raise HTTPException(409, 'Camera session is not active')
    with vision.lock:
        return dict(vision.status)

@app.get('/api/sessions/{session_id}/video')
def video(session_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session_access(db, user, session_id)
    async def stream():
        while vision.session_id == session_id and not await request.is_disconnected():
            with SessionLocal() as checkdb:
                live_user = checkdb.get(User, user.id)
                if not live_user or not live_user.active or live_user.auth_version != user.auth_version:
                    break
            with vision.lock:
                frame = vision.jpeg
            if frame:
                yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame + b'\r\n'
            await asyncio.sleep(.066)
    return StreamingResponse(stream(), media_type='multipart/x-mixed-replace; boundary=frame')

@app.websocket('/ws/sessions/{session_id}')
async def websocket(websocket: WebSocket, session_id: int):
    # Origin and signed cookie validation protect the WebSocket handshake.
    from urllib.parse import urlparse
    origin = websocket.headers.get('origin')
    if not origin or urlparse(origin).netloc != websocket.headers.get('host'):
        await websocket.close(code=1008)
        return
    with SessionLocal() as db:
        user = db.get(User, websocket.session.get('uid', 0))
        try:
            if not user or not user.active or user.auth_version != websocket.session.get('version'):
                raise HTTPException(401)
            session_access(db, user, session_id)
        except HTTPException:
            await websocket.close(code=1008)
            return
        version, uid = user.auth_version, user.id
    await websocket.accept()
    try:
        while vision.session_id == session_id:
            with SessionLocal() as db:
                user = db.get(User, uid)
                if not user or not user.active or user.auth_version != version:
                    await websocket.close(code=1008)
                    return
            with vision.lock:
                status = dict(vision.status)
            await websocket.send_json(status)
            await asyncio.sleep(.05)
        await websocket.close(code=1000)
    except (WebSocketDisconnect, RuntimeError):
        pass

PAGE_INFO = {'/theory': ('theory','Undang Theory Test (Ujian Undang-Undang KPP 01)'), '/assessment': ('assessment','Assessment management'), '/login': ('login', 'Welcome back'), '/register': ('register', 'Create learner account'), '/instructor/rookies': ('rookies', 'Your training roster'), '/checklist': ('checklist', 'Pre-drive safety check'), '/blindspot-session': ('session', 'Blind-spot training'), '/readiness-prediction': ('readiness', 'Test readiness'), '/profile': ('profile', 'Your profile'), '/admin': ('admin', 'Administration'), '/history': ('history', 'Session history')}

PAGE_INFO.update({
    '/overview': ('overview', 'Overview'),
    '/exam-bookings': ('bookings', 'Exam bookings'),
    '/assessment-standards': ('standards', 'Assessment standards'),
    '/question-bank': ('questions', 'Question bank'),
    '/student-exam-details': ('students', 'Student exam details'),
    '/help': ('help', 'Help?'),
    '/developer-log': ('developer_log', 'Developer log'),
})

def render_page(request: Request, db: Session):
    page, title = PAGE_INFO[request.url.path]
    user = None
    if page not in {'login', 'register'}:
        try:
            user = current_user(request, db)
        except HTTPException:
            return RedirectResponse('/login', status_code=303)
        if page == 'assessment':
            roles(user, 'admin', 'instructor')
            return RedirectResponse('/student-exam-details', status_code=303)
        if page == 'students':
            roles(user, 'admin', 'instructor')
        if page == 'theory':
            roles(user, 'student')
        if page == 'admin':
            roles(user, 'admin')
        if page == 'rookies':
            roles(user, 'instructor')
    request.session.setdefault('csrf', secrets.token_hex(32))
    reference = None
    if page == 'help' or (page == 'standards' and user.role != 'admin'):
        reference = standards(user, db)
    elif page == 'questions' and user.role != 'admin':
        reference = question_bank(user, db)
    elif page == 'students' and user.role == 'admin':
        reference = exam_directory(user, db)
        reference['instructor_names'] = {row['id']: row['name'] for row in reference['instructors']}
    return templates.TemplateResponse(request=request, name='page.html', context=dict(page=page, categories=CATEGORIES, camera_index=int(os.getenv('CAMERA_INDEX', '0')), overview=dashboard(db,user) if page=='overview' else None, reference=reference, title=title, demo_enabled=os.getenv('JPJ_DEMO_ACCOUNTS','1')=='1', user=user, csrf=request.session['csrf']))

def page_endpoint(request: Request, db: Session = Depends(get_db)):
    return render_page(request, db)
for path in PAGE_INFO:
    app.add_api_route(path, page_endpoint, methods=['GET'], response_class=HTMLResponse)

@app.get('/')
def home():
    return RedirectResponse('/overview', status_code=303)

@app.get('/report/{session_id}', response_class=HTMLResponse)
def report(session_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session = session_access(db, user, session_id)
    return templates.TemplateResponse(request=request, name='report.html', context=dict(info=summary(db, session), student=db.get(User, session.student_id), instructor=db.get(User, session.instructor_id) if session.instructor_id else None, readiness=readiness(db, session.student_id), generated_at=now()))

def staff(user=Depends(current_user)):
    roles(user, 'instructor', 'admin')
    return user

def administrator(user=Depends(current_user)):
    roles(user, 'admin')
    return user

def instructor(user=Depends(current_user)):
    roles(user, 'instructor')
    return user

def learner(user=Depends(current_user)):
    roles(user, 'student')
    return user

@app.get('/api/cameras')
def available_cameras(user=Depends(current_user)):
    with write_lock:
        if vision.session_id is not None:
            raise HTTPException(409, 'Scan before starting a camera session')
        devices = cameras.scan()
        return dict(cameras=devices, message='' if devices else cameras.DIAGNOSTIC)

class CameraChoice(BaseModel):
    index: int = Field(ge=0, le=4)

@app.post('/api/sessions/{session_id}/camera')
def switch_camera(session_id:int, choice:CameraChoice, user=Depends(current_user), db=Depends(get_db)):
    with write_lock:
        session = operator(db, user, session_id)
        with vision.lock:
            if vision.event_id:
                raise HTTPException(409, 'Complete the active check before switching cameras')
        try:
            vision.stop()
        except ValueError as error:
            raise HTTPException(409, str(error))
        session.yaw_base = None
        db.commit()
        vision.camera_index = choice.index
        vision.start(session)
        return {'ok':True}

@app.get('/api/session-defaults')
def session_defaults(user=Depends(current_user), db=Depends(get_db)):
    settings = db.get(ExamStandard,1)
    return {key:getattr(settings,key) for key in ('target_angle','hold_seconds','window_seconds','quiz_count')}

@app.post('/api/theory/start')
def start_quiz(user=Depends(learner), db=Depends(get_db)):
    with write_lock:
        return theory.start(db,user.id)

class Submission(BaseModel):
    token: str
    answers: dict[int, Literal['A','B','C','D']]

@app.post('/api/theory/submit')
def grade_quiz(data:Submission, user=Depends(learner), db=Depends(get_db)):
    with write_lock:
        return theory.submit(db,user.id,data.token,data.answers)

@app.get('/api/theory/progress')
def quiz_progress(user=Depends(learner), db=Depends(get_db)):
    return theory.progress(db,user.id)

class StandardsInput(BaseModel):
    target_angle: float = Field(ge=30,le=50)
    hold_seconds: float = Field(ge=.2,le=1)
    margin: float = Field(ge=0,le=20)
    window_seconds: float = Field(ge=2,le=15)
    quiz_count: int = Field(ge=1,le=100)
    pass_percent: float = Field(gt=0,le=100)
    booking_gate: float = Field(gt=0,le=100)
    weights: dict[int,int]

@app.get('/api/staff/standards')
def standards(user=Depends(current_user),db=Depends(get_db)):
    return dict(**serialize(db.get(ExamStandard,1)), demerits=[serialize(kind) for kind in db.scalars(select(DemeritType))])

@app.put('/api/staff/standards')
def set_standards(data:StandardsInput,user=Depends(administrator),db=Depends(get_db)):
    with write_lock, vision.lock:
        kinds=list(db.scalars(select(DemeritType)))
        if set(data.weights)!={k.id for k in kinds} or any(not 0<=v<=100 for v in data.weights.values()):
            raise HTTPException(422,'Supply a weight from 0 to 100 for every demerit')
        standard=db.get(ExamStandard,1)
        for key,value in data.model_dump(exclude={'weights'}).items():
            setattr(standard,key,value)
        for kind in kinds:
            kind.points=data.weights[kind.id]
        if vision.session_id:
            current=db.get(DrivingSession,vision.session_id)
            current.target_angle,current.hold_seconds=data.target_angle,data.hold_seconds
        db.commit()
        vision.threshold,vision.required,vision.margin=data.target_angle,data.hold_seconds,data.margin
        vision.tracker=type(vision.tracker)()
    return standards(user,db)

class QuestionInput(BaseModel):
    category:str
    question_text:str=Field(min_length=1,max_length=1600)
    option_a:str=Field(min_length=1,max_length=500)
    option_b:str=Field(min_length=1,max_length=500)
    option_c:str=Field(min_length=1,max_length=500)
    option_d:str=Field(min_length=1,max_length=500)
    correct_option:Literal['A','B','C','D']
    explanation:str=Field(min_length=1,max_length=2000)
    difficulty:Literal['easy','medium','hard']
    is_active:bool

@app.get('/api/staff/questions')
def question_bank(user=Depends(current_user),db=Depends(get_db)):
    return dict(categories=CATEGORIES, questions=[serialize(q) for q in db.scalars(select(TheoryQuestion).order_by(TheoryQuestion.id))])

def save_question(question,data,db):
    if data.category not in CATEGORIES:
        raise HTTPException(422,'Select a listed category')
    for key,value in data.model_dump().items():
        setattr(question,key,value)
    db.add(question)
    db.commit()
    return serialize(question)

@app.post('/api/staff/questions',status_code=201)
def add_question(data:QuestionInput,user=Depends(administrator),db=Depends(get_db)):
    return save_question(TheoryQuestion(),data,db)

@app.put('/api/staff/questions/{qid}')
def edit_question(qid:int,data:QuestionInput,user=Depends(administrator),db=Depends(get_db)):
    question=db.get(TheoryQuestion,qid)
    if not question:
        raise HTTPException(404,'Question not found')
    return save_question(question,data,db)

@app.delete('/api/staff/questions/{qid}')
def delete_question(qid:int,user=Depends(administrator),db=Depends(get_db)):
    question=db.get(TheoryQuestion,qid)
    if not question:
        raise HTTPException(404,'Question not found')
    db.delete(question)
    db.commit()
    return {'ok':True}

class ExamEdit(BaseModel):
    license_class:Literal['D','DA']
    exam_date:date|None
    theory_status:Literal['Unscheduled','Scheduled','Passed','Failed']
    practical_status:Literal['Unscheduled','Scheduled','Passed','Failed']
    remarks:str=Field(max_length=2000)
    instructor_id:int|None

@app.get('/api/staff/students')
def exam_directory(user=Depends(staff),db=Depends(get_db)):
    rows=[]
    for student in db.scalars(select(User).where(User.role=='student')):
        info=db.get(ExamInfo,student.id)
        pairing=db.get(Pairing,student.id)
        rows.append(dict(id=student.id,name=student.name,license_class=student.license_class,instructor_id=pairing.instructor_id if pairing else None,exam_date=info.exam_date if info else None,theory_status=info.theory_status if info else 'Unscheduled',practical_status=info.practical_status if info else 'Unscheduled',remarks=info.remarks if info else ''))
    return dict(students=rows,instructors=[dict(id=u.id,name=u.name) for u in db.scalars(select(User).where(User.role=='instructor',User.active.is_(True)))])

@app.put('/api/staff/students/{sid}')
def edit_exam(sid:int,data:ExamEdit,user=Depends(instructor),db=Depends(get_db)):
    with write_lock:
        student=db.get(User,sid)
        if not student or student.role!='student':
            raise HTTPException(404,'Learner not found')
        if db.scalar(select(DrivingSession).where(DrivingSession.student_id==sid,DrivingSession.ended_at.is_(None))):
            raise HTTPException(409,'End the active session before editing exam details')
        if data.instructor_id is not None:
            instructor=db.get(User,data.instructor_id)
            if not instructor or instructor.role!='instructor' or not instructor.active:
                raise HTTPException(422,'Choose an active instructor')
            db.merge(Pairing(student_id=sid,instructor_id=instructor.id))
        elif pairing:=db.get(Pairing,sid):
            db.delete(pairing)
        student.license_class=data.license_class
        db.merge(ExamInfo(student_id=sid,**data.model_dump(exclude={'license_class','instructor_id'})))
        db.commit()
    return {'ok':True}

@app.get('/booking-receipt/{booking_id}', response_class=HTMLResponse)
def receipt(booking_id: int, request: Request, user=Depends(current_user), db=Depends(get_db)):
    booking = db.get(ExamBooking, booking_id)
    if not booking:
        raise HTTPException(404, 'Booking not found')
    student = student_access(db, user, booking.student_id)
    return templates.TemplateResponse(request=request, name='receipt.html', context=dict(
        booking=booking, student=student, officer=db.get(User, booking.reviewed_by) if booking.reviewed_by else None))


def dashboard(db, user):
    if user.role == 'student':
        result = readiness(db, user.id)
        booking = db.scalar(select(ExamBooking).where(ExamBooking.student_id==user.id).order_by(ExamBooking.id.desc()))
        steps = [('Undang theory (KPP 01)', '/theory', result['theory']['attempts'] > 0),
                 ('Pre-drive checklist', '/checklist', result['completed_checklists'] > 0),
                 ('Supervised training (KPP 03)', '/blindspot-session', result['evidence']),
                 ('Readiness & exam booking', '/readiness-prediction', bool(booking and booking.status in ('pending','approved')))]
        next_step = next((step for step in steps if not step[2]), ('View exam bookings','/exam-bookings',True))
        return dict(steps=steps, stats={'Theory attempts':result['theory']['attempts'], 'Completed sessions':result['completed_sessions'],
                    'Theory pass estimate': (f"{result['theory_pass_estimate']:.1f}%" if result['theory_pass_estimate'] is not None else 'Awaiting first mock'),
                    'Booking status':booking.status.title() if booking else 'No request'}, actions=[(next_step[0],next_step[1])])
    learners = select(User.id).where(User.role=='student',User.active.is_(True))
    if user.role == 'instructor':
        roster = list(db.scalars(learners.join(Pairing,Pairing.student_id==User.id).where(Pairing.instructor_id==user.id)))
        unassigned = learners.where(~User.id.in_(select(Pairing.student_id)))
        count = db.scalar(select(func.count(DrivingSession.id)).where(DrivingSession.instructor_id==user.id,DrivingSession.ended_at.is_not(None)))
        return dict(stats={'Unassigned learners':db.scalar(select(func.count()).select_from(unassigned.subquery())),
                    'Active roster':len(roster),'Completed supervised sessions':count,
                    'Ready for booking':sum(readiness(db, sid)['eligible'] for sid in roster)},
                    actions=[('Student roster','/instructor/rookies'),('Live training','/blindspot-session'),('Student exam details','/student-exam-details')])
    return dict(stats={'Total learners':db.scalar(select(func.count(User.id)).where(User.role=='student')),
                'Pending bookings':db.scalar(select(func.count(ExamBooking.id)).where(ExamBooking.status=='pending')),
                'Active Undang questions':db.scalar(select(func.count(TheoryQuestion.id)).where(TheoryQuestion.is_active.is_(True))),
                'Booking threshold':f"{max(80,db.get(ExamStandard,1).booking_gate):g}%"},
                actions=[('Exam bookings','/exam-bookings'),('Assessment standards','/assessment-standards'),('Question bank','/question-bank')])
