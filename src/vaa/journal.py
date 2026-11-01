"""Nhật ký SQLite; đếm theo sự kiện/phiên, reset không xóa lịch sử."""
import csv
import io
import sqlite3
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from vaa.config import COLORS, atomic_write


class Journal:
    def __init__(self, path, configuration_hash):
        self.session_id = str(uuid4())
        self.configuration_hash = configuration_hash
        self.database = None if str(path) == ":memory:" else Path(path).resolve()
        self.connection = sqlite3.connect(str(path))
        self.connection.row_factory = sqlite3.Row
        try:
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            tables = self.connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if version not in (0, 1, 2) or (version == 0 and tables):
                raise ValueError("Cơ sở dữ liệu nhật ký không đúng schema hỗ trợ.")
            if version == 1:
                if str(path) != ":memory:":
                    backup_path = Path(str(path) + ".v1.bak")
                    if backup_path.exists():
                        raise ValueError(f"Backup migration đã tồn tại: {backup_path}. Giữ file và kiểm tra DB trước khi thử lại.")
                    with closing(sqlite3.connect(str(backup_path))) as backup:
                        self.connection.backup(backup)
                with self.connection:
                    self.connection.execute("BEGIN IMMEDIATE")
                    self.connection.execute("ALTER TABLE events ADD COLUMN product_id TEXT")
                    self.connection.execute("ALTER TABLE events ADD COLUMN command_id INTEGER")
                    self.connection.execute("PRAGMA user_version=2")
            with self.connection:
                self.connection.execute("""CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, kind TEXT NOT NULL, frame_index INTEGER,
                    media_ms REAL, label TEXT, score REAL, score_type TEXT,
                    reason TEXT NOT NULL, config_hash TEXT NOT NULL, product_id TEXT, command_id INTEGER)""")
                self.connection.execute("PRAGMA user_version=2")
                self.connection.execute("CREATE INDEX IF NOT EXISTS events_session_kind_id ON events(session_id,kind,id)")
        except Exception:
            self.connection.close()
            raise

    def record(self, kind, *, frame_index=None, media_ms=None, detection=None, reason="", product_id=None, command_id=None):
        with self.connection:
            cursor = self.connection.execute("""INSERT INTO events
                (session_id,recorded_at,kind,frame_index,media_ms,label,score,score_type,reason,config_hash,product_id,command_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    self.session_id, datetime.now(timezone.utc).isoformat(), kind, frame_index, media_ms,
                    detection.label if detection else None, detection.score if detection else None,
                    detection.score_type if detection else None,
                    reason or (detection.reason if detection else ""), self.configuration_hash, product_id, command_id))
        return cursor.lastrowid

    def counts(self):
        counts = dict.fromkeys((*COLORS, "Không rõ"), 0)
        rows = self.connection.execute("""SELECT label,COUNT(*) FROM events WHERE session_id=?
            AND kind='detection' AND id > COALESCE((SELECT MAX(id) FROM events
            WHERE session_id=? AND kind='reset'),0) GROUP BY label""", (self.session_id, self.session_id))
        counts.update({label: count for label, count in rows})
        return counts

    def pulse_count(self):
        return self.connection.execute("""SELECT COUNT(DISTINCT product_id) FROM events
            WHERE session_id=? AND kind='pulse_ack' AND product_id IS NOT NULL
            AND id > COALESCE((SELECT MAX(id) FROM events WHERE session_id=? AND kind='reset'),0)""",
            (self.session_id, self.session_id)).fetchone()[0]

    def reset_counts(self):
        self.record("reset", reason="Đã xóa bộ đếm; giữ nguyên nhật ký.")

    def rows(self):
        return self.connection.execute("SELECT * FROM events WHERE session_id=? ORDER BY id", (self.session_id,)).fetchall()

    def event(self, event_id):
        return self.connection.execute("SELECT * FROM events WHERE session_id=? AND id=?", (self.session_id, event_id)).fetchone()

    @staticmethod
    def _write_csv(path, columns, rows):
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(columns)
        for row in rows:
            values = []
            for value in row:
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    value = "'" + value
                values.append(value)
            writer.writerow(values)
        atomic_write(path, buffer.getvalue().encode("utf-8-sig"))

    @staticmethod
    def validate_export_target(database, path):
        target = Path(path).resolve()
        if database is not None:
            database = Path(database).resolve()
            protected = {database, *(Path(str(database) + suffix) for suffix in ("-journal", "-wal", "-shm", ".v1.bak"))}
            if target in protected:
                raise ValueError("Không được ghi CSV đè lên database, sidecar hoặc backup migration.")
        return target

    def export_csv(self, path):
        target = self.validate_export_target(self.database, path)
        columns = [item[1] for item in self.connection.execute("PRAGMA table_info(events)")]
        self._write_csv(target, columns, self.rows())

    @staticmethod
    def export_saved_session(database, session_id, path):
        database = Path(database).resolve()
        target = Journal.validate_export_target(database, path)
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as connection:
            if connection.execute("PRAGMA user_version").fetchone()[0] not in (1, 2):
                raise ValueError("Schema nhật ký không được hỗ trợ.")
            cursor = connection.execute("SELECT * FROM events WHERE session_id=? ORDER BY id", (session_id,))
            Journal._write_csv(target, [item[0] for item in cursor.description], cursor)

    def close(self):
        self.connection.close()
