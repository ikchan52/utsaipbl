import os
import cv2
from fastapi import FastAPI, Request
from ultralytics import YOLO

app = FastAPI()

# Buat folder jika belum ada
os.makedirs("uploads", exist_ok=True)
os.makedirs("results", exist_ok=True)

# Load model YOLO default (class 39 = bottle)
model = YOLO('yolov8n.pt') 

@app.post("/upload")
async def receive_image(request: Request):
    # 1. Terima raw bytes JPEG dari ESP32
    body = await request.body()
    file_path = "uploads/esp32cam_image.jpg"
    
    # Simpan byte langsung jadi file .jpg
    with open(file_path, "wb") as f:
        f.write(body)
    
    print("\n[SERVER] Foto diterima! Memproses dengan AI...")
    
    # 2. Proses AI
    results = model(file_path, conf=0.6)
    detected_item = "Tidak ada"
    highest_conf = 0.0
    result_path = "results/cek_esp32cam_image.jpg"
    
    # 3. Analisis Bounding Box
    for r in results:
        im_array = r.plot()
        cv2.imwrite(result_path, im_array)
        for box in r.boxes:
            cls = int(box.cls[0])
            conf = float(box.conf[0])
            
            # Cek botol (class 39)
            if cls == 39 and conf > highest_conf:
                detected_item = "Botol Plastik"
                highest_conf = conf

    print(f"[AI RESULT] Status: {detected_item}, Confidence: {highest_conf*100:.2f}%")
    
    if detected_item == "Botol Plastik":
        return {"status": "success", "is_bottle": True, "confidence": highest_conf}
    else:
        return {"status": "failed", "is_bottle": False, "confidence": highest_conf}