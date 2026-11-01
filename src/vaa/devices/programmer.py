"""Cài công cụ Arduino vào cache ứng dụng và nạp đúng cổng Uno đã chọn."""
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from vaa.config import atomic_write

log = logging.getLogger(__name__)
CLI_VERSION = "1.5.1"
CORE_VERSION = "1.8.8"
FQBN = "arduino:avr:uno"
SKETCH = Path(__file__).resolve().parents[3] / "firmware" / "uno" / "vaa_bridge"


class ArduinoProgrammer:
    def __init__(self, workspace, progress, cancelled):
        self.workspace = Path(workspace)
        self.progress, self.cancelled = progress, cancelled
        self.environment = os.environ.copy()
        for key, folder in (("DATA","data"),("DOWNLOADS","downloads"),("USER","user")):
            self.environment[f"ARDUINO_DIRECTORIES_{key}"] = str(self.workspace/folder)

    def announce(self, text):
        log.info("firmware.prepare %s",text)
        self.progress(text)

    def check_cancelled(self):
        if self.cancelled():
            raise InterruptedError("Đã hủy chuẩn bị firmware trước khi nạp.")

    @staticmethod
    def asset_name():
        system, machine = platform.system(), platform.machine().lower()
        if system == "Windows" and machine in ("amd64","x86_64"):
            suffix = "Windows_64bit.zip"
        elif system == "Linux" and machine in ("x86_64","amd64","aarch64","arm64"):
            suffix = "Linux_ARM64.tar.gz" if machine in ("aarch64","arm64") else "Linux_64bit.tar.gz"
        elif system == "Darwin":
            suffix = "macOS_ARM64.tar.gz" if machine == "arm64" else "macOS_64bit.tar.gz"
        else:
            raise OSError(f"Chưa hỗ trợ cài Arduino CLI tự động trên {system}/{machine}.")
        return f"arduino-cli_{CLI_VERSION}_{suffix}"

    @staticmethod
    def download(url, limit):
        with urllib.request.urlopen(url,timeout=60) as response:
            data = response.read(limit+1)
        if len(data)>limit:
            raise OSError("Gói Arduino tải về vượt giới hạn dung lượng.")
        return data

    def ensure_cli(self):
        installed = shutil.which("arduino-cli")
        if installed:
            return installed
        target = self.workspace/"bin"/("arduino-cli.exe" if platform.system()=="Windows" else "arduino-cli")
        if target.is_file():
            return str(target)
        self.check_cancelled()
        self.announce("Đang tải Arduino CLI chính thức; lần đầu cần Internet…")
        asset = self.asset_name()
        base = f"https://github.com/arduino/arduino-cli/releases/download/v{CLI_VERSION}/"
        checksums = self.download(base+f"{CLI_VERSION}-checksums.txt",100_000).decode("utf-8")
        expected = next((line.split()[0] for line in checksums.splitlines()
                         if len(line.split())==2 and line.split()[1].lstrip("*")==asset),None)
        if expected is None or len(expected)!=64:
            raise OSError("Không tìm thấy checksum cho Arduino CLI.")
        archive = self.download(base+asset,100_000_000)
        if hashlib.sha256(archive).hexdigest()!=expected.lower():
            raise OSError("Checksum Arduino CLI không khớp; không chạy file tải về.")
        if asset.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(archive)) as package:
                info = package.getinfo("arduino-cli.exe")
                if info.file_size > 150_000_000:
                    raise OSError("Executable Arduino CLI quá lớn.")
                binary = package.read(info)
        else:
            with tarfile.open(fileobj=io.BytesIO(archive),mode="r:gz") as package:
                member = package.getmember("arduino-cli")
                if not member.isfile() or member.size>150_000_000:
                    raise OSError("Executable Arduino CLI không hợp lệ.")
                binary = package.extractfile(member).read()
        target.parent.mkdir(parents=True,exist_ok=True)
        atomic_write(target,binary)
        target.chmod(0o755)
        return str(target)

    def run(self, cli, arguments, timeout=300):
        log.info("firmware.cli %s",arguments)
        options = {"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {}
        result = subprocess.run([cli,*arguments],env=self.environment,capture_output=True,text=True,
                                encoding="utf-8",errors="replace",timeout=timeout,**options)
        log.debug("firmware.cli.output stdout=%s stderr=%s",result.stdout,result.stderr)
        if result.returncode:
            log.error("firmware.cli.failed code=%s stdout=%s stderr=%s",result.returncode,result.stdout,result.stderr)
            raise OSError(f"Arduino CLI lỗi ở {arguments[0]}: {(result.stderr or result.stdout)[-1200:]}")
        return result.stdout

    def upload(self, port):
        if not port or any(ord(c)<32 for c in port):
            raise ValueError("Cổng nạp không hợp lệ.")
        self.workspace.mkdir(parents=True,exist_ok=True)
        cli = self.ensure_cli()
        self.check_cancelled()
        self.announce("Đang kiểm tra bộ biên dịch Uno…")
        if not (self.workspace/"data"/"package_index.json").is_file():
            self.run(cli,["core","update-index"])
        report = json.loads(self.run(cli,["core","list","--format","json"]))
        if not any(item.get("id")=="arduino:avr" and item.get("installed_version")==CORE_VERSION for item in report.get("platforms",[])):
            self.announce("Đang tải bộ biên dịch Arduino AVR; lần đầu có thể mất vài phút…")
            self.run(cli,["core","update-index"])
            self.check_cancelled()
            self.run(cli,["core","install",f"arduino:avr@{CORE_VERSION}"])
        self.check_cancelled()
        report = json.loads(self.run(cli,["board","list","--format","json"],timeout=30))
        device = next((item for item in report.get("detected_ports",[]) if item.get("port",{}).get("address")==port),None)
        if device is None:
            raise OSError(f"Cổng {port} đã mất trước khi nạp.")
        boards = device.get("matching_boards",[])
        if boards and not any(item.get("fqbn")==FQBN for item in boards):
            raise OSError(f"{port} được nhận là board khác Uno; không tự nạp.")
        if not (SKETCH/"vaa_bridge.ino").is_file():
            raise OSError("Thiếu source firmware trong repo; hãy git pull lại đầy đủ.")
        self.announce("Đang biên dịch firmware hệ thống cho Uno R3…")
        with tempfile.TemporaryDirectory(prefix="build-",dir=self.workspace) as directory:
            self.run(cli,["compile","--fqbn",FQBN,"--output-dir",directory,str(SKETCH)])
            self.check_cancelled()
            self.announce(f"Đang nạp firmware vào {port}; không rút USB…")
            # Không hủy avrdude khi người dùng đóng cửa sổ giữa lúc đang ghi flash.
            self.run(cli,["upload","--port",port,"--fqbn",FQBN,"--input-dir",directory],timeout=None)
        self.announce("Đã nạp xong; đang xác nhận firmware…")
