"""Taking a backup you can actually restore from.

There was nothing here, and "copy the folder" is not a backup when half of it
is a live SQLite database: copying those files while the server is running can
produce a snapshot that will not open, and you find out when you need it.

So the databases are copied through SQLite's own backup API, which takes a
consistent snapshot of a database being written to, and everything else is
copied as files. The result is a single directory, and restoring is copying
it back.

    python -m engineer_runtime.backup /path/to/backups

It verifies every database it wrote by opening it and running an integrity
check, because a backup nobody has opened is a guess.
"""
import argparse
import logging
import os
import shutil
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def database_paths():
    """Every SQLite database this application keeps."""
    candidates = [
        os.getenv("PRIVATE_USER_DB", os.path.join("private", "users.db")),
        os.path.join(os.getenv("PRIVATE_CLEANING_REVIEW_DIR",
                               os.path.join("private", "cleaning_reviews")),
                     "audit.sqlite3"),
        os.path.join(os.getenv("PRIVATE_CLEANER_JOB_DIR",
                               os.path.join("private", "cleaner_jobs")),
                     "jobs.sqlite3"),
    ]
    return [path for path in candidates if os.path.isfile(path)]


def data_directories():
    return [path for path in (
        os.getenv("PRIVATE_SESSION_DIR", os.path.join("private", "session_state")),
        os.getenv("DATASET_DIR", "datasets"),
        os.getenv("OUTPUT_DIR", "outputs"),
    ) if os.path.isdir(path)]


def copy_database(source, destination):
    """Snapshot a live database, and check the copy opens.

    shutil.copy on a database being written to can capture a torn file. The
    backup API handles the locking and gives a consistent copy.
    """
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    origin = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    try:
        copy = sqlite3.connect(destination)
        try:
            origin.backup(copy)
        finally:
            copy.close()
    finally:
        origin.close()

    verifier = sqlite3.connect(destination)
    try:
        result = verifier.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        verifier.close()
    if result != "ok":
        raise RuntimeError(f"Backup of {source} did not verify: {result}")
    return destination


def run(target_root):
    """Write one backup under target_root. Returns where it went."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    destination = Path(target_root) / f"studio-backup-{stamp}"
    destination.mkdir(parents=True, exist_ok=False)

    written = {"databases": [], "directories": [], "path": str(destination)}

    for path in database_paths():
        name = Path(path).name
        # Keep the folder structure, so two files called audit.sqlite3 from
        # different directories cannot overwrite each other.
        relative = Path(path).parent.name
        copy_database(path, str(destination / "databases" / relative / name))
        written["databases"].append(path)

    for directory in data_directories():
        copied = destination / "files" / Path(directory).name
        shutil.copytree(directory, copied, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.tmp", "__pycache__"))
        written["directories"].append(directory)

    (destination / "RESTORE.txt").write_text(
        "Restoring this backup\n"
        "=====================\n\n"
        "Stop the application first.\n\n"
        "1. Copy everything under files/ back over the matching directories.\n"
        "2. Copy each database under databases/ back to the path it came\n"
        "   from, listed below.\n"
        "3. Start the application.\n\n"
        "Databases in this backup:\n"
        + "".join(f"  {path}\n" for path in written["databases"])
        + "\nDirectories in this backup:\n"
        + "".join(f"  {path}\n" for path in written["directories"])
        + "\nNot included: anything a person downloaded, and anything outside\n"
          "the directories this application manages.\n",
        encoding="utf-8")

    logger.info("Backed up %d database(s) and %d director(ies) to %s",
                len(written["databases"]), len(written["directories"]), destination)
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="directory to write the backup into")
    arguments = parser.parse_args()

    written = run(arguments.target)
    print(f"Backup written to {written['path']}")
    for path in written["databases"]:
        print(f"  database   {path}")
    for path in written["directories"]:
        print(f"  files      {path}")
    if not written["databases"] and not written["directories"]:
        print("  (nothing found to back up — check the private directories)")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
