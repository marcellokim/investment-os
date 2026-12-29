"""Take an atomic copy of quiesced MNF files and the delivery database."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory


def backup(store, target):
    store, target = store.resolve(), target.resolve()
    if not store.is_dir() or store == target or target.is_relative_to(store) or target.exists():
        raise ValueError("choose a new backup directory outside the stopped runtime store")
    with TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / "state"
        staged.mkdir(mode=0o700)
        for name in ("mnf", "journal", "observations"):
            path = store / name
            if path.is_dir():
                if path.is_symlink() or any(file.is_symlink() for file in path.rglob("*")):
                    raise ValueError("backups cannot include symbolic links")
                shutil.copytree(path, staged / name, ignore=shutil.ignore_patterns(".lock"))
        ledger = store / "delivery.sqlite3"
        if ledger.is_symlink():
            raise ValueError("backups cannot include symbolic links")
        if ledger.is_file():
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as source:
                with closing(sqlite3.connect(staged / ledger.name)) as database:
                    source.backup(database)
                    if database.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise ValueError("delivery database backup failed integrity check")
        if target.exists():
            raise ValueError("backup destination already exists")
        staged.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    backup(args.source, args.target)


if __name__ == "__main__":
    main()
