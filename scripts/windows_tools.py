"""Standard-library helpers used by the Windows launchers."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import mkdtemp
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser


def backup(root):
    database = root / 'jpj.db'
    if not database.is_file():
        raise FileNotFoundError(f'No training database at {database}. Start the app first.')
    snapshots = root / 'static' / 'snapshots'
    folder = root / 'backups'
    folder.mkdir(exist_ok=True)
    staging = Path(mkdtemp(prefix='.copy-', dir=folder))
    destination = folder / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '-' + staging.name[6:])
    try:
        # The online backup API includes committed WAL pages even while SQLite is open.
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(staging / 'jpj.db')) as copy:
                source.backup(copy)
        shutil.copytree(snapshots, staging / 'static' / 'snapshots')
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination


def open_browser():
    url = 'http://127.0.0.1:8000'
    for _ in range(90):
        try:
            with urlopen(url + '/login', timeout=1) as response:
                ready = b'id="auth-form"' in response.read()
            if ready:
                webbrowser.open(url)
                return
        except (URLError, TimeoutError, OSError):
            pass
        time.sleep(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['open-browser', 'backup'])
    if parser.parse_args().command == 'backup':
        try:
            print('Saved backup to', backup(Path(__file__).resolve().parents[1]))
        except (OSError, sqlite3.Error) as error:
            sys.exit(f'Backup failed: {error}')
    else:
        open_browser()
