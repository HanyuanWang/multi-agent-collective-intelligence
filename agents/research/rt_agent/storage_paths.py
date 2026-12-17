"""Read historic storage paths through explicit mount aliases.

Mapping never changes a database value, evidence locator, or file. Deployments
may set RT_STORED_PATH_MAP to a JSON object whose Windows directory prefixes
point at absolute native mount roots. Unmapped Windows paths fail on POSIX.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re


def _text(value):
    value = os.fspath(value)
    if not isinstance(value, str):
        raise TypeError('Stored paths must be text paths')
    if any(ord(character) < 32 for character in value):
        raise ValueError('Stored path contains a control character')
    return value


def _windows(value):
    return bool(re.match(r'^[A-Za-z]:', value)) or value.startswith(('\\\\', '//'))


def _parts(value):
    parts = value.replace('\\', '/').split('/')
    if any(part in ('.', '..') for part in parts):
        raise ValueError('Stored paths cannot contain dot traversal components')
    return parts


def _configuration(mappings=None, *, native_os=None):
    native_os = native_os or os.name
    if mappings is None:
        raw = os.environ.get('RT_STORED_PATH_MAP', '')
        if len(raw) > 32768:
            raise ValueError('RT_STORED_PATH_MAP is too large')
        try:
            mappings = json.loads(raw) if raw else {}
        except ValueError as error:
            raise ValueError('RT_STORED_PATH_MAP must be a JSON directory map') from error
    if not isinstance(mappings, dict) or len(mappings) > 64:
        raise ValueError('RT_STORED_PATH_MAP must be a bounded JSON directory map')
    entries = []
    seen = set()
    for source, target in mappings.items():
        if not isinstance(source, str) or not isinstance(target, str):
            raise ValueError('Stored path aliases must map text directory paths')
        _text(source); _text(target); _parts(source); _parts(target)
        source = source.replace('\\', '/').rstrip('/')
        original = PureWindowsPath(source)
        if (not original.is_absolute() or source.startswith('//') or
                not re.match(r'^[A-Za-z]:/', source) or len(original.parts) < 2):
            raise ValueError('Stored path source must be a specific absolute Windows directory')
        destination = PureWindowsPath(target) if native_os == 'nt' else PurePosixPath(target)
        if (not destination.is_absolute() or target.startswith('//') or
                (native_os != 'nt' and ('\\' in target or re.match(r'^[A-Za-z]:', target)))):
            raise ValueError('Stored path target must be an absolute native mount directory')
        key = source.casefold()
        if key in seen:
            raise ValueError('Stored path source is configured more than once')
        seen.add(key)
        entries.append((source, target))
    return sorted(entries, key=lambda item: len(item[0]), reverse=True)


def _rewrite(value, mappings=None, *, native_os=None):
    """Pure lexical mapping, separated so POSIX behavior is testable on Windows."""
    native_os = native_os or os.name
    value = _text(value)
    entries = _configuration(mappings, native_os=native_os)
    # A preserved native Windows pathname may include a normalized same-file
    # alias (for example nested/../review.json). Existing per-caller realpath
    # allowlists authenticate it. Do not change that behavior without a map.
    if native_os == 'nt' and not entries:
        return value, None
    if not _windows(value):
        return value, None
    _parts(value)
    path = value.replace('\\', '/')
    original = PureWindowsPath(value)
    if (not original.is_absolute() or path.startswith('//') or
            not re.match(r'^[A-Za-z]:/', path)):
        raise ValueError('UNC, device, and drive-relative stored paths are unsupported')
    lowered = path.casefold()
    for source, target in entries:
        if lowered == source.casefold() or lowered.startswith(source.casefold() + '/'):
            suffix = path[len(source):].lstrip('/')
            if ':' in suffix:
                raise ValueError('Stored path suffix contains a drive separator')
            destination = PureWindowsPath(target) if native_os == 'nt' else PurePosixPath(target)
            return str(destination.joinpath(*[part for part in suffix.split('/') if part])), target
    if native_os != 'nt':
        raise ValueError('Unmapped Windows stored path; configure RT_STORED_PATH_MAP before migration')
    return value, None


def stored_path(value):
    """Return a native access path; the caller retains the original provenance.

    Existing Windows installations without aliases keep their path semantics.
    A mapped path is checked after symlink resolution, including before writes.
    Existing raw/acceptance/archive allowlists remain required at each caller.
    """
    rewritten, target = _rewrite(value)
    path = Path(rewritten)
    if target is not None:
        root = Path(target).resolve()
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError('Mapped stored path escapes its configured mount root')
    return path


def bulk_root():
    """Preserve the Windows archive location; use an explicit/native POSIX root."""
    configured = os.getenv('RT_BULK_DIR') or os.getenv('RT_BULK_SNAPSHOT_DIR')
    if configured:
        return stored_path(configured)
    legacy = 'D:/ResearchTechnologyIntelligenceData/bulk-snapshots'
    if os.name == 'nt':
        return stored_path(legacy)
    try:
        return stored_path(legacy)
    except ValueError as error:
        if not str(error).startswith('Unmapped Windows stored path;'):
            raise
    directory = stored_path(os.getenv('RT_DATA_DIR', Path(__file__).resolve().parents[1] / 'data'))
    return directory / 'bulk-snapshots'
