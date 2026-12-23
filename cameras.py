import platform
import time
import cv2

DIAGNOSTIC = ('No usable camera frames. Check the lens cover, Windows Settings → Privacy & security → Camera '
              'and “Let desktop apps access your camera”. Close Teams or other camera apps, then scan or select another camera.')

def open_camera(index, cancelled=lambda: False):
    backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY] if platform.system() == 'Windows' else [cv2.CAP_ANY]
    for backend in backends:
        for width, height in [(1920, 1080), (640, 480)]:
            if cancelled():
                return None
            cap = cv2.VideoCapture()
            accepted = False
            try:
                if not cap.open(index, backend):
                    continue
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                for _ in range(10):
                    if cancelled():
                        return None
                    ok, frame = cap.read()
                    if ok and usable(frame):
                        accepted = True
                        return cap
                    time.sleep(.03)
            except cv2.error:
                continue
            finally:
                if not accepted:
                    cap.release()
    return None

def usable(frame):
    return frame is not None and frame.size > 0 and float(frame.mean()) > 1.5

def scan():
    devices = []
    for index in range(5):
        cap = open_camera(index)
        if cap is not None:
            devices.append(dict(index=index, label=f'Camera {index} · {cap.getBackendName()}'))
            cap.release()
    return devices
