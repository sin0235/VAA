import sqlite3
from contextlib import closing
import tempfile
from pathlib import Path
import unittest
from vaa.journal import Journal

SCHEMA = """CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT NOT NULL,
recorded_at TEXT NOT NULL,kind TEXT NOT NULL,frame_index INTEGER,media_ms REAL,label TEXT,
score REAL,score_type TEXT,reason TEXT NOT NULL,config_hash TEXT NOT NULL)"""

class MigrationTests(unittest.TestCase):
    def old_database(self,path):
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(SCHEMA)
            connection.execute("PRAGMA user_version=1")
            connection.execute("INSERT INTO events(session_id,recorded_at,kind,reason,config_hash) VALUES('old','2026-01-01','error','giữ lịch sử','hash')")

    def test_v1_history_and_backup_preserved_and_exportable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"events.sqlite3"
            self.old_database(path)
            journal = Journal(path,"new")
            try:
                self.assertEqual(journal.connection.execute("PRAGMA user_version").fetchone()[0],2)
                row=journal.connection.execute("SELECT * FROM events WHERE session_id='old'").fetchone()
                self.assertEqual(row["reason"],"giữ lịch sử")
                self.assertIsNone(row["product_id"])
                journal.record("pulse_ack",product_id="p1",command_id=12,reason="BLUE")
                journal.record("pulse_ack",product_id="p1",command_id=12,reason="BLUE")
                self.assertEqual(journal.pulse_count(),1)
                journal.reset_counts()
                self.assertEqual(journal.pulse_count(),0)
                Journal.export_saved_session(path,'old',Path(directory)/"old.csv")
            finally:
                journal.close()
            with closing(sqlite3.connect(str(path)+".v1.bak")) as backup, backup:
                self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0],1)
                self.assertEqual(backup.execute("SELECT reason FROM events").fetchone()[0],"giữ lịch sử")
            Journal(path,"again").close()

    def test_failed_alter_rolls_back_and_does_not_delete_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"events.sqlite3"
            self.old_database(path)
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("ALTER TABLE events ADD COLUMN command_id INTEGER")
            with self.assertRaises(sqlite3.OperationalError):
                Journal(path,"new")
            with closing(sqlite3.connect(path)) as connection, connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0],1)
                columns=[row[1] for row in connection.execute("PRAGMA table_info(events)")]
                self.assertNotIn("product_id",columns)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],1)
            self.assertTrue(Path(str(path)+".v1.bak").is_file())

    def test_unknown_version_rejected_without_schema_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"events.sqlite3"
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("PRAGMA user_version=99")
            with self.assertRaises(ValueError):
                Journal(path,"new")
            with closing(sqlite3.connect(path)) as connection, connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0],99)
                self.assertFalse(connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())

    def test_all_export_paths_preserve_database_and_migration_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"events.sqlite3"
            self.old_database(path)
            journal=Journal(path,"new")
            try:
                backup=Path(str(path)+".v1.bak")
                original_db, original_backup=path.read_bytes(),backup.read_bytes()
                for target in (path,backup,*(Path(str(path)+suffix) for suffix in ("-journal","-wal","-shm"))):
                    with self.subTest(target=target):
                        with self.assertRaises(ValueError):
                            journal.export_csv(target)
                        with self.assertRaises(ValueError):
                            Journal.export_saved_session(path,journal.session_id,target)
                self.assertEqual(path.read_bytes(),original_db)
                self.assertEqual(backup.read_bytes(),original_backup)
            finally:
                journal.close()

    def test_replay_rejects_backup_target_before_migrating(self):
        import cv2
        import numpy as np
        from vaa.replay import replay
        from vaa.config import validate_config
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            path=root/"events.sqlite3"
            self.old_database(path)
            original=path.read_bytes()
            background=np.full((120,160,3),40,np.uint8)
            image,video=root/"background.png",root/"video.avi"
            self.assertTrue(cv2.imwrite(str(image),background))
            writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*"MJPG"),20,(160,120))
            self.assertTrue(writer.isOpened())
            for _ in range(5):
                writer.write(background)
            writer.release()
            backup=Path(str(path)+".v1.bak")
            with self.assertRaisesRegex(ValueError,"CSV"):
                replay(video,image,validate_config({}),path,backup)
            self.assertEqual(path.read_bytes(),original)
            self.assertFalse(backup.exists())
