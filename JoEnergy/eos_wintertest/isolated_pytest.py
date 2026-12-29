import os
import sys
import socket
from pathlib import Path

def prohibit_network(event, args):
    if event == "socket.getaddrinfo" or (event in {"socket.connect", "socket.bind", "socket.sendto"} and args[0].family in {socket.AF_INET, socket.AF_INET6}):
        raise RuntimeError("Network disabled for synthetic EOS winter tests")

sys.addaudithook(prohibit_network)
root = Path(__file__).resolve().parent
os.environ["HOME"] = str(root / "test-home")
os.environ["XDG_CACHE_HOME"] = str(root / "test-home/.cache")
os.environ["XDG_CONFIG_HOME"] = str(root / "test-home/.config")
os.environ["XDG_DATA_HOME"] = str(root / "test-home/.local/share")
os.chdir(root / "upstream")
sys.path.insert(0, str(root / "upstream/tests"))
import pytest
raise SystemExit(pytest.main(sys.argv[1:]))
