import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
os.environ['DATABASE_URL'] = 'sqlite:///' + tempfile.mktemp(prefix='jpj-tests-', suffix='.db')
os.environ['SESSION_SECRET'] = 'test-only-secret-never-use-in-production'
os.environ['MPLCONFIGDIR'] = tempfile.mkdtemp(prefix='jpj-mpl-')
import pytest
import numpy as np
import cv2
from fastapi.testclient import TestClient
from sqlalchemy import select
from database import Base, engine, SessionLocal
from main import app, passwords, readiness
from models import User, DrivingSession, Checklist, CheckEvent, Pairing, Demerit, DemeritType, now
from vision_engine import vision, HoldTracker, VisionEngine, SNAPSHOT_DIR
from datetime import timedelta

@pytest.fixture
def client(monkeypatch, tmp_path):
    import main, vision_engine
    main.login_attempts.clear()
    monkeypatch.setattr(main, 'SNAPSHOT_DIR', tmp_path)
    monkeypatch.setattr(vision_engine, 'SNAPSHOT_DIR', tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    vision.session_id = vision.event_id = None
    vision.thread = None
    with SessionLocal() as db:
        for role, email in [('admin','admin@school.test'),('instructor','instructor@school.test'),('student','student@school.test'),('student','other@school.test')]:
            db.add(User(name=email.split('@')[0], email=email, password_hash=passwords.hash('ValidPassword123!'), role=role, student_id=email.split('@')[0], license_class='DA'))
        db.commit()
    # No USB camera is attached to the CI machine. Keep the actual engine's
    # event handling/calibration/hold code, but do not open hardware here.
    def start(session):
        vision.session_id, vision.student_id = session.id, session.student_id
        vision.baseline = None
        vision.calibrating = False
        vision.threshold, vision.required = session.target_angle, session.hold_seconds
        vision.status = dict(state='ready', face=True, sequence=0, hold_duration=0.)
        vision.last_frame = np.zeros((540, 960, 3), np.uint8)
        vision.last_frame_at = None
    monkeypatch.setattr(vision, 'start', start)
    with TestClient(app) as client:
        yield client
    vision.session_id = None

def auth(client, email):
    csrf = client.get('/api/auth/csrf').json()['csrf']
    result = client.post('/api/login', headers={'X-CSRF-Token':csrf}, json={'email':email, 'password':'ValidPassword123!'})
    assert result.status_code == 200, result.text
    return {'X-CSRF-Token': result.json()['csrf']}

def pair_and_start(client):
    headers=auth(client, 'instructor@school.test')
    assert client.post('/api/rookies/3/claim',headers=headers).status_code==200
    checklist=client.post('/api/checklists',headers=headers,json=dict(student_id=3,transmission='DA',mirrors=True,posture=True,seatbelt=True,handbrake=True)).json()['id']
    response=client.post('/api/sessions',headers=headers,json={'checklist_id':checklist})
    assert response.status_code==201,response.text
    return headers,response.json()['id']

def test_auth_csrf_roles_and_pages(client):
    assert client.post('/api/login',json={}).status_code==403
    assert client.get('/api/me').status_code==401
    assert client.get('/login').status_code==200
    headers=auth(client,'student@school.test')
    assert client.get('/api/admin/users').status_code==403
    assert client.get('/admin').status_code==403
    assert client.get('/instructor/rookies').status_code==403
    assert client.get('/api/readiness/4').status_code==403
    assert client.post('/api/bookings',headers=headers).status_code==403
    for path in ['/checklist','/blindspot-session','/readiness-prediction','/profile','/history']:
        assert client.get(path).status_code==200,path
    assert client.get('/api/me').json()['role']=='student'

def test_pairing_and_checklist_gate(client):
    headers=auth(client,'instructor@school.test')
    assert client.post('/api/checklists',headers=headers,json=dict(student_id=3,transmission='DA',mirrors=True,posture=True,seatbelt=True,handbrake=True)).status_code==403
    assert client.post('/api/rookies/3/claim',headers=headers).status_code==200
    assert client.post('/api/rookies/3/claim',headers=headers).status_code==409
    incomplete=client.post('/api/checklists',headers=headers,json=dict(student_id=3,transmission='DA',mirrors=False,posture=True,seatbelt=True,handbrake=True)).json()
    assert not incomplete['verified']
    assert client.post('/api/sessions',headers=headers,json={'checklist_id':incomplete['id']}).status_code==409
    assert client.get('/instructor/rookies').status_code==200

def test_camera_event_snapshot_report_and_access(client):
    headers,sid=pair_and_start(client)
    assert client.post(f'/api/sessions/{sid}/trigger',headers=headers,json={'maneuver':'Left turn'}).status_code==409
    vision.baseline=5.
    response=client.post(f'/api/sessions/{sid}/trigger',headers=headers,json={'maneuver':'Left turn','window_seconds':2})
    assert response.status_code==200,response.text
    vision.max_delta=22.
    with vision.lock:
        vision.finish_event(False)
    data=client.get(f'/api/sessions/{sid}').json()
    assert data['violations']==1
    photo=data['events'][0]['snapshot_url']
    assert client.get(photo).status_code==200
    assert client.get(f'/report/{sid}').status_code==200
    assert client.post(f'/api/sessions/{sid}/demerits',headers=headers,json={'type_id':1}).status_code==200
    assert client.delete('/api/rookies/3/claim',headers=headers).status_code==409
    assert client.post(f'/api/sessions/{sid}/end',headers=headers).status_code==200
    assert client.post(f'/api/sessions/{sid}/trigger',headers=headers,json={'maneuver':'Left turn'}).status_code==409
    auth(client,'other@school.test')
    assert client.get(photo).status_code==403
    assert client.get(f'/report/{sid}').status_code==403
    assert client.get(f'/api/sessions/{sid}/telemetry').status_code==403

def test_readiness_booking_and_recheck(client):
    with SessionLocal() as db:
        item=Checklist(student_id=3,verified_by=2,transmission='DA',mirrors=True,posture=True,seatbelt=True,handbrake=True)
        db.add(item);db.flush()
        session=DrivingSession(checklist_id=item.id,student_id=3,instructor_id=2,started_at=now()-timedelta(minutes=300),ended_at=now())
        db.add(session);db.flush()
        db.add(CheckEvent(session_id=session.id,maneuver='Left turn',deadline=now(),outcome='pass',completed_at=now(),max_delta=48))
        db.commit()
        result=readiness(db,3)
        assert result['eligible'],result
        sid=session.id
    headers=auth(client,'student@school.test')
    booking=client.post('/api/bookings',headers=headers,json={'preferred_date':'2099-05-10'})
    assert booking.status_code==200,booking.text
    assert client.post('/api/bookings',headers=headers).status_code==409
    headers=auth(client,'admin@school.test')
    with SessionLocal() as db:
        mandatory=db.scalar(select(DemeritType).where(DemeritType.mandatory.is_(True)))
        db.add(Demerit(session_id=sid,type_id=mandatory.id,recorded_by=2));db.commit()
    assert client.patch(f"/api/bookings/{booking.json()['id']}",headers=headers,json={'status':'approved'}).status_code==409
    assert client.patch(f"/api/bookings/{booking.json()['id']}",headers=headers,json={'status':'rejected'}).status_code==200

def test_admin_exports_crud_profile(client):
    headers=auth(client,'admin@school.test')
    data=dict(email='new@school.test',name='New Instructor',password='ValidPassword123!',student_id='staff123',license_class='D',role='instructor')
    response=client.post('/api/admin/users',headers=headers,json=data)
    assert response.status_code==201,response.text
    uid=response.json()['id']
    assert client.patch(f'/api/admin/users/{uid}',headers=headers,json=dict(email='new@school.test',name='Edited Name',license_class='DA',active=False)).status_code==200
    assert client.delete(f'/api/admin/users/{uid}',headers=headers).status_code==200
    for extension in ['csv','xlsx']:
        response=client.get('/api/admin/export.'+extension)
        assert response.status_code==200 and len(response.content)>100
    assert client.get('/admin').status_code==200
    assert client.patch('/api/profile',headers=headers,json=dict(name='Admin Updated',student_id='admin',license_class='DA',current_password='wrong',new_password='NewValidPassword123!')).status_code==400

def test_public_registration_cannot_escalate(client):
    token=client.get('/api/auth/csrf').json()['csrf']
    result=client.post('/api/register',headers={'X-CSRF-Token':token},json=dict(email='learner@school.test',name='Learner',password='ValidPassword123!',student_id='L555',role='admin'))
    assert result.status_code==201
    assert result.json()['role']=='student'

def test_continuous_hold_requires_valid_frames():
    tracker=HoldTracker()
    for timestamp in [0,.1,.2,.3,.4]:
        assert not tracker.update(timestamp,True,45,45,.5)[1]
    assert tracker.update(.51,True,45,45,.5)[1]
    assert not tracker.update(.52,False,0,45,.5)[1]
    assert tracker.update(.6,True,45,45,.5)[1]  # brief dropout preserves accumulated hold
    assert not tracker.update(2,True,45,45,.5)[1]
    assert not tracker.update(2.1,True,44.9,45,.5)[1]

def test_solvepnp_recovers_synthetic_pose():
    from types import SimpleNamespace
    width,height=960,540
    camera=np.array([[width,0,width/2],[0,width,height/2],[0,0,1]],dtype=float)
    yaw=np.deg2rad(47)
    matrix=np.array([[np.cos(yaw),0,np.sin(yaw)],[0,1,0],[-np.sin(yaw),0,np.cos(yaw)]])
    rotation,_=cv2.Rodrigues(matrix)
    points,_=cv2.projectPoints(VisionEngine.MODEL,rotation,np.array([0.,0.,1500.]),camera,np.zeros((4,1)))
    landmarks=[SimpleNamespace(x=0.,y=0.) for _ in range(468)]
    for index,point in zip(VisionEngine.LANDMARK_IDS,points.reshape(-1,2)):
        landmarks[index]=SimpleNamespace(x=point[0]/width,y=point[1]/height)
    pose=VisionEngine.pose(landmarks,width,height)
    assert pose is not None
    assert pose[1]==pytest.approx(47,abs=.01)

def test_thirty_frame_calibration_persists_baseline(client):
    headers,sid=pair_and_start(client)
    response=client.post(f'/api/sessions/{sid}/calibrate',headers=headers)
    assert response.status_code==200
    with vision.lock:
        for _ in range(29):
            vision._calibration_sample(8.)
        assert vision.baseline is None
        vision._calibration_sample(8.)
    assert vision.baseline==pytest.approx(8.)
    assert not vision.calibrating
    with SessionLocal() as db:
        assert db.get(DrivingSession,sid).yaw_base==pytest.approx(8.)
    vision.samples=[]
    vision.calibrating=True
    with vision.lock:
        for index in range(30):
            vision._calibration_sample(30. if index%2 else -30.)
    assert vision.calibrating
    assert vision.samples==[]

def test_mediapipe_bundled_face_mesh_runtime():
    import mediapipe as mp
    with mp.solutions.face_mesh.FaceMesh(max_num_faces=1, refine_landmarks=False) as mesh:
        result=mesh.process(np.zeros((240,320,3),dtype=np.uint8))
    assert not result.multi_face_landmarks

def test_stabilization_and_release():
    engine = VisionEngine()
    assert engine.stabilize(2.) == 0
    assert engine.stabilize(6.) == 0
    assert engine.stabilized_yaw == pytest.approx(2.2)
    assert engine.displayed_yaw == 2.
    assert engine.stabilize(42.2) == 18
    assert engine.stabilized_yaw == pytest.approx(18.2)
    tracker = HoldTracker()
    def step(t, angle):
        return tracker.update(t, angle is not None, angle or 0, 40, .4)
    assert step(0,39) == (0,False)
    assert step(.05,41) == (0,False)
    assert step(.20,34)[0] == pytest.approx(.15)
    assert step(.25,None)[0] == pytest.approx(.15)
    assert step(.43,33)[0] == pytest.approx(.15)
    assert step(.58,35)[0] == pytest.approx(.30)
    assert step(.71,32)[1]
    assert step(.72,31) == (0,False)
    step(1,45); step(1.10,45)
    assert step(1.46,None) == (0,False)

def test_windows_camera_black_frame_fallback(monkeypatch):
    import cameras
    instances=[]
    class Capture:
        def __init__(self):
            self.released=False
            self.reads=0
            instances.append(self)
        def open(self,idx,backend):
            self.backend=backend
            self.index=idx
            return True
        def set(self,prop,value):
            if prop==cv2.CAP_PROP_FRAME_WIDTH:
                self.width=value
        def read(self):
            self.reads+=1
            return True,np.full((2,2,3),0 if self.backend==cv2.CAP_DSHOW else 100,np.uint8)
        def release(self):
            self.released=True
    monkeypatch.setattr(cameras.platform,'system',lambda:'Windows')
    monkeypatch.setattr(cameras.cv2,'VideoCapture',Capture)
    monkeypatch.setattr(cameras.time,'sleep',lambda _:None)
    result=cameras.open_camera(3)
    assert [c.width for c in instances]==[1920,640,1920]
    assert [c.reads for c in instances]==[10,10,1]
    assert all(c.released for c in instances[:-1])
    assert result.backend==cv2.CAP_MSMF and result.index==3

def test_quiz_grade_history_and_prediction(client):
    from models import TheoryQuestion
    headers=auth(client,'student@school.test')
    assert client.get('/theory').status_code==200
    sets=[]
    for attempt_no in range(2):
        ticket=client.post('/api/theory/start',headers=headers).json()
        questions=ticket['questions']
        ids={q['id'] for q in questions}
        assert len(ids)==10 and all('correct_option' not in q and 'explanation' not in q for q in questions)
        sets.append(ids)
        with SessionLocal() as db:
            answers={q['id']:db.get(TheoryQuestion,q['id']).correct_option for q in questions}
        if attempt_no==0:
            first=questions[0]['id']
            answers[first]='B' if answers[first]=='A' else 'A'
        payload=dict(token=ticket['token'],answers=answers)
        result=client.post('/api/theory/submit',headers=headers,json=payload).json()
        assert result['correct']==9+attempt_no
        assert len(result['review'])==1-attempt_no
        assert client.post('/api/theory/submit',headers=headers,json=payload).status_code==409
    assert sets[0]!=sets[1]
    stats=result['progress']
    assert sum(r['mistakes'] for r in stats['categories'].values())==1
    assert stats['categories'][stats['weakest_category']]['mistakes']==1
    assert stats['attempts']==2 and 0<stats['probability']<100
    assert client.get('/api/readiness/3').json()['theory_score_avg']==95
    from ml_predictor import theory_probability, overall
    assert theory_probability([60,70,80],[70],80)>theory_probability([80,70,60],[70],80)
    assert overall(dict(score=90,evidence=True,mandatory_failure=False),60,85)['score']==84

@pytest.mark.parametrize('role',['student','instructor','admin'])
def test_staff_permissions(client,role):
    headers=auth(client,role+'@school.test')
    bank = '/api/staff/questions'
    standards = '/api/staff/standards'
    students = '/api/staff/students'
    is_admin = role == 'admin'
    can_edit_exam = role == 'instructor'

    bank_response = client.get(bank)
    assert bank_response.status_code == 200
    question = bank_response.json()['questions'][0]
    assert question['explanation'] and question['correct_option'] in 'ABCD'
    assert client.get(standards).status_code == 200
    assert client.get(students).status_code == (403 if role == 'student' else 200)
    assert client.get('/student-exam-details').status_code == (403 if role == 'student' else 200)
    exam = dict(license_class='D', exam_date='2026-12-10', theory_status='Passed',
               practical_status='Scheduled', remarks='Check mirrors', instructor_id=2)
    assert client.put(students+'/3', headers=headers, json=exam).status_code == (200 if can_edit_exam else 403)
    if can_edit_exam:
        saved = next(row for row in client.get(students).json()['students'] if row['id'] == 3)
        assert saved['remarks'] == exam['remarks'] and saved['instructor_id'] == 2

    settings = client.get(standards).json()
    settings['weights'] = {d['id']:d['points'] for d in settings['demerits']}
    settings.update(target_angle=32, hold_seconds=.25, quiz_count=8, booking_gate=88)
    write = client.put(standards, headers=headers, json=settings)
    assert write.status_code == (200 if is_admin else 403)
    assert client.get(standards).json()['target_angle'] == (32 if is_admin else 40)

    created = client.post(bank, headers=headers, json=question)
    assert created.status_code == (201 if is_admin else 403)
    qid = created.json()['id'] if is_admin else question['id']
    address = f'{bank}/{qid}'
    question.update(is_active=False, explanation='Edited explanation')
    edited = client.put(address, headers=headers, json=question)
    assert edited.status_code == (200 if is_admin else 403)
    if is_admin:
        assert edited.json()['is_active'] is False
    assert client.delete(address, headers=headers).status_code == (200 if is_admin else 403)
    remaining = client.get(bank).json()['questions']
    assert len(remaining) == 24
    assert remaining[0]['explanation'] != 'Edited explanation'

@pytest.mark.parametrize('role',['student','instructor','admin'])
def test_workspace_pages(client, role):
    auth(client,role+'@school.test')
    help_page = client.get('/help')
    assert help_page.status_code == 200 and f'{role.title()} guide' in help_page.text
    nav = help_page.text.split('<nav class="workspace-nav"',1)[1].split('</nav>',1)[0]
    routes = ['/checklist','/blindspot-session','/readiness-prediction','/exam-bookings','/history',
              '/assessment-standards','/question-bank']
    if role == 'student':
        routes.insert(0,'/theory')
        assert '/student-exam-details' not in nav
    else:
        routes += ['/student-exam-details', '/admin' if role == 'admin' else '/instructor/rookies']
    routes.insert(0,'/overview')
    routes += ['/profile','/help','/developer-log']
    import re
    assert re.findall(r'href="([^"]+)"', nav) == routes
    assert nav.count('<svg ') == len(routes)
    assert nav.count('aria-current="page"') == 1
    for path in ['/assessment-standards','/question-bank']:
        html = client.get(path).text
        assert ('Read-only reference' in html) == (role != 'admin')
        assert ('id="staff-panel"' in html) == (role == 'admin')
    if role == 'admin':
        html = client.get('/student-exam-details').text
        assert 'Read-only oversight' in html and 'id="staff-panel"' not in html
    log = client.get('/developer-log').text
    assert log.index('v1.4') < log.index('v1.3') < log.index('v1.2') < log.index('v1.1')

def test_demo_accounts_and_idempotence(client):
    from manage import seed_defaults
    from models import TheoryQuestion
    from sqlalchemy import func
    with SessionLocal() as db:
        seed_defaults(db);db.commit()
        assert db.scalar(select(func.count()).select_from(TheoryQuestion))==24
        for role in ('admin','instructor','student'):
            account=db.scalar(select(User).where(User.email==role+'@jpj.local'))
            assert account.role==role and passwords.verify(role.title()+'123!',account.password_hash)

def test_original_sqlite_upgrade_preserves_evidence(tmp_path):
    from migration import migrate
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateTable
    legacy = create_engine('sqlite:///'+str(tmp_path/'old.db'))
    with legacy.begin() as db:
        for model in (User, Checklist, DrivingSession, CheckEvent, DemeritType, Demerit):
            ddl = str(CreateTable(model.__table__).compile(legacy))
            if model is DrivingSession:
                ddl = ddl.replace('target_angle >= 30','target_angle >= 40').replace('hold_seconds >= 0.2','hold_seconds >= 0.5')
            if model is Demerit:
                ddl = '\n'.join(line for line in ddl.splitlines() if 'points_at_entry' not in line)
            db.exec_driver_sql(ddl)
        db.exec_driver_sql("INSERT INTO users VALUES (1,'a@b.test','Student','hash','student','A','DA',1,1,CURRENT_TIMESTAMP)")
        db.exec_driver_sql("INSERT INTO checklists VALUES (1,1,1,'DA',1,1,1,1,CURRENT_TIMESTAMP)")
        db.exec_driver_sql("INSERT INTO driving_sessions VALUES (1,1,1,NULL,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,1,45,0.5)")
        db.exec_driver_sql("INSERT INTO check_events VALUES (1,1,'Left turn',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'violation',22,'photo.jpg')")
        db.exec_driver_sql("INSERT INTO demerit_types VALUES (1,'Signal timing',5,0)")
        db.exec_driver_sql("INSERT INTO demerits VALUES (1,1,1,1,CURRENT_TIMESTAMP)")
    migrate(legacy)
    migrate(legacy)
    with legacy.begin() as db:
        assert db.exec_driver_sql('SELECT snapshot_file FROM check_events JOIN driving_sessions ON driving_sessions.id=check_events.session_id').scalar()=='photo.jpg'
        assert db.exec_driver_sql('SELECT points_at_entry FROM demerits').scalar()==5
        db.exec_driver_sql('UPDATE driving_sessions SET target_angle=30,hold_seconds=0.2')
        assert db.exec_driver_sql('PRAGMA foreign_key_check').all()==[]

def saved_session(db, instructor=None, checked=True):
    checklist=Checklist(student_id=3,verified_by=instructor or 3,transmission='DA',mirrors=True,posture=True,seatbelt=True,handbrake=True)
    db.add(checklist);db.flush()
    session=DrivingSession(student_id=3,checklist_id=checklist.id,instructor_id=instructor,
                           started_at=now()-timedelta(minutes=300),ended_at=now())
    db.add(session);db.flush()
    if checked:
        db.add(CheckEvent(session_id=session.id,maneuver='Lane change',deadline=now(),outcome='pass',completed_at=now(),max_delta=45))
    db.commit()
    return session

def test_probability_units():
    from ml_predictor import probability_percent, theory_probability
    assert probability_percent(.17)==17.
    assert probability_percent(.0017)==.17
    assert theory_probability([80],[80],80)==50
    assert theory_probability([],[],80) is None

def test_provisional_vs_supervised_check_gate(client):
    from models import TheoryAttempt
    with SessionLocal() as db:
        db.add(TheoryAttempt(student_id=3,total_questions=10,correct_count=8,score_percent=80,predicted_pass_prob=50))
        db.commit()
        r=readiness(db,3)
        assert r['provisional_score']==16 and not r['eligible']
        saved_session(db)
        saved_session(db,2,checked=False)
        r=readiness(db,3)
        assert r['provisional_score']==96 and r['score']==0 and not r['eligible']
    headers=auth(client,'student@school.test')
    assert client.post('/api/bookings',headers=headers,json={'preferred_date':'2099-02-01'}).status_code==403

def test_booking_review_visibility_and_receipt(client):
    with SessionLocal() as db:
        session=saved_session(db,2)
        sid=session.id
    headers=auth(client,'student@school.test')
    assert client.post('/api/bookings',headers=headers,json={'preferred_date':'2000-01-01'}).status_code==400
    result=client.post('/api/bookings',headers=headers,json={'preferred_date':'2099-02-02'})
    assert result.status_code==200,result.text
    item=result.json();bid=item['id'];receipt='/booking-receipt/'+str(bid);decision='/api/bookings/'+str(bid)
    assert item['receipt_code'].startswith('JPJ-MOCK-') and item['readiness_score']>=80
    assert 'Pending approval' in client.get(receipt).text
    report=client.get('/report/'+str(sid)).text
    for expected in ['MYT','Max Delta Yaw','object-fit: contain','AUDIT-','>PASS<']:
        assert expected in report
    assert 'Max Δ yaw' not in report and 'Max A yaw' not in report
    update={'status':'approved','scheduled_date':'2099-02-03','reviewer_notes':'Confirmed by school'}
    assert client.patch(decision,headers=headers,json=update).status_code==403
    auth(client,'other@school.test')
    assert client.get(receipt).status_code==403
    assert client.get('/api/bookings').json()==[]
    headers=auth(client,'instructor@school.test')
    assert client.get(receipt).status_code==403
    assert client.post('/api/rookies/3/claim',headers=headers).status_code==200
    assert client.get('/api/bookings').json()[0]['id']==bid
    assert client.get(receipt).status_code==200
    for status in ['approved','rejected']:
        assert client.patch(decision,headers=headers,json={'status':status}).status_code==403
    headers=auth(client,'admin@school.test')
    assert client.patch(decision,headers=headers,json={'status':'approved'}).status_code==400
    assert client.patch(decision,headers=headers,json=update).status_code==200
    auth(client,'student@school.test')
    rendered=client.get(receipt).text
    for expected in ['Approved','2099-02-03','Confirmed by school','FYP Training Sandbox Receipt','MYT','RM 0.00',item['receipt_code']]:
        assert expected in rendered

def test_legacy_booking_migration(tmp_path):
    from sqlalchemy import create_engine
    from migration import migrate
    engine=create_engine('sqlite:///'+str(tmp_path/'legacy.db'))
    with engine.begin() as db:
        db.exec_driver_sql('CREATE TABLE exam_bookings(id INTEGER PRIMARY KEY, student_id INTEGER, requested_at DATETIME, status TEXT, reviewed_by INTEGER, reviewed_at DATETIME)')
        db.exec_driver_sql("INSERT INTO exam_bookings VALUES (3,1,'2025-12-31 18:00:00','approved',2,'2026-01-01 10:00:00')")
    for _ in range(2):
        migrate(engine)
    with engine.connect() as db:
        row=db.exec_driver_sql('SELECT * FROM exam_bookings').mappings().one()
        assert row['receipt_code']=='JPJ-MOCK-2026-0003' and row['status']=='approved'
        assert row['readiness_score'] is None and row['reviewed_by']==2


def test_csv_current_roster_and_session_audit(client):
    import csv
    import io
    from models import Demerit, DemeritType

    def rows(path):
        response = client.get('/api/export/' + path + '.csv')
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/csv') and 'attachment' in response.headers['content-disposition']
        reader = csv.DictReader(io.StringIO(response.content.decode('utf-8-sig')))
        return reader.fieldnames, list(reader)

    with SessionLocal.begin() as db:
        db.get(User, 3).name = '=Example'
    with SessionLocal() as db:
        own = saved_session(db, instructor=2)
        independent = saved_session(db)
        # The same instructor supervised this other learner before a roster change.
        previous = saved_session(db, instructor=2)
        previous.student_id = 4
        db.get(Checklist, previous.checklist_id).student_id = 4
        kind = db.scalar(select(DemeritType).where(DemeritType.label == 'Stop-line'))
        db.add(Demerit(type_id=kind.id, session_id=own.id, recorded_by=2, points_at_entry=9))
        db.add(Pairing(student_id=3, instructor_id=2))
        db.get(User,3).license_class = 'D'  # Changed after the Class DA sessions.
        db.commit()

    auth(client, 'student@school.test')
    for path in ('learners', 'sessions'):
        assert client.get('/api/export/' + path + '.csv').status_code == 403
    assert '/api/export/sessions.csv' not in client.get('/history').text
    auth(client, 'instructor@school.test')
    assert '/api/export/sessions.csv' in client.get('/history').text
    assert '/api/export/learners.csv' in client.get('/student-exam-details').text
    headers, learners = rows('learners')
    assert headers == ['learner_id','student_id','name','license_class','completed_sessions','blindspot_compliance_percent',
                       'average_instructor_demerits','theory_average_percent','overall_readiness_percent','booking_status']
    assert len(learners) == 1 and learners[0]['learner_id'] == '3' and learners[0]['name'] == "'=Example"
    assert learners[0]['completed_sessions'] == '2' and learners[0]['theory_average_percent'] == ''
    assert float(learners[0]['average_instructor_demerits']) == 9 and float(learners[0]['blindspot_compliance_percent']) == 100
    headers, sessions = rows('sessions')
    assert headers == ['session_id','learner_id','student_id','name','license_class','started_at_myt','ended_at_myt',
                       'supervised','passes','violations','max_delta_yaw_degrees','demerit_points','assessment_outcome']
    assert {int(s['session_id']) for s in sessions} == {own.id, independent.id}
    assert learners[0]['license_class'] == 'D' and {s['license_class'] for s in sessions} == {'DA'}
    assert {s['supervised'] for s in sessions} == {'True','False'} and all(s['name'] == "'=Example" for s in sessions)
    assert all('MYT' in s['started_at_myt'] and 'MYT' in s['ended_at_myt'] for s in sessions)
    assert all((s['assessment_outcome'],s['passes'],s['violations']) == ('pass','1','0') and float(s['max_delta_yaw_degrees']) == 45 for s in sessions)
    with SessionLocal.begin() as db:
        db.delete(db.get(Pairing, 3))
    assert rows('learners')[1] == rows('sessions')[1] == []
    auth(client, 'admin@school.test')
    assert {'3','4'} <= {r['learner_id'] for r in rows('learners')[1]}
    assert {int(s['session_id']) for s in rows('sessions')[1]} == {own.id, independent.id, previous.id}


def test_optional_registration_and_immediate_unassigned_roster(client):
    headers = {'X-CSRF-Token':client.get('/api/auth/csrf').json()['csrf']}
    base = dict(name=' New Learner ', email='new@school.test', password='ValidPassword123!', license_class='D')
    for changes, field in [({'password':'Short'},'password'), ({'name':'  '},'name'), ({'email':'bad'},'email'),
                           ({'student_id':'x'},'student_id'), ({'license_class':'E'},'license_class')]:
        result = client.post('/api/register',headers=headers,json={**base, **changes})
        assert result.status_code == 422 and field in {e['loc'][-1] for e in result.json()['detail']}
    for missing in ('name','email','password'):
        result = client.post('/api/register',headers=headers,json={k:v for k,v in base.items() if k != missing})
        assert result.status_code == 422
    created = client.post('/api/register', headers=headers, json=base)
    assert created.status_code == 201
    assert (created.json()['name'], created.json()['student_id'], created.json()['license_class']) == ('New Learner',None,'D')
    for key, email, identifier in [('email','NEW@school.test','optional'), ('student_id','another@school.test','student')]:
        conflict = client.post('/api/register',headers=headers,json={**base,'email':email,'student_id':identifier})
        assert conflict.status_code == 409 and conflict.json()['detail']['field'] == key
    with_id = client.post('/api/register',headers=headers,json={**base,'email':'with@school.test','student_id':'  ID-77  ','license_class':'DA'})
    blank = client.post('/api/register',headers=headers,json={**base,'email':'blank@school.test','student_id':'   '})
    assert with_id.json()['student_id'] == 'ID-77' and blank.json()['student_id'] is None
    auth(client, 'instructor@school.test')
    unassigned = {row['id'] for row in client.get('/api/rookies').json()}
    assert {created.json()['id'],with_id.json()['id'],blank.json()['id']} <= unassigned


def test_probability_across_attempt_api_and_rendered_overview(client):
    from models import TheoryAttempt, TheoryQuestion
    headers = auth(client, 'student@school.test')
    assert client.get('/api/theory/progress').json()['probability'] is None
    assert 'Awaiting first mock' in client.get('/overview').text
    ticket = client.post('/api/theory/start',headers=headers).json()
    with SessionLocal() as db:
        correct = {q['id']:db.get(TheoryQuestion,q['id']).correct_option for q in ticket['questions']}
    result = client.post('/api/theory/submit',headers=headers,json={'token':ticket['token'],'answers':correct})
    probability = result.json()['progress']['probability']
    assert probability == 88.08  # 100% on each observed category, school pass mark 80.
    assert client.get('/api/theory/progress').json()['probability'] == probability
    score = client.get('/api/readiness/3').json()
    assert score['theory_pass_estimate'] == score['theory_probability'] == result.json()['predicted_pass_prob'] == probability
    with SessionLocal() as db:
        assert db.scalar(select(TheoryAttempt.predicted_pass_prob).where(TheoryAttempt.student_id==3)) == probability
    assert '<p>Theory pass estimate</p><strong>88.1%</strong>' in client.get('/overview').text


def run_manage(command, database):
    import subprocess
    return subprocess.run([sys.executable,'manage.py',command], cwd=Path(__file__).resolve().parents[1],
                          env={**os.environ,'DATABASE_URL':'sqlite:///'+str(database),'JPJ_DEMO_ACCOUNTS':'1'},
                          capture_output=True, text=True, check=True).stdout


def test_showcase_cli_is_idempotent_and_preserves_records(tmp_path):
    import sqlite3
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import ExamBooking, TheoryAttempt
    path = tmp_path / 'school.db'
    test_engine = create_engine('sqlite:///'+str(path))
    Base.metadata.create_all(test_engine)
    with Session(test_engine) as db:
        db.add(User(email='student@jpj.local',name='Existing learner',password_hash='untouched',role='student',license_class='D'))
        db.commit()
    first = run_manage('seed-showcase',path)
    with sqlite3.connect(path) as source:
        original = list(source.iterdump())
    assert 'Created Ready Candidate' in first
    assert run_manage('seed-showcase',path).count('Existing account skipped') == 2
    with sqlite3.connect(path) as source:
        assert list(source.iterdump()) == original
    with Session(test_engine) as db:
        existing = db.get(User,1)
        assert (existing.name,existing.password_hash,existing.license_class) == ('Existing learner','untouched','D')
        for key, checks, scores in [('ready',[66,80,92,100],[80,90]),('risk',[33,50],[40])]:
            student = db.scalar(select(User).where(User.email==key+'.student@jpj.local'))
            assert student.license_class == ('DA' if key=='ready' else 'D') and passwords.verify('Student123!',student.password_hash)
            assert db.get(User,db.get(Pairing,student.id).instructor_id).email == 'instructor@jpj.local'
            result = readiness(db, student.id)
            assert [r['compliance'] for r in result['trend']] == checks
            assert list(db.scalars(select(TheoryAttempt.score_percent).where(TheoryAttempt.student_id==student.id).order_by(TheoryAttempt.created_at))) == scores
            booking = db.scalar(select(ExamBooking).where(ExamBooking.student_id==student.id))
            if key == 'ready':
                assert result['eligible'] and result['score'] >= 85
                assert booking.status == 'approved' and booking.receipt_code.startswith('JPJ-MOCK-') and booking.readiness_score == result['score']
            else:
                assert not result['eligible'] and result['score'] < 50 and booking is None and result['metrics']['avg_instructor_demerit_score'] > 0
    test_engine.dispose()


def test_eval_model_cli_reports_fitted_pipeline(tmp_path):
    from sklearn.metrics import confusion_matrix
    from ml_predictor import predictor, synthetic_examples, VALIDATION_SEED, TRAINING_SEED
    path = tmp_path / 'unused.db'
    report = run_manage('eval-model', path)
    assert not path.exists() and VALIDATION_SEED != TRAINING_SEED
    features, labels = synthetic_examples(VALIDATION_SEED,10000)
    tn, fp, fn, tp = confusion_matrix(labels,predictor.pipeline.predict(features)).ravel()
    for text in ['| Accuracy |','| Precision (ready) |','| Recall (ready) |','| F1-score (ready) |',
                 'Class imbalance', 'synthetic', f'| Unready | {tn} | {fp} |', f'| Ready | {fn} | {tp} |',
                 f'| Intercept | {predictor.coefficients()[1]:.6f} |']:
        assert text in report


def test_backup_copies_wal_and_snapshots_twice(tmp_path):
    import sqlite3
    from scripts.windows_tools import backup
    snapshots = tmp_path / 'static' / 'snapshots'
    snapshots.mkdir(parents=True)
    (snapshots/'example.jpg').write_bytes(b'example evidence')
    with pytest.raises(FileNotFoundError):
        backup(tmp_path)
    with sqlite3.connect(tmp_path/'jpj.db') as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE checks(id INTEGER)')
        db.execute('INSERT INTO checks VALUES (7)')
        db.commit()
        first, second = backup(tmp_path), backup(tmp_path)
        assert first != second
        for folder in [first,second]:
            with sqlite3.connect(folder/'jpj.db') as saved:
                assert saved.execute('SELECT * FROM checks').fetchone() == (7,)
            assert (folder/'static'/'snapshots'/'example.jpg').read_bytes() == b'example evidence'


def test_history_outcomes_agree_with_printable_report(client):
    from training_records import summary
    auth(client,'student@school.test')
    with SessionLocal() as db:
        session = saved_session(db, 2, checked=False)
        def outcome(expected):
            assert summary(db,session)['assessment_outcome'] == expected
            report = client.get('/report/'+str(session.id)).text
            assert ('>PASS<' in report) == (expected == 'pass')
            assert ('>FAIL<' in report) == (expected == 'fail')
        outcome('unassessed')
        session.ended_at = None
        db.commit()
        outcome('in_progress')
        session.ended_at = now()
        mandatory = db.scalar(select(DemeritType).where(DemeritType.mandatory.is_(True)))
        db.add(Demerit(type_id=mandatory.id,session_id=session.id,recorded_by=2))
        db.commit()
        outcome('fail')
