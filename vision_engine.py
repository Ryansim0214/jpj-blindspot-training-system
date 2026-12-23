"""Single camera owner; raw frames never enter the HTTP request thread."""
import os
from cameras import open_camera, usable, DIAGNOSTIC
import threading
import time
from pathlib import Path
from datetime import timedelta
import cv2
import mediapipe as mp
import numpy as np
from database import SessionLocal
from models import DrivingSession, CheckEvent, now

SNAPSHOT_DIR = Path(__file__).parent / 'static' / 'snapshots'
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)

class HoldTracker:
    def __init__(self):
        self.active = False
        self.elapsed = 0.
        self.last_valid = None
        self.previous_valid = False

    def update(self, timestamp, valid, delta, threshold, required, margin=8.):
        gap = timestamp - self.last_valid if self.last_valid is not None else 0.
        if gap > .35 or (valid and delta < threshold - margin):
            self.active = False
            self.elapsed = 0.
        if valid:
            if self.active and self.previous_valid and gap <= .25:
                self.elapsed += gap
            if delta >= threshold:
                self.active = True
            self.last_valid = timestamp
        self.previous_valid = valid
        return self.elapsed, bool(valid and self.active and self.elapsed >= required)

class VisionEngine:
    # Generic face in millimetres, image coordinate convention (y down).
    LANDMARK_IDS = [1, 152, 33, 263, 61, 291]
    MODEL = np.array([(0, 0, 0), (0, 330, -65), (-225, -170, -135),
                      (225, -170, -135), (-150, 150, -125), (150, 150, -125)], dtype=np.float64)
    def __init__(self):
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.session_id = None
        self.student_id = None
        self.event_id = None
        self.deadline = None
        self.baseline = None
        self.calibrating = False
        self.samples = []
        self.threshold, self.required, self.margin = 40., .4, 8.
        self.camera_index = int(os.getenv("CAMERA_INDEX", "0"))
        self.stabilized_yaw = self.displayed_yaw = None
        self.tracker = HoldTracker()
        self.jpeg = None
        self.last_frame = None
        self.last_frame_at = None
        self.status = {'state': 'idle', 'face': False, 'calibration_frames': 0, 'message': 'Camera not started', 'sequence': 0}

    def stabilize(self, raw_yaw):
        if self.stabilized_yaw is None:
            self.stabilized_yaw = self.displayed_yaw = raw_yaw
        delta = abs(raw_yaw - self.stabilized_yaw)
        alpha = .40 if delta > 10. else .05
        self.stabilized_yaw = alpha * raw_yaw + (1. - alpha) * self.stabilized_yaw
        if abs(self.stabilized_yaw - self.displayed_yaw) > 1.5:
            self.displayed_yaw = self.stabilized_yaw
        return 0 if -3 <= self.displayed_yaw <= 3 else round(self.displayed_yaw)

    @staticmethod
    def pose(landmarks, width, height):
        points = np.array([(landmarks[i].x * width, landmarks[i].y * height) for i in VisionEngine.LANDMARK_IDS], dtype=np.float64)
        camera = np.array([[width, 0, width / 2], [0, width, height / 2], [0, 0, 1]], dtype=np.float64)
        success, rotation, translation = cv2.solvePnP(VisionEngine.MODEL, points, camera, np.zeros((4, 1)), flags=cv2.SOLVEPNP_ITERATIVE)
        if not success:
            return None
        matrix, _ = cv2.Rodrigues(rotation)
        pitch, yaw, roll = cv2.RQDecomp3x3(matrix)[0]
        if not np.isfinite([pitch, yaw, roll]).all():
            return None
        projected, _ = cv2.projectPoints(VisionEngine.MODEL, rotation, translation, camera, np.zeros((4, 1)))
        if np.mean(np.linalg.norm(projected.reshape(-1, 2) - points, axis=1)) > width * .08:
            return None
        return float(pitch), float(yaw), float(roll)

    def start(self, session):
        with self.lock:
            if self.session_id is not None:
                raise ValueError('A camera session is already active')
            self.session_id, self.student_id = session.id, session.student_id
            self.baseline = None
            self.samples, self.calibrating = [], False
            self.stabilized_yaw = self.displayed_yaw = None
            self.threshold, self.required = session.target_angle, session.hold_seconds
            self.event_id = self.deadline = None
            self.jpeg = self.last_frame = None
            self.status = dict(state='starting', face=False, calibration_frames=0, message='Opening USB camera', sequence=0, yaw_base=None, current_yaw=None, delta_yaw=0., hold_duration=0.)
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def calibrate(self):
        with self.lock:
            if self.event_id:
                raise ValueError('Finish the active check window first')
            if not self.status.get('face'):
                raise ValueError('A visible tracked face is required')
            self.samples, self.calibrating, self.baseline = [], True, None
            self.status.update(state='calibrating', calibration_frames=0, yaw_base=None)
            with SessionLocal() as db:
                session = db.get(DrivingSession, self.session_id)
                session.yaw_base = None
                db.commit()

    def _calibration_sample(self, yaw):
        self.samples.append(yaw)
        self.status['calibration_frames'] = len(self.samples)
        if len(self.samples) != 30:
            return
        if np.std(self.samples) > 3.:
            self.samples = []
            self.status.update(calibration_frames=0, message='Keep your head still; calibration restarted')
            return
        self.baseline = float(np.mean(self.samples))
        self.calibrating = False
        self.status.update(yaw_base=self.baseline, state='ready', message='Baseline calibrated')
        with SessionLocal() as db:
            session = db.get(DrivingSession, self.session_id)
            session.yaw_base = self.baseline
            db.commit()

    def trigger(self, event):
        with self.lock:
            if self.baseline is None or self.calibrating:
                raise ValueError('Calibrate 30 frames before triggering checks')
            if self.event_id:
                raise ValueError('A check window is already active')
            self.event_id, self.deadline = event.id, event.deadline
            self.tracker = HoldTracker()
            self.max_delta = 0.
            self.status.update(state='checking', event_id=event.id, hold_duration=0., message='Check window open')

    def finish_event(self, passed=False, reason='Check window expired'):
        if not self.event_id:
            return
        with SessionLocal() as db:
            event = db.get(CheckEvent, self.event_id)
            event.outcome = 'pass' if passed else 'violation'
            event.completed_at, event.max_delta = now(), self.max_delta
            if not passed:
                # A camera failure still records a violation, with an explicit unavailable-frame image.
                frame = self.last_frame.copy() if self.last_frame is not None else np.zeros((480, 854, 3), np.uint8)
                age = time.monotonic() - self.last_frame_at if self.last_frame_at else None
                lines = [f'UTC {now().isoformat(timespec="seconds")} | Student {self.student_id}',
                         f'Current delta {self.status.get("delta_yaw", 0.):.1f} deg | Max {self.max_delta:.1f} deg | {reason}',
                         f'Frame age: {age:.2f}s' if age is not None else 'CAMERA FRAME UNAVAILABLE']
                for index, line in enumerate(lines):
                    cv2.putText(frame, line, (15, 28 + index * 28), cv2.FONT_HERSHEY_SIMPLEX, .9, (0, 0, 255), 2)
                filename = f's{self.session_id}_e{event.id}.jpg'
                if not cv2.imwrite(str(SNAPSHOT_DIR / filename), frame):
                    raise RuntimeError('Unable to persist violation snapshot')
                event.snapshot_file = filename
            db.commit()
            self.status.update(state='compliant' if passed else 'violation', message='OK / COMPLIANT' if passed else f'VIOLATION: BLIND-SPOT MISSED — {reason}', outcome=event.outcome, last_event_id=event.id, sequence=self.status['sequence'] + 1)
        self.event_id = self.deadline = None
        self.status['event_id'] = None

    def stop(self):
        self.stop_event.set()
        thread = self.thread
        if thread:
            thread.join(timeout=5)
        with self.lock:
            if thread and thread.is_alive():
                raise ValueError('Camera driver is still shutting down; retry shortly')
            self.finish_event(False, 'Session ended before check completion')
            self.session_id = None
            self.status['state'] = 'idle'

    def _run(self):
        capture = None
        try:
            capture = open_camera(self.camera_index, self.stop_event.is_set)
            if capture is None:
                raise ValueError(DIAGNOSTIC)
            with mp.solutions.face_mesh.FaceMesh(static_image_mode=False, max_num_faces=1, refine_landmarks=False, min_detection_confidence=.6, min_tracking_confidence=.6) as mesh:
                while not self.stop_event.is_set():
                    tick = time.monotonic()
                    ok, frame = capture.read()
                    ok = ok and usable(frame)
                    pose = None
                    if ok:
                        # Process at 960 px; all reported angles remain independent of resize.
                        frame = cv2.resize(frame, (960, round(960 * frame.shape[0] / frame.shape[1])))
                        result = mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                        if result.multi_face_landmarks:
                            pose = self.pose(result.multi_face_landmarks[0].landmark, frame.shape[1], frame.shape[0])
                    with self.lock:
                        self.status.update(face=pose is not None, camera_index=self.camera_index, target_angle=self.threshold, hold_seconds=self.required)
                        if self.status['state'] == 'starting' and ok:
                            self.status.update(state='uncalibrated', message='Camera ready. Look straight ahead and calibrate.')
                        if ok:
                            self.last_frame, self.last_frame_at = frame.copy(), tick
                        if pose:
                            pitch, yaw, roll = pose
                            self.status.update(pitch=round(pitch), current_yaw=self.stabilize(yaw), roll=round(roll))
                            if self.calibrating:
                                self._calibration_sample(yaw)
                        else:
                            if self.calibrating:
                                self.samples = []
                                self.status['calibration_frames'] = 0
                            self.status.update(current_yaw=None, hold_duration=0.)
                            if self.status['state'] not in ('compliant', 'violation'):
                                self.status['message'] = 'Face not tracked' if ok else DIAGNOSTIC
                        delta = abs(self.stabilized_yaw - self.baseline) if pose and self.baseline is not None else 0.
                        self.status['delta_yaw'] = delta
                        if self.event_id:
                            self.max_delta = max(self.max_delta, delta)
                            duration, passed = self.tracker.update(tick, pose is not None, delta, self.threshold, self.required, self.margin)
                            self.status['hold_duration'] = round(duration, 3)
                            if now() >= self.deadline:
                                self.finish_event(False)
                            elif passed:
                                self.finish_event(True)
                        if ok:
                            color = (40, 190, 80) if self.status['state'] == 'compliant' else ((30, 30, 240) if self.status['state'] == 'violation' else (220, 170, 40))
                            cv2.rectangle(frame, (3, 3), (frame.shape[1]-3, frame.shape[0]-3), color, 6)
                            text = f"Base {round(self.baseline) if self.baseline is not None else '--'} | Yaw {self.status['current_yaw'] if pose else '--'}"
                            cv2.putText(frame, text[:85], (20, 35), cv2.FONT_HERSHEY_SIMPLEX, .9, color, 2)
                            cv2.putText(frame, f"Delta {delta:.0f} / {self.threshold:.0f} deg | Hold {self.status['hold_duration']:.2f}s | {self.status['state'].upper()}", (20, 65), cv2.FONT_HERSHEY_SIMPLEX, .9, color, 2)
                            encoded, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                            if encoded:
                                self.jpeg = data.tobytes()
                    self.stop_event.wait(max(.001, 1 / 30 - (time.monotonic() - tick)))
        except Exception as exc:
            with self.lock:
                self.status.update(state='error', message=f'Vision error: {type(exc).__name__}: {exc}', face=False)
                self.finish_event(False, 'Vision engine failure')
        finally:
            if capture is not None:
                capture.release()

vision = VisionEngine()
