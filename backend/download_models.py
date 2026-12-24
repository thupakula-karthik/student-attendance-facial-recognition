"""Download the OpenCV Zoo YuNet and SFace ONNX model files."""
import os
import urllib.request

os.makedirs("models", exist_ok=True)
models = {
    "models/face_detection_yunet_2023mar.onnx": "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "models/face_recognition_sface_2021dec.onnx": "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
}
for path, url in models.items():
    if os.path.exists(path) and os.path.getsize(path) > 100_000:
        print(f"Already present: {path}")
        continue
    print(f"Downloading {path}")
    request = urllib.request.Request(url, headers={"User-Agent": "student-attendance-setup"})
    with urllib.request.urlopen(request, timeout=120) as response, open(path, "wb") as output:
        output.write(response.read())
    if os.path.getsize(path) < 100_000:
        raise RuntimeError(f"Downloaded file appears too small: {path}")
print("YuNet and SFace model files are ready.")
