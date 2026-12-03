import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest

class FirmwareTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("g++") and hasattr(__import__("os"), "openpty"), "Cần g++ để kiểm tra firmware native")
    def test_actual_sketch_protocol(self):
        root = Path(__file__).resolve().parent/"firmware"
        with tempfile.TemporaryDirectory() as directory:
            target = str(Path(directory)/"firmware-check")
            subprocess.run(["g++","-std=c++11","-I",str(root),str(root/"check.cpp"),"-o",target],check=True,capture_output=True)
            subprocess.run([target],check=True,capture_output=True,timeout=5)

    @unittest.skipUnless(shutil.which("g++") and hasattr(__import__("os"), "openpty"), "Cần g++ và PTY POSIX")
    def test_real_serial_worker_against_actual_firmware(self):
        import os
        import time
        from PySide6.QtCore import QCoreApplication
        from vaa.devices.workers import SerialWorker
        app = QCoreApplication.instance() or QCoreApplication([])
        root = Path(__file__).resolve().parent/"firmware"
        with tempfile.TemporaryDirectory() as directory:
            target = str(Path(directory)/"firmware-bridge")
            subprocess.run(["g++","-std=c++11","-I",str(root),str(root/"check.cpp"),"-o",target],check=True,capture_output=True)
            master, slave = os.openpty()
            process = subprocess.Popen([target,"bridge"],stdin=master,stdout=master,stderr=subprocess.PIPE)
            worker = SerialWorker(os.ttyname(slave), "115200", auto_program=False, sort_mode="signals")
            states, events = [], []
            worker.status.connect(lambda state,text: states.append((state,text)))
            worker.event.connect(events.append)
            worker.start()
            phase = 0
            try:
                deadline = time.monotonic()+8
                while time.monotonic()<deadline:
                    app.processEvents()
                    worker.lease = time.monotonic()+1.5
                    if any(state=="error" for state,_ in states):
                        self.fail(str(states))
                    if phase==0 and worker.ready and any(e.get("kind") == "snapshot" for e in events):
                        worker.submit("START"); phase=1
                    if phase==1 and any(e.get("kind")=="ack" and e.get("action")=="START" for e in events):
                        worker.submit("BLUE",42); phase=2
                    if phase==2 and any(e.get("kind")=="ack" and e.get("action")=="BLUE" for e in events):
                        worker.submit("STOP"); phase=3
                    if phase==3 and any(e.get("kind")=="ack" and e.get("action")=="STOP" for e in events):
                        break
                    time.sleep(.005)
                self.assertTrue(any(e.get("kind")=="ack" and e.get("action")=="BLUE" and e.get("token")==42 for e in events),str(events))
                self.assertTrue(any(state == "ready" and "Chỉ xuất tín hiệu" in text for state, text in states), str(states))
                self.assertTrue(any(e.get("kind")=="ack" and e.get("action")=="STOP" for e in events),str(events))
            finally:
                worker.requestInterruption()
                self.assertTrue(worker.wait(3000))
                process.terminate(); process.communicate(timeout=3)
                os.close(master); os.close(slave)
