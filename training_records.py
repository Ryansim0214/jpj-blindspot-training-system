"""Training record calculations shared by reports, exports and the showcase CLI."""
from sqlalchemy import select

import theory
from ml_predictor import overall, predictor
from models import CheckEvent, Checklist, Demerit, DemeritType, DrivingSession, ExamStandard, now


def serialize(obj):
    return {column.name: getattr(obj, column.name) for column in obj.__table__.columns}

def summary(db, session):
    events = list(db.scalars(select(CheckEvent).where(CheckEvent.session_id == session.id).order_by(CheckEvent.id)))
    deductions = db.execute(select(Demerit, DemeritType).join(DemeritType, Demerit.type_id == DemeritType.id).where(Demerit.session_id == session.id)).all()
    duration = max(0, ((session.ended_at or now()) - session.started_at).total_seconds() / 60)
    passed = sum(event.outcome == 'pass' for event in events)
    violations = sum(event.outcome == 'violation' for event in events)
    mandatory = any(kind.mandatory for _, kind in deductions)
    outcome = 'unassessed'
    if not session.ended_at:
        outcome = 'in_progress'
    elif mandatory or violations:
        outcome = 'fail'
    elif passed:
        outcome = 'pass'
    return dict(**serialize(session), assessment_outcome=outcome, duration_minutes=round(duration, 2), passes=passed,
                violations=violations, checks=len(events),
                compliance=round(100 * passed / len(events), 1) if events else 0,
                demerit_points=sum(item.points_at_entry if item.points_at_entry is not None else kind.points for item, kind in deductions), mandatory_failure=mandatory,
                demerits=[dict(id=item.id, label=kind.label, points=item.points_at_entry if item.points_at_entry is not None else kind.points, mandatory=kind.mandatory, created_at=item.created_at) for item, kind in deductions],
                events=[dict(**serialize(event), snapshot_url=f'/static/snapshots/{event.snapshot_file}' if event.snapshot_file else None) for event in events])

def readiness(db, student_id):
    sessions = list(db.scalars(select(DrivingSession).where(DrivingSession.student_id == student_id, DrivingSession.ended_at.is_not(None)).order_by(DrivingSession.id)))
    summaries = [summary(db, item) for item in sessions]
    checks = sum(item['checks'] for item in summaries)
    passes = sum(item['passes'] for item in summaries)
    # Checklists are persisted even when incomplete; denominator includes all attempts.
    lists = list(db.scalars(select(Checklist).where(Checklist.student_id == student_id)))
    complete = sum(all([c.mirrors, c.posture, c.seatbelt, c.handbrake]) for c in lists)
    supervised = [item for item in summaries if item['instructor_id']]
    metrics = dict(blindspot_compliance_rate=100 * passes / checks if checks else 0,
                   checklist_completion_rate=100 * complete / len(lists) if lists else 0,
                   total_practice_duration_minutes=sum(item['duration_minutes'] for item in summaries),
                   avg_instructor_demerit_score=sum(item['demerit_points'] for item in supervised) / len(supervised) if supervised else 0)
    # A later clean supervised assessment is required to clear mandatory failure.
    mandatory = supervised[-1]['mandatory_failure'] if supervised else False
    practical = predictor.predict(metrics, evidence=any(item['passes'] + item['violations'] > 0 for item in supervised), mandatory_failure=mandatory)
    learning = theory.progress(db, student_id)
    practical['theory_pass_estimate'] = learning['probability']
    practical['theory_probability'] = learning['probability']  # v1.4 API name, also percentage points.
    result = overall(practical, learning['average'], max(80., db.get(ExamStandard, 1).booking_gate))
    # Without supervised evidence, report observable practice gains separately.
    provisional_practical = (.60 * metrics['blindspot_compliance_rate']
                             + .20 * metrics['checklist_completion_rate']
                             + .20 * min(metrics['total_practice_duration_minutes'] / 300, 1) * 100)
    result['practice_component'] = provisional_practical
    result['provisional_score'] = (round(.8 * provisional_practical + .2 * (learning['average'] or 0), 1)
                                   if not practical['evidence'] and (sessions or learning['attempts']) else None)
    result.update(theory=learning, completed_sessions=len(sessions), completed_checklists=complete,
                  trend=[dict(session_id=row['id'], compliance=row['compliance'], checks=row['checks'],
                              started_at=row['started_at'].isoformat()) for row in sorted(summaries, key=lambda r:r['started_at'])])
    return result
