"""Deterministic, fictional learner histories for the local defense demonstration."""
from datetime import timedelta, timezone
from random import Random

from pwdlib import PasswordHash
from sqlalchemy import select

import theory
from models import (CheckEvent, Checklist, Demerit, DemeritType, DrivingSession, ExamBooking,
                    ExamStandard, Pairing, TheoryQuestion, User, now)
from training_records import readiness


def add_session(db, learner, instructor, started, minutes, passes, checks, deductions):
    standard = db.get(ExamStandard, 1)
    operator_id = instructor.id if instructor else learner.id
    checklist = Checklist(student_id=learner.id, verified_by=operator_id, transmission=learner.license_class,
                          mirrors=True, posture=True, seatbelt=True, handbrake=True, created_at=started)
    db.add(checklist)
    db.flush()
    session = DrivingSession(checklist_id=checklist.id, student_id=learner.id,
                             instructor_id=instructor.id if instructor else None, started_at=started,
                             ended_at=started + timedelta(minutes=minutes), yaw_base=1.5,
                             target_angle=standard.target_angle, hold_seconds=standard.hold_seconds)
    db.add(session)
    db.flush()
    maneuvers = ('Left turn', 'Right turn', 'Lane change')
    for i in range(checks):
        triggered = started + timedelta(minutes=minutes * (i + 1) / (checks + 1))
        # Distribute missed checks through the drive, retaining the exact requested pass count.
        passed = (i + 1) * passes // checks > i * passes // checks
        deadline = triggered + timedelta(seconds=standard.window_seconds)
        db.add(CheckEvent(session_id=session.id, maneuver=maneuvers[i % len(maneuvers)],
                          triggered_at=triggered, deadline=deadline,
                          completed_at=triggered + timedelta(seconds=standard.hold_seconds + .5) if passed else deadline,
                          outcome='pass' if passed else 'violation',
                          max_delta=standard.target_angle + 2 + i % 7 if passed else 14 + i % 9))
    for label in deductions:
        kind = db.scalars(select(DemeritType).where(DemeritType.label == label)).one()
        db.add(Demerit(session_id=session.id, type_id=kind.id, points_at_entry=kind.points,
                       recorded_by=operator_id, created_at=session.ended_at - timedelta(minutes=1)))


def add_quiz(db, learner, pool, correct, when, seed):
    questions = [theory.question_dict(q) for q in Random(seed).sample(pool, 10)]
    answers = {}
    for index, q in enumerate(questions):
        right = q['correct_option']
        answers[q['id']] = right if index < correct else next(option for option in 'ABCD' if option != right)
    theory.record_attempt(db, learner.id, questions, answers, created_at=when)


def seed_showcase(db):
    staff = {}
    for role in ('admin', 'instructor'):
        account = db.scalar(select(User).where(User.email == role + '@jpj.local'))
        if not account or not account.active or account.role != role:
            raise ValueError(f'The showcase needs the active demo {role} account. Check demo-account settings.')
        staff[role] = account
    pool = list(db.scalars(select(TheoryQuestion).where(TheoryQuestion.is_active.is_(True)).order_by(TheoryQuestion.id)))
    today = now()
    messages = []
    for key, name, license_class in [('ready', 'Ready Candidate', 'DA'), ('risk', 'At-Risk Candidate', 'D')]:
        email = f'{key}.student@jpj.local'
        if db.scalar(select(User.id).where(User.email == email)):
            messages.append(f'Existing account skipped: {email}')
            continue
        if len(pool) < 10:
            raise ValueError('The showcase needs ten active questions to grade each example mock.')
        identifier = 'SHOWCASE-' + key.upper()
        if db.scalar(select(User.id).where(User.student_id == identifier)):
            identifier = None
        learner = User(name=name, email=email, role='student', license_class=license_class,
                       student_id=identifier, password_hash=PasswordHash.recommended().hash('Student123!'))
        db.add(learner)
        db.flush()
        instructor = staff['instructor']
        db.add(Pairing(student_id=learner.id, instructor_id=instructor.id, accepted_at=today - timedelta(days=16)))
        if key == 'ready':
            sessions = [(85, 33, 50, instructor, []), (70, 4, 5, None, []),
                        (80, 23, 25, instructor, []), (90, 30, 30, instructor, [])]
            quizzes = (8, 9)
        else:
            sessions = [(75, 33, 100, instructor, ['Signal timing', 'Stop-line']),
                        (30, 3, 6, instructor, ['Clutch control', 'Stop-line'])]
            quizzes = (4,)
        for index, (minutes, passed, total, supervisor, deductions) in enumerate(sessions):
            add_session(db, learner, supervisor, today - timedelta(days=14 - 3 * index),
                        minutes, passed, total, deductions)
        for index, correct in enumerate(quizzes):
            add_quiz(db, learner, pool, correct, today - timedelta(days=6 - 2 * index), 100 + index)
        result = readiness(db, learner.id)
        if key == 'ready':
            if not result['eligible'] or result['score'] < 85:
                raise ValueError('The current school standards prevent showcase approval. Use a separate demo database.')
            requested = today - timedelta(days=2)
            myt = timezone(timedelta(hours=8))
            exam_date = today.replace(tzinfo=timezone.utc).astimezone(myt).date() + timedelta(days=7)
            booking = ExamBooking(student_id=learner.id, status='approved', requested_at=requested,
                                  reviewed_at=today - timedelta(days=1), reviewed_by=staff['admin'].id,
                                  preferred_date=exam_date, scheduled_date=exam_date, license_class=license_class,
                                  readiness_score=result['score'], reviewer_notes='Approved for the school mock practical.')
            db.add(booking)
            db.flush()
            year = requested.replace(tzinfo=timezone.utc).astimezone(myt).year
            booking.receipt_code = f'JPJ-MOCK-{year}-{booking.id:04d}'
        elif result['eligible'] or result['score'] >= 50:
            raise ValueError('The at-risk showcase history did not reproduce the expected locked booking.')
        messages.append(f"Created {name}: {email}, calculated readiness {result['score']:.2f}%")
    return messages
