# Face recognition attendance

## What it does
Faculty start a camera session for a class from the faculty dashboard. Each frame is
checked against the registered face profiles of the students in that section only.
Matches become draft attendance; faculty review everything before it is saved to the
existing attendance tables.

## Privacy rules built in
- Enrollment requires a consent checkbox. Consent time and the admin who recorded it are stored.
- Students can be attendance-marked manually without any face data; the feature is optional.
- Only embeddings (128 numbers per photo) and the enrollment photos are stored, under `UPLOAD_FOLDER/faces/`.
  Photos are served only to admins, the HOD of the department, and faculty who teach that section.
- No video is stored. Frames are processed in memory and discarded.
- Matching uses only the enrolled students of the current section, never the wider database.
- A face that is not detected never marks a student absent. Only faculty set absent.
- Deleting a profile removes its embeddings and photos.

## Matching thresholds (Admin > Settings)
| Key | Default | Meaning |
| --- | --- | --- |
| `ai_auto_distance` | 0.45 | Euclidean distance at or below which a match is auto-added as present |
| `ai_verify_distance` | 0.55 | Distance at or below which a match is sent to verification |
| `ai_margin` | 0.04 | Required gap between the best and second-best student |
| `ai_min_face_px` | 60 | Smallest face (pixels) that is analysed |
| `ai_blur_threshold` | 40 | Laplacian variance below which a frame asks for a rescan |
| `ai_min_brightness` | 45 | Mean brightness below which the frame is treated as low light |
| `ai_min_enroll_images` | 3 | Accepted enrollment photos required |
| `ai_reenroll_days` | 365 | Profiles older than this are marked Re-enrollment Required |

**These defaults are not calibrated.** They follow common dlib/face_recognition practice
(same person is usually below 0.6). Before relying on them, run a test with consented
volunteers in the actual classroom lighting, record false matches and missed matches,
and adjust the thresholds. No accuracy figures are claimed for this release.

## Statuses
- Registered: usable for matching.
- Pending: enrolled photos are not yet accepted (too few good photos).
- Re-enrollment Required: model changed or profile too old. Not used for matching until re-enrolled.

## Camera sources
- Browser webcam, USB camera or phone (via getUserMedia): the faculty page sends frames directly.
- IP / RTSP cameras: run `scripts/camera_bridge.py` on a machine in the classroom.
  Generate a bridge token on the camera page (shown once), then:
  `python scripts/camera_bridge.py --server http://<server>:5000 --session <id> --token <token> --source rtsp://user:pass@cam/stream`

## Database
New tables: `face_profiles`, `face_embeddings`, `recognition_sessions`,
`recognition_results`, `manual_verifications`. `attendance_records` gained `marked_by`
and `confidence`. Migration: `ac88ce496c75`.

## Tests
- `tests/test_face_matching.py`: classification, thresholds, real dlib and OpenCV checks.
- `tests/test_camera.py`: enrollment, camera workflow, verification, duplicate prevention,
  blocked submission with unresolved items, and the full session workflow. These inject fixed
  encodings; they do not measure real recognition accuracy.
