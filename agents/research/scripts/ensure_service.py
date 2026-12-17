"""Start this service's background host without touching an occupied port."""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    try:
        with urllib.request.urlopen('http://127.0.0.1:18790/api/health', timeout=2) as response:
            health = json.load(response)
        if health.get('service') != 'research-technology':
            raise RuntimeError('Another service occupies 18790; preserved')
        print('Research service already running: http://127.0.0.1:18790')
    except (ConnectionError, urllib.error.URLError):
        executable = Path(sys.executable).with_name('pythonw.exe') if os.name == 'nt' else Path(sys.executable)
        subprocess.Popen([str(executable), str(ROOT/'service.py')], cwd=ROOT,
                         creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        print('Independent background host started; open http://127.0.0.1:18790')
