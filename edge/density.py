@"
import cv2
import json
import time
import requests
from ultralytics import YOLO

# --- CONFIGURATION ---
BACKEND_URL = "http://localhost:8000"
LOGIN_EMAIL = "admin@example.com"      # from your .env
LOGIN_PASSWORD = "Admin123!"            # from your .env

# --- LOGIN TO GET ACCESS TOKEN ---
print("Logging in to backend...")
login_resp = requests.post(f"{BACKEND_URL}/api/v1/auth/login", json={
    "email": LOGIN_EMAIL,
    "password": LOGIN_PASSWORD
})
if login_resp.status_code != 200:
    print(f"Login failed: {login_resp.text}")
    exit()
token = login_resp.json().get("access_token")
if not token:
    print("No token in response")
    exit()
headers = {"Authorization": f"Bearer {token}"}
print("✅ Logged in.")

# --- LOAD YOLO ---
print("Loading YOLO...")
model = YOLO("yolov8n.pt")

# --- OPEN WEBCAM ---
print("Opening webcam...")
cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
if not cap.isOpened():
    cap = cv2.VideoCapture(1, cv2.CAP_DSHOW)
if not cap.isOpened():
    print("ERROR: No webcam found")
    exit()
print("✅ Webcam opened.")

# --- MAIN LOOP ---
print("✅ Running. Press 'q' to quit.")
while True:
    ret, frame = cap.read()
    if not ret:
        continue

    try:
        results = model(frame, classes=[0])
        count = len(results[0].boxes)
    except StopIteration:
        continue  # skip frame on torch error

    # Draw boxes
    for box in results[0].boxes.xyxy:
        x1,y1,x2,y2 = map(int, box[:4])
        cv2.rectangle(frame,(x1,y1),(x2,y2),(0,255,0),2)
    cv2.putText(frame, f"People: {count}", (10,30),
                cv2.FONT_HERSHEY_SIMPLEX,1,(0,255,0),2)
    cv2.imshow("NETRA Density", frame)

    # Send density to backend via REST
    payload = {
        "zone_id": "1",
        "persons": count,
        "density": count / 10.0,
        "timestamp": time.time()
    }
    try:
        # Try common endpoints – adjust if needed
        url = f"{BACKEND_URL}/api/v1/zones/1/metrics"
        resp = requests.post(url, json=payload, headers=headers)
        if resp.status_code not in (200, 201):
            # If that fails, try another likely endpoint
            url = f"{BACKEND_URL}/api/v1/metrics"
            resp = requests.post(url, json=payload, headers=headers)
    except Exception as e:
        print(f"POST error: {e}")

    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()
print("Stopped.")
"@ | Out-File -FilePath density_rest.py -Encoding utf8