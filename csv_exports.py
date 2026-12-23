"""Spreadsheet exports for all learners or one instructor's current roster."""
import csv
import io

from fastapi.responses import Response
from sqlalchemy import select

from models import Checklist, DrivingSession, ExamBooking, Pairing, User
from training_records import readiness, summary


def spreadsheet_value(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def csv_download(filename, columns, rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([spreadsheet_value(value) for value in row])
    return Response(buffer.getvalue().encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})


def roster(user):
    query = select(User).where(User.role == 'student')
    if user.role == 'instructor':
        query = query.join(Pairing, Pairing.student_id == User.id).where(Pairing.instructor_id == user.id)
    return query


def learner_export(db, user):
    columns = ['learner_id', 'student_id', 'name', 'license_class', 'completed_sessions',
               'blindspot_compliance_percent', 'average_instructor_demerits', 'theory_average_percent',
               'overall_readiness_percent', 'booking_status']

    def rows():
        for student in db.scalars(roster(user).order_by(User.id)):
            result = readiness(db, student.id)
            metrics = result['metrics']
            status = db.scalar(select(ExamBooking.status).where(ExamBooking.student_id == student.id)
                               .order_by(ExamBooking.id.desc()).limit(1))
            yield [student.id, student.student_id, student.name, student.license_class, result['completed_sessions'],
                   round(metrics['blindspot_compliance_rate'], 2), round(metrics['avg_instructor_demerit_score'], 2),
                   round(result['theory_score_avg'], 2) if result['theory_score_avg'] is not None else None,
                   result['score'], status or 'none']

    return csv_download('learners.csv', columns, rows())


def session_export(db, user, local_time):
    columns = ['session_id', 'learner_id', 'student_id', 'name', 'license_class', 'started_at_myt', 'ended_at_myt',
               'supervised', 'passes', 'violations', 'max_delta_yaw_degrees', 'demerit_points', 'assessment_outcome']
    learners = roster(user).subquery()
    query = (select(DrivingSession, learners.c.student_id, learners.c.name, Checklist.transmission)
             .join(learners, learners.c.id == DrivingSession.student_id)
             .join(Checklist, Checklist.id == DrivingSession.checklist_id).order_by(DrivingSession.id))

    def rows():
        for session, identifier, name, license_class in db.execute(query):
            info = summary(db, session)
            maximum = max((event['max_delta'] for event in info['events']), default=None)
            yield [session.id, session.student_id, identifier, name, license_class, local_time(session.started_at),
                   local_time(session.ended_at) if session.ended_at else None, session.instructor_id is not None,
                   info['passes'], info['violations'], maximum, info['demerit_points'], info['assessment_outcome']]

    return csv_download('sessions.csv', columns, rows())
