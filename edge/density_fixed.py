import cv2
import json
import time
import paho.mqtt.client as mqtt
from ultralytics import YOLO

MQTT_HOST = "localhost"
MQTT_PORT = 1883
MQTT_USER = "netra_edge"
MQTT_PASS = "CHANGEME_mqtt_password"  # Matches your .env
TOPIC = "edge/NETRA-3-DEMO/EDGE-01/zones"

print("Loading YOLO...")
model = YOLO("yolov8n.pt")

print("Opening webcam...")
cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
if not cap.isOpened():
    cap = cv2.VideoCapture(1, cv2.CAP_DSHOW)
if not cap.isOpened():
    print("ERROR: No webcam found")
    exit()

print("Connecting to MQTT...")
client = mqtt.Client()
client.username_pw_set(MQTT_USER, MQTT_PASS)
client.connect(MQTT_HOST, MQTT_PORT, 60)
client.loop_start()
print("✅ Running. Press 'q' to quit.")

while True:
    ret, frame = cap.read()
    if not ret:
        continue

    try:
        results = model(frame, classes=[0])
        count = len(results[0].boxes)
    except StopIteration:
        continue  # Skip this frame if torch throws its internal error

    for box in results[0].boxes.xyxy:
        x1,y1,x2,y2 = map(int, box[:4])
        cv2.rectangle(frame,(x1,y1),(x2,y2),(0,255,0),2)

    cv2.putText(frame, f"People: {count}", (10,30),
                cv2.FONT_HERSHEY_SIMPLEX,1,(0,255,0),2)
    cv2.imshow("NETRA Density", frame)

    payload = {
        "zone_id": "1",
        "persons": count,
        "density": count / 10.0,
        "timestamp": time.time()
    }
    client.publish(TOPIC, json.dumps(payload))

    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()
client.loop_stop()
client.disconnect()
