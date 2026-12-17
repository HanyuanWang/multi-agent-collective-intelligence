"""Content-preserving portable asset archives; no DB/path-value rewrites."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tarfile
import uuid

CHUNK = 1024 * 1024
ROOTS = ('data', 'source-archives')
EXCLUDED = ('data/service', 'data/tmp')


def digest_file(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def safe_member(name):
    if (not isinstance(name, str) or '\\' in name or ':' in name or '\0' in name
            or name.startswith('/') or any(p in ('', '.', '..') for p in name.split('/'))):
        raise ValueError('Invalid asset archive member')
    value = PurePosixPath(name)
    if value.parts[0] not in ROOTS and name != 'private/share-login/auth.json':
        raise ValueError('Asset is outside the dedicated research runtime')
    return value


def asset_files(runtime):
    runtime = Path(runtime).resolve(strict=True)
    for prefix in ROOTS:
        base = runtime / prefix
        if not base.is_dir() or base.is_symlink():
            raise ValueError('Expected real runtime directory: ' + prefix)
        for directory, dirs, files in os.walk(base, followlinks=False):
            directory = Path(directory)
            for name in list(dirs):
                item = directory / name
                if item.is_symlink():
                    raise ValueError('Review runtime symlink explicitly before export: ' + str(item))
                rel = item.relative_to(runtime).as_posix()
                if rel in EXCLUDED:
                    dirs.remove(name)
            for name in sorted(files):
                item = directory / name
                if item.is_symlink() or not item.is_file():
                    raise ValueError('Only regular immutable/source files may be exported')
                rel = item.relative_to(runtime).as_posix()
                safe_member(rel)
                yield item, rel
    credentials = runtime / 'private/share-login/auth.json'
    if credentials.exists():
        if credentials.is_symlink() or not credentials.is_file():
            raise ValueError('Viewer hash file must be a regular file')
        yield credentials, 'private/share-login/auth.json'


class HashingReader:
    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()
        self.count = 0

    def read(self, size=-1):
        value = self.source.read(size)
        self.digest.update(value)
        self.count += len(value)
        return value


def archive_assets(runtime, destination):
    records, changed = [], []
    with tarfile.open(destination, 'x:') as archive:
        for path, member in asset_files(runtime):
            before = path.stat()
            info = tarfile.TarInfo(member)
            info.size, info.mode = before.st_size, 0o600
            info.mtime, info.uid, info.gid = int(before.st_mtime), 10001, 10001
            with path.open('rb') as source:
                reader = HashingReader(source)
                archive.addfile(info, reader)
            after = path.stat()
            record = {'path': member, 'bytes': reader.count, 'sha256': reader.digest.hexdigest()}
            records.append(record)
            if (reader.count != before.st_size or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns):
                changed.append(member)
    return {'files': records, 'changed_during_export': changed,
            'bytes': sum(r['bytes'] for r in records), 'excluded_operational_paths': list(EXCLUDED),
            'viewer_hash_only': True, 'plain_viewer_password_exported': False}


def _ensure_owned_parents(path, runtime):
    path.mkdir(parents=True, exist_ok=True)
    if os.name == 'posix' and os.geteuid() == 0:
        current = path
        while current.is_relative_to(runtime):
            os.chown(current, 10001, 10001)
            if current == runtime:
                break
            current = current.parent


def restore_assets(archive_path, records, runtime):
    """No extractall, no overwrite; same-hash existing files are resumable."""
    runtime = Path(runtime).resolve()
    expected = {}
    for record in records:
        safe_member(record['path'])
        if record['path'] in expected or not isinstance(record['bytes'], int) or record['bytes'] < 0:
            raise ValueError('Duplicate or invalid asset manifest')
        if not isinstance(record['sha256'], str) or len(record['sha256']) != 64:
            raise ValueError('Missing asset hash')
        expected[record['path']] = record
    seen, restored, reused = set(), 0, 0
    with tarfile.open(archive_path, 'r:') as archive:
        for member in archive:
            name = member.name
            relative = safe_member(name)
            if name in seen or name not in expected or not member.isfile():
                raise ValueError('Unexpected, repeated, or non-regular tar member')
            seen.add(name)
            record = expected[name]
            if member.size != record['bytes']:
                raise ValueError('Archive member size differs from the reviewed manifest')
            target = runtime.joinpath(*relative.parts).resolve()
            if target == runtime or not target.is_relative_to(runtime):
                raise ValueError('Asset target leaves runtime')
            if target.exists():
                if not target.is_file() or target.stat().st_size != member.size or digest_file(target) != record['sha256']:
                    raise ValueError('Existing target differs; preserved: ' + name)
                reused += 1
                continue
            _ensure_owned_parents(target.parent, runtime)
            temporary = target.with_name(target.name + '.importing-' + uuid.uuid4().hex)
            source = archive.extractfile(member)
            digest = hashlib.sha256()
            count = 0
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'wb') as output, source:
                while chunk := source.read(CHUNK):
                    output.write(chunk)
                    digest.update(chunk)
                    count += len(chunk)
            if count != record['bytes'] or digest.hexdigest() != record['sha256']:
                # Retain the failed import for inspection; no original is replaced.
                raise ValueError('Transferred asset content differs from manifest: ' + name)
            if os.name == 'posix' and os.geteuid() == 0:
                os.chown(temporary, 10001, 10001)
            if target.exists():
                raise ValueError('Target appeared concurrently; both files preserved')
            temporary.rename(target)
            restored += 1
    if seen != set(expected):
        raise ValueError('Archive omitted manifest members')
    return {'restored_files': restored, 'same_hash_files_reused': reused, 'verified_files': len(seen)}
