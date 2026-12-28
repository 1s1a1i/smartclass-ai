"""Classroom camera bridge for SmartClass AI.

Run this on a computer INSIDE the classroom network. The web server cannot reach a classroom
camera directly, so this small program reads frames from the camera and sends them to the
server with the one-time token shown on the camera page ("Generate bridge token").

  python scripts/camera_bridge.py --server http://192.168.1.20:8000 --session 12 \
         --token <TOKEN> --source rtsp://user:pass@192.168.1.50:554/stream1

--source is a webcam index (0, 1, ...) or a stream URL (RTSP, or HTTP MJPEG).
Frames are sent and discarded. Nothing is written to disk.
"""
import argparse
import sys
import time

import cv2
import requests


def open_source(source: str):
    if source.isdigit():
        return cv2.VideoCapture(int(source))
    return cv2.VideoCapture(source)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Send classroom camera frames to SmartClass AI")
    parser.add_argument("--server", required=True, help="base URL of SmartClass AI")
    parser.add_argument("--session", type=int, required=True, help="recognition session id")
    parser.add_argument("--token", required=True, help="bridge token shown once on the camera page")
    parser.add_argument("--source", default="0", help="webcam index or stream URL")
    parser.add_argument("--interval", type=float, default=1.2, help="seconds between frames")
    parser.add_argument("--max-width", type=int, default=640, help="resize frames to this width")
    args = parser.parse_args(argv)

    url = f"{args.server.rstrip('/')}/api/recognition/{args.session}/frame"
    headers = {"X-Bridge-Token": args.token, "Content-Type": "image/jpeg"}
    cap = open_source(args.source)
    print(f"Sending frames from {args.source} to {url}. Press Ctrl+C to stop.")

    try:
        while True:
            if not cap.isOpened():
                print("Camera not available. Retrying in 5 seconds...")
                time.sleep(5)
                cap.release()
                cap = open_source(args.source)
                continue
            ok, frame = cap.read()
            if not ok:
                print("Camera stream disconnected. Reconnecting in 3 seconds...")
                cap.release()
                time.sleep(3)
                cap = open_source(args.source)
                continue
            height, width = frame.shape[:2]
            if width > args.max_width:
                frame = cv2.resize(frame, (args.max_width, int(height * args.max_width / width)))
            ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                continue
            try:
                response = requests.post(url, data=buffer.tobytes(), headers=headers, timeout=20)
            except requests.RequestException as exc:
                print(f"Network problem: {exc}. Retrying...")
                time.sleep(2)
                continue
            if response.status_code == 409:
                print("Recognition is stopped on the server. Exiting.")
                break
            if response.status_code in (401, 403):
                print("The server rejected the token. Generate a new bridge token and restart.")
                break
            if response.ok:
                body = response.json()
                faces = len(body.get("faces", []))
                print(f"frame {body.get('frame_no')}: {faces} face(s); " + "; ".join(body.get("messages", [])))
            else:
                print(f"Server error {response.status_code}. Retrying...")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        cap.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
