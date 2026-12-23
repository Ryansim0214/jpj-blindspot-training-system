from sqlalchemy import Date, Text, JSON
from datetime import date
from sqlalchemy.orm import synonym
"""3NF entities: computed aggregates are not duplicated in storage."""
from datetime import datetime, timezone
from sqlalchemy import String, Float, Integer, Boolean, DateTime, ForeignKey, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database import Base

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class User(Base):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    student_id: Mapped[str | None] = mapped_column(String(30), unique=True, nullable=True)
    license_class: Mapped[str] = mapped_column(String(2), default='DA')
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (CheckConstraint("role IN ('student','instructor','admin')"), CheckConstraint("license_class IN ('D','DA')"))

class Pairing(Base):
    __tablename__ = 'pairings'
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    instructor_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime, default=now)

class Checklist(Base):
    __tablename__ = 'checklists'
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    verified_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    transmission: Mapped[str] = mapped_column(String(2))
    mirrors: Mapped[bool] = mapped_column(Boolean)
    posture: Mapped[bool] = mapped_column(Boolean)
    seatbelt: Mapped[bool] = mapped_column(Boolean)
    handbrake: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (CheckConstraint("transmission IN ('D','DA')"),)

class DrivingSession(Base):
    __tablename__ = 'driving_sessions'
    id: Mapped[int] = mapped_column(primary_key=True)
    checklist_id: Mapped[int] = mapped_column(ForeignKey('checklists.id'), unique=True)
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    instructor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    yaw_base: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_angle: Mapped[float] = mapped_column(Float, default=40.)
    hold_seconds: Mapped[float] = mapped_column(Float, default=.4)
    __table_args__ = (CheckConstraint('target_angle >= 30 AND target_angle <= 50'), CheckConstraint('hold_seconds >= 0.2'))

class CheckEvent(Base):
    __tablename__ = 'check_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey('driving_sessions.id'), index=True)
    maneuver: Mapped[str] = mapped_column(String(30))
    triggered_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    deadline: Mapped[datetime] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome: Mapped[str] = mapped_column(String(15), default='pending')
    max_delta: Mapped[float] = mapped_column(Float, default=0.)
    snapshot_file: Mapped[str | None] = mapped_column(String(200), nullable=True)
    __table_args__ = (CheckConstraint("outcome IN ('pending','pass','violation')"),)

class DemeritType(Base):
    __tablename__ = 'demerit_types'
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(80), unique=True)
    points: Mapped[int] = mapped_column(Integer)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)

class Demerit(Base):
    points_at_entry: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __tablename__ = 'demerits'
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey('driving_sessions.id'), index=True)
    type_id: Mapped[int] = mapped_column(ForeignKey('demerit_types.id'))
    recorded_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

class ExamBooking(Base):
    __tablename__ = 'exam_bookings'
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    status: Mapped[str] = mapped_column(String(15), default='pending')
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at = synonym('requested_at')
    reviewed_by_id = synonym('reviewed_by')
    receipt_code: Mapped[str | None] = mapped_column(String(48), unique=True)
    license_class: Mapped[str | None] = mapped_column(String(2))
    readiness_score: Mapped[float | None]
    preferred_date: Mapped[date | None] = mapped_column(Date)
    scheduled_date: Mapped[date | None] = mapped_column(Date)
    reviewer_notes: Mapped[str | None] = mapped_column(Text)
    sandbox_fee_label: Mapped[str] = mapped_column(String(80), default='RM 0.00 (FYP Simulation Sandbox)')
    __table_args__ = (CheckConstraint("status IN ('pending','approved','rejected')"),)



class ExamStandard(Base):
    __tablename__ = 'exam_standards'
    id: Mapped[int] = mapped_column(primary_key=True)
    target_angle: Mapped[float] = mapped_column(default=40.)
    hold_seconds: Mapped[float] = mapped_column(default=.4)
    margin: Mapped[float] = mapped_column(default=8.)
    window_seconds: Mapped[float] = mapped_column(default=5.)
    quiz_count: Mapped[int] = mapped_column(default=10)
    pass_percent: Mapped[float] = mapped_column(default=80.)
    booking_gate: Mapped[float] = mapped_column(default=80.)

class ExamInfo(Base):
    __tablename__ = 'student_exam_info'
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    exam_date: Mapped[date | None] = mapped_column(Date)
    theory_status: Mapped[str] = mapped_column(String(20))
    practical_status: Mapped[str] = mapped_column(String(20))
    remarks: Mapped[str] = mapped_column(Text)

class TheoryQuestion(Base):
    __tablename__ = 'theory_questions'
    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(100))
    question_text: Mapped[str] = mapped_column(Text)
    option_a: Mapped[str] = mapped_column(Text)
    option_b: Mapped[str] = mapped_column(Text)
    option_c: Mapped[str] = mapped_column(Text)
    option_d: Mapped[str] = mapped_column(Text)
    correct_option: Mapped[str] = mapped_column(String(1))
    explanation: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(String(12))
    is_active: Mapped[bool] = mapped_column(default=True)

class QuizTicket(Base):
    __tablename__ = 'quiz_tickets'
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    token: Mapped[str] = mapped_column(String(64))
    questions: Mapped[list] = mapped_column(JSON)
    pass_percent: Mapped[float]

class TheoryAttempt(Base):
    __tablename__ = 'theory_attempts'
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    total_questions: Mapped[int]
    correct_count: Mapped[int]
    score_percent: Mapped[float]
    predicted_pass_prob: Mapped[float]
    weakest_category: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=now)

class TheoryAttemptAnswer(Base):
    __tablename__ = 'theory_attempt_answers'
    id: Mapped[int] = mapped_column(primary_key=True)
    attempt_id: Mapped[int] = mapped_column(ForeignKey('theory_attempts.id'))
    question_id: Mapped[int | None] = mapped_column(ForeignKey('theory_questions.id', ondelete='SET NULL'))
    category: Mapped[str] = mapped_column(String(100))
    selected_option: Mapped[str] = mapped_column(String(1))
    is_correct: Mapped[bool]
