"""Nhật ký SQLite; đếm theo sự kiện/phiên, reset không xóa lịch sử."""
import csv
import io
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4
from vaa.config import COLORS, atomic_write


class Journal:
    def __init__(self, path, configuration_hash):
        self.session_id = str(uuid4())
        self.configuration_hash = configuration_hash
        self.connection = sqlite3.connect(str(path))
        self.connection.row_factory = sqlite3.Row
        try:
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            tables = self.connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if version not in (0, 1) or (version == 0 and tables):
                raise ValueError("Cơ sở dữ liệu nhật ký không đúng schema hỗ trợ.")
            with self.connection:
                self.connection.execute("""CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, kind TEXT NOT NULL, frame_index INTEGER,
                    media_ms REAL, label TEXT, score REAL, score_type TEXT,
                    reason TEXT NOT NULL, config_hash TEXT NOT NULL)""")
                self.connection.execute("PRAGMA user_version=1")
        except Exception:
            self.connection.close()
            raise

    def record(self, kind, *, frame_index=None, media_ms=None, detection=None, reason=""):
        with self.connection:
            cursor = self.connection.execute("""INSERT INTO events
                (session_id,recorded_at,kind,frame_index,media_ms,label,score,score_type,reason,config_hash)
                VALUES (?,?,?,?,?,?,?,?,?,?)""", (
                    self.session_id, datetime.now(timezone.utc).isoformat(), kind, frame_index, media_ms,
                    detection.label if detection else None, detection.score if detection else None,
                    detection.score_type if detection else None,
                    reason or (detection.reason if detection else ""), self.configuration_hash))
        return cursor.lastrowid

    def counts(self):
        counts = dict.fromkeys((*COLORS, "Không rõ"), 0)
        rows = self.connection.execute("""SELECT label,COUNT(*) FROM events WHERE session_id=?
            AND kind='detection' AND id > COALESCE((SELECT MAX(id) FROM events
            WHERE session_id=? AND kind='reset'),0) GROUP BY label""", (self.session_id, self.session_id))
        counts.update({label: count for label, count in rows})
        return counts

    def reset_counts(self):
        self.record("reset", reason="Đã xóa bộ đếm; giữ nguyên nhật ký.")

    def rows(self):
        return self.connection.execute("SELECT * FROM events WHERE session_id=? ORDER BY id", (self.session_id,)).fetchall()

    def export_csv(self, path):
        columns = [item[1] for item in self.connection.execute("PRAGMA table_info(events)")]
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(columns)
        for row in self.rows():
            values = []
            for value in row:
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    value = "'" + value
                values.append(value)
            writer.writerow(values)
        atomic_write(path, buffer.getvalue().encode("utf-8-sig"))

    def close(self):
        self.connection.close()
