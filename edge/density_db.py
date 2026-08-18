import cv2
import time
import psycopg2
from ultralytics import YOLO

DB_HOST = "localhost"
DB_PORT = 5432
DB_NAME = "netra"
DB_USER = "netra"
DB_PASS = "CHANGEME_db_password"   # Change this if your .env has a different password

conn = psycopg2.connect(
    host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
    user=DB_USER, password=DB_PASS
)
cur = conn.cursor()

model = YOLO("yolov8n.pt")
cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
if not cap.isOpened():
    cap = cv2.VideoCapture(1, cv2.CAP_DSHOW)
if not cap.isOpened():
    print("ERROR: Webcam not found")
    exit()

print("✅ Running. Press 'q' to quit.")

while True:
    ret, frame = cap.read()
    if not ret:
        continue

    try:
        results = model(frame, classes=[0])
        count = len(results[0].boxes)
    except StopIteration:
        continue

    for box in results[0].boxes.xyxy:
        x1, y1, x2, y2 = map(int, box[:4])
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
    cv2.putText(frame, f"People: {count}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
    cv2.imshow("NETRA Density", frame)

    # Insert into all zones (1, 2, 3, 4) so the dashboard will see it
    try:
        zone_ids = [1, 2, 3, 4]
        for zid in zone_ids:
            cur.execute("""
                INSERT INTO zone_metrics (zone_id, head_count, density, flow_in, flow_out)
                VALUES (%s, %s, %s, %s, %s)
            """, (zid, count, count / 10.0, 0, 0))
        conn.commit()
        print(f"Inserted into zones 1-4: head_count={count}, density={count/10.0:.2f}")
    except Exception as e:
        print(f"DB error: {e}")

    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()
cur.close()
conn.close()
print("Stopped.")