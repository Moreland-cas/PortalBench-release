"""Small, explicit checks for the managed Linux launcher contract."""
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


GPU_LAUNCHER_MARKER = "PBENCH_GPU_PLACEMENT_V1"


def validate_launcher(game_folder):
    start = Path(game_folder) / "start"
    if not start.is_file() or not os.access(start, os.X_OK):
        raise ValueError(f"game launcher is missing or not executable: {start}")
    return start


def validate_port_shim():
    from pbench.env.runtime import _port_shim_path
    shim = _port_shim_path()
    try:
        with shim.open("rb") as stream:
            header = stream.read(20)
            valid = (len(header) == 20 and header[:6] == b"\x7fELF\x01\x01"
                     and header[18:20] == b"\x03\x00")  # Little-endian ELF32, EM_386.
    except OSError:
        valid = False
    if os.environ.get("PBENCH_PORT_SHIM", "1") == "0" or not valid:
        raise ValueError("parallel launches require the 32-bit portshim; enable it and run pbench/env/portshim/build.sh")


def check_gpu_placement(game_folder, gpu):
    """Verify the explicit launcher probe before allowing GPU-labelled runs.

    nvidia-smi indices and /dev/nvidia minor numbers can differ. The public
    GPU setting is an index; the launcher's namespace mask needs the minor.
    """
    start = validate_launcher(game_folder)
    if GPU_LAUNCHER_MARKER not in start.read_text(encoding="utf-8"):
        raise ValueError(f"GPU launcher lacks {GPU_LAUNCHER_MARKER}; update {start} using scripts/portal_start.sh")
    result = subprocess.run(
        ["nvidia-smi", "--id", str(gpu), "-q", "-x"],
        capture_output=True, text=True, timeout=10, check=False,
    )
    try:
        # minor_number exists in XML even on drivers that do not expose it
        # through --query-gpu. Query one GPU so index and minor stay distinct.
        devices = ET.fromstring(result.stdout).findall("gpu")
        minor = devices[0].findtext("minor_number", "").strip() if len(devices) == 1 else ""
    except ET.ParseError:
        minor = ""
    if result.returncode != 0 or not minor.isdigit():
        raise ValueError(f"cannot resolve GPU {gpu} to its NVIDIA device minor")
    env = {**os.environ, "PBENCH_GPU": minor}
    result = subprocess.run([str(start), "--pbench-check-gpu"], env=env,
                            capture_output=True, text=True, timeout=10, check=False)
    if result.returncode != 0:
        raise ValueError(f"GPU {gpu} placement is unavailable: {result.stderr.strip()[:512]}")
    return minor
