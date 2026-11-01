"""Replay video qua detector, xác lập lượt và nhật ký; không truy cập serial."""
import argparse
import json
import math
import sqlite3
from pathlib import Path
import cv2
from vaa.app import RecognitionSession
from vaa.config import config_hash, load_config
from vaa.journal import Journal


def replay(video, background, config, database, csv_path=None):
    video, background = Path(video), Path(background)
    if not video.is_file() or not background.is_file():
        raise ValueError("Video và ảnh nền phải là file tồn tại; không nhận camera index hoặc URL.")
    paths = [video.resolve(), background.resolve(), Path(database).resolve()]
    if csv_path is not None:
        paths.append(Path(csv_path).resolve())
    if len(set(paths)) != len(paths):
        raise ValueError("Đường dẫn đầu vào, database và CSV phải khác nhau.")
    if csv_path is not None:
        Journal.validate_export_target(database, csv_path)
    image = cv2.imread(str(background))
    if image is None:
        raise ValueError("Không đọc được ảnh nền trống.")
    capture = cv2.VideoCapture(str(video))
    journal = session = None
    try:
        if not capture.isOpened():
            raise ValueError("Không mở được video.")
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("Video không có FPS hợp lệ để tính thời gian.")
        journal = Journal(database, config_hash(config))
        session = RecognitionSession(config, image, journal)
        session.start()
        index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            session.process(frame, index, 1000 * index / fps)
            index += 1
        if not index:
            raise ValueError("Video không có frame đọc được.")
        expected = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if math.isfinite(expected) and expected > 0 and index < round(expected):
            raise ValueError("Video kết thúc sớm so với số frame khai báo; chưa xác nhận replay hoàn tất.")
        session.stop()
        if csv_path is not None:
            journal.export_csv(csv_path)
        return {"session_id": journal.session_id, "frames": index, "counts": journal.counts(),
                "config_hash": config_hash(config), "hardware_output": False}
    except Exception as error:
        if session is not None and session.state != "fault":
            session.state = "fault"
            journal.record("error", reason=str(error))
        raise
    finally:
        capture.release()
        if journal is not None:
            journal.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--background", required=True, type=Path, help="Ảnh nền trống cùng camera/kích thước")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    try:
        input_paths = {args.video.resolve(), args.background.resolve(), args.config.resolve()}
        if args.database.resolve() in input_paths or (args.csv and args.csv.resolve() in input_paths):
            raise ValueError("Không được ghi kết quả đè lên file đầu vào.")
        result = replay(args.video, args.background, load_config(args.config), args.database, args.csv)
    except (ValueError, OSError, RuntimeError, sqlite3.Error, cv2.error) as error:
        parser.exit(1, f"Lỗi replay: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
