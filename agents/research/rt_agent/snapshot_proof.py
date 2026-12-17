"""Pure archive/record receipt checks shared by both normalization paths.

The caller loads an asset from bulk_snapshot_assets. Source metadata cannot
provide its own receipt. No file, database or network operations occur here.
"""
import re
from datetime import datetime

SOURCE = 'arxiv_official_kaggle_snapshot'
SOURCE_URL = 'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310'
MEMBER = 'arxiv-metadata-oai-snapshot.json'


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).tzinfo is not None
    except (ValueError, TypeError):
        return False


def complete_receipt(asset):
    if not isinstance(asset, dict) or not isinstance(asset.get('source_manifest'), dict):
        return False
    manifest = asset['source_manifest']
    return bool(asset.get('state') == 'verified' and _timestamp(asset.get('verified_at'))
                and _sha(asset.get('archive_sha256'))
                and isinstance(asset.get('archive_bytes'), int) and asset['archive_bytes'] > 0
                and asset['archive_bytes'] == manifest.get('expected_archive_bytes')
                and asset.get('downloaded_bytes') == asset['archive_bytes']
                and isinstance(asset.get('member_uncompressed_bytes'), int) and asset['member_uncompressed_bytes'] > 0
                and asset['member_uncompressed_bytes'] == manifest.get('expected_member_bytes')
                and isinstance(asset.get('member_crc32'), int) and 0 <= asset['member_crc32'] <= 0xffffffff
                and asset.get('member_name') == manifest.get('member_name') == MEMBER
                and manifest.get('dataset') == 'Cornell-University/arxiv' and manifest.get('dataset_version') == 310
                and manifest.get('source_url') == SOURCE_URL)


def validated_snapshot_receipt(metadata, asset):
    """Require complete DB integrity receipt plus matching record/version proof."""
    if not isinstance(metadata, dict) or not complete_receipt(asset):
        return False
    if (metadata.get('metadata_source') != SOURCE or metadata.get('snapshot_asset_id') != asset.get('id')
            or metadata.get('archive_sha256') != asset['archive_sha256']
            or metadata.get('source_url') != asset['source_manifest']['source_url']):
        return False
    locator = metadata.get('metadata_locator')
    if not isinstance(locator, dict):
        return False
    if (locator.get('snapshot_asset_id') != asset['id'] or locator.get('archive_sha256') != asset['archive_sha256']
            or locator.get('member') != asset['member_name']
            or not isinstance(locator.get('line_number'), int) or locator['line_number'] <= 0
            or not isinstance(locator.get('member_byte_offset'), int) or locator['member_byte_offset'] < 0
            or not isinstance(locator.get('raw_record_bytes'), int) or locator['raw_record_bytes'] <= 0
            or locator['member_byte_offset'] + locator['raw_record_bytes'] > asset['member_uncompressed_bytes']
            or not _sha(locator.get('raw_record_sha256'))):
        return False
    versions = metadata.get('version_history') or []
    if not isinstance(versions, list):
        return False
    for version in versions:
        if not isinstance(version, dict):
            return False
        proof = version.get('locator')
        if (version.get('source_url') != metadata['source_url'] or not isinstance(proof, dict)
                or any(proof.get(key) != value for key, value in locator.items())
                or proof.get('field') != 'versions.created' or proof.get('version') != version.get('version')):
            return False
    return True
