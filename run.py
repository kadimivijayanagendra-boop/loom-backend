"""Start the packaged Spring Boot apps, Flask studio and built React storefront."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
STOREFRONT = ROOT / 'storefront' if (ROOT / 'storefront').is_dir() else ROOT.parent / 'loom-storefront'
UPLOADER = ROOT / 'uploader' if (ROOT / 'uploader').is_dir() else ROOT.parent / 'loom-python-studio'


def commands():
    java_home = os.environ.get('JAVA_HOME')
    java_name = 'java.exe' if os.name == 'nt' else 'java'
    java = str(Path(java_home) / 'bin' / java_name) if java_home else java_name
    node = shutil.which('node')
    if not node:
        raise SystemExit('Install Node.js and npm before starting the storefront.')
    result = []
    for app in ('catalog', 'cart', 'orders'):
        jar = ROOT / app / 'target' / f'{app}-1.0.0.jar'
        if not jar.is_file():
            raise SystemExit('Build the Spring Boot services with mvn package first.')
        result.append((app, [java, '-jar', str(jar)], ROOT))
    if not (STOREFRONT / 'dist' / 'index.html').is_file():
        raise SystemExit('Build the storefront with npm ci and npm run build first.')
    result.extend([
        ('uploader', [sys.executable, str(UPLOADER / 'app.py')], ROOT),
        ('storefront', [node, 'node_modules/vite/bin/vite.js', 'preview', '--host', '127.0.0.1', '--strictPort'],
         STOREFRONT),
    ])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, help='Path for the databases and uploaded photos')
    args = parser.parse_args()
    data = (args.data or Path(os.environ.get('LOOM_DATA_DIR', str(ROOT / 'data')))).resolve()
    data.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'LOOM_DATA_DIR': str(data)}
    processes = []
    try:
        for name, command, directory in commands():
            processes.append((name, subprocess.Popen(command, cwd=directory, env=env)))
        print('Storefront: http://127.0.0.1:5173 | Catalog Studio: http://127.0.0.1:8090', flush=True)
        while True:
            for name, process in processes:
                if process.poll() is not None:
                    raise SystemExit(f'{name} exited with status {process.returncode}. Check its logs above.')
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        for _, process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for _, process in reversed(processes):
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
