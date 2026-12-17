"""Build a private source-only transfer artifact with an explicit allowlist."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[2]
FILES = ('requirements.txt', 'run.py', 'run_share.py', 'stage_worker.py', 'import_registry.py',
         'scripts/provision_share_viewer.py', 'scripts/audit_server_storage_paths.py')
DIRS = {'rt_agent': {'.py'}, 'web': {'.html', '.css', '.js', '.svg', '.png'},
        'config': None, 'migrations': {'.sql'}, 'deploy/server': None}


def source_files(root):
    root = Path(root).resolve()
    result = {root / name for name in FILES}
    for directory, suffixes in DIRS.items():
        for path in (root / directory).rglob('*'):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if ('__pycache__' in relative.parts or path.name == '.env' or path.suffix in ('.pyc', '.env')
                    or any(name in ('private', 'backups', 'data', '.git') for name in relative.parts)
                    or (path.name.startswith('.') and path.name != '.env.example')):
                continue
            if suffixes is None or path.suffix in suffixes:
                result.add(path)
    for path in sorted(result):
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError('Source member is missing, linked or outside the reviewed project: ' + str(path))
        yield path, path.relative_to(root).as_posix()


def bundle(root, output):
    rows = []
    with tarfile.open(output, 'x:gz') as archive:
        for path, name in source_files(root):
            raw = path.read_bytes()
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(raw), 0o644
            archive.addfile(info, io.BytesIO(raw))
            rows.append({'path': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        manifest = {'created_at': datetime.now(timezone.utc).isoformat(), 'source_only': True,
                    'runtime_or_credentials_included': False, 'files': rows}
        raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
        info = tarfile.TarInfo('SOURCE-MANIFEST.json')
        info.size, info.mode = len(raw), 0o644
        archive.addfile(info, io.BytesIO(raw))
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = bundle(ROOT, args.output)
    with args.output.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    print(json.dumps({'source_bundle': str(args.output), 'files': len(result['files']), 'sha256': digest,
                      'source_only': True, 'server_deployed': False}))
