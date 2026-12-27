"""Stands in for `DEV/ocr/read.py`, which CI cannot run: `fake_ocr.py <what> <file> --owned <folder>`."""

import json
import os
import runpy
import signal
import subprocess
import sys
import time
from pathlib import Path

READ = Path(__file__).parents[2] / "ocr" / "read.py"
_, what, name, flag, *folders = sys.argv
file = Path(name)
if flag == "--check":
    sys.exit(0 if what != "broken" else 1)
folder = Path(folders[0])
assert (folder / "source.pdf").read_bytes().startswith(b"%PDF")

if what == "result":  # `file` is what MinerU found
    with file.with_name("runs").open("a") as runs:
        runs.write("run\n")
    (folder / "result.json").write_bytes(file.read_bytes())
elif what == "stop the worker":
    os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(0.5)
    (folder / "result.json").write_bytes(file.read_bytes())
elif what == "look":  # `file` gets what this process can see
    seen = {"env": dict(os.environ), "argv": sys.argv, "folder": str(folder), "session": os.getsid(0)}
    file.write_text(json.dumps(seen))
    (folder / "result.json").write_text('{"pages": []}')
elif what == "broken":
    print("invented-text", folder, file=sys.stderr)
    (folder / "result.json").write_text('{"pages": []}')
    sys.exit(3)
elif what == "nothing":
    pass
elif what == "killed":
    os.kill(os.getpid(), signal.SIGKILL)
elif what == "slow":  # `file` gets this process and one that it started
    runpy.run_path(str(READ))["stop_with_the_worker"](folder)
    child = subprocess.Popen(["/bin/sleep", "60"])  # noqa: S603
    ready = file.with_suffix(".part")
    ready.write_text(f"{os.getpid()} {child.pid} {folder}")
    ready.rename(file)
    time.sleep(60)
