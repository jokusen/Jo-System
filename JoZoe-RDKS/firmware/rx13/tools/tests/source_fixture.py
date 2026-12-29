"""Copy only public headers into a disposable native test include path."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[2]
HEADERS = ("JoRDKSBlankProvision.h", "JoRDKSFlightLog.h", "JoRDKSMigration.h",
           "JoRDKSPriority.h", "JoRDKSSdBench.h")

def copy_headers(destination):
    destination = Path(destination)
    destination.mkdir()
    for name in HEADERS:
        shutil.copyfile(ROOT / "src" / name, destination / name)
    return destination
