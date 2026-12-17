"""Synthetic deployment-guard tests. No production DB, Docker or remote calls."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(Path(__file__).parent)]
import yaml
from configure import configuration, write_new
from preflight import check_values
from snapshot_io import archive_assets, restore_assets, safe_member
from restore_snapshot import toc_has_trigram_extension, skip_existing_public_schema


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='research-server-synthetic-')
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def settings(self):
        return configuration('research.allowed-domain.org', 'owner@allowed-domain.org')

    def test_generate_private_unique_passwords_and_never_replace_configuration(self):
        first, second = self.settings(), self.settings()
        self.assertNotEqual(first['RT_POSTGRES_PASSWORD'], second['RT_POSTGRES_PASSWORD'])
        self.assertEqual(64, len(first['RT_POSTGRES_PASSWORD']))
        target = self.directory / '.env'
        write_new(target, first)
        before = target.read_bytes()
        with self.assertRaises(FileExistsError):
            write_new(target, second)
        self.assertEqual(before, target.read_bytes())

    def test_reject_shell_hostname_and_overlapping_runtime(self):
        for hostname in ('research.example.com', 'https://host.org', 'host.org;echo', '127.0.0.1', 'host..org'):
            with self.subTest(hostname=hostname), self.assertRaises(ValueError):
                configuration(hostname, 'a@host.org')
        with self.assertRaises(ValueError):
            configuration('research.allowed-domain.org', 'a@host.org', '/srv/runtime', '/srv/runtime/pg')

    def test_environment_injection_rejected_before_creating_file(self):
        target = self.directory / '.env'
        with self.assertRaises(ValueError):
            write_new(target, {'A': 'ok', 'B': 'bad\nEVIL=value'})
        self.assertFalse(target.exists())

    def test_proxy_and_preserved_path_boundaries(self):
        values = self.settings()
        self.assertTrue(check_values(values))
        for changes in ({'RT_CADDY_PROXY_IP': '8.8.8.8'}, {'RT_GATEWAY_IP': '172.29.90.2'},
                        {'RT_STORED_PATH_MAP': '{"D:/old":"/srv/research-runtime-evil/file"}'},
                        {'RT_STORED_PATH_MAP': '{"D:/old":"/srv/research-runtime/../other"}'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check_values(dict(values, **changes))

    def test_source_budget_timezone_and_locale_cannot_silently_change(self):
        values = self.settings()
        self.assertEqual('Asia/Shanghai', values['RT_DATABASE_TIMEZONE'])
        self.assertEqual('ISO, MDY', values['RT_DATABASE_DATESTYLE'])
        self.assertEqual('UTF8', values['RT_DATABASE_ENCODING'])
        self.assertEqual('C', values['RT_DATABASE_LOCALE'])
        for key, value in (('RT_DATABASE_TIMEZONE', 'UTC'), ('RT_DATABASE_DATESTYLE', 'ISO, DMY'),
                           ('RT_DATABASE_ENCODING', 'LATIN1'), ('RT_DATABASE_LOCALE', 'C.UTF-8')):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_values(dict(values, **{key: value}))

    def test_compose_only_https_proxy_publishes_ports_and_no_gateway_credentials(self):
        value = yaml.safe_load(Path(__file__).with_name('compose.yaml').read_text('utf-8'))
        services = value['services']
        published = {name for name, service in services.items() if service.get('ports')}
        self.assertEqual({'caddy'}, published)
        self.assertNotIn('RT_DATABASE_URL', services['gateway']['environment'])
        self.assertNotIn('RT_ANALYSIS_API_KEY', services['gateway']['environment'])
        self.assertIn(':ro', services['gateway']['volumes'][0])
        self.assertTrue(value['networks']['database']['internal'])
        self.assertEqual(['database', 'api_bridge'], services['api']['networks'])
        self.assertIn('18.6-bookworm', services['database']['image'])
        self.assertTrue(services['database']['volumes'][0].endswith(':/var/lib/postgresql'))
        self.assertIn('timezone=${RT_DATABASE_TIMEZONE:-Asia/Shanghai}', services['database']['command'])
        self.assertIn('datestyle=${RT_DATABASE_DATESTYLE:-ISO, MDY}', services['database']['command'])
        self.assertEqual('--encoding=${RT_DATABASE_ENCODING:-UTF8} --locale=${RT_DATABASE_LOCALE:-C}',
                         services['database']['environment']['POSTGRES_INITDB_ARGS'])
        self.assertEqual('${RT_DATABASE_TIMEZONE:-Asia/Shanghai}', services['api']['environment']['TZ'])

    def test_workers_are_explicitly_gated_until_cutover(self):
        services = yaml.safe_load(Path(__file__).with_name('compose.yaml').read_text('utf-8'))['services']
        for role in ('historical', 'normalization', 'fulltext', 'github', 'linking', 'incremental'):
            service = services[role]
            self.assertEqual(['workers'], service['profiles'])
            self.assertEqual(role, service['environment']['RT_WORKER_ROLE'])
            self.assertEqual(['python', 'stage_worker.py', '--role', role], service['command'])
            self.assertEqual('unless-stopped', service['restart'])
        self.assertEqual(['public'], services['caddy']['profiles'])

    def test_image_does_not_copy_whole_workspace_or_runtime(self):
        dockerfile = Path(__file__).with_name('Dockerfile').read_text('utf-8')
        ignore = Path(__file__).with_name('Dockerfile.dockerignore').read_text('utf-8')
        self.assertNotIn('COPY . .', dockerfile)
        self.assertIn('COPY --chown=10001:10001 rt_agent/', dockerfile)
        self.assertIn('**\n!requirements.txt', ignore)
        self.assertIn('**/.env', ignore)
        self.assertNotIn('!data', ignore)
        self.assertNotIn('!backups', ignore)

    def test_pg_trgm_definition_is_distinguished_from_comment_and_similar_name(self):
        self.assertTrue(toc_has_trigram_extension('2; 3079 16400 EXTENSION - pg_trgm'))
        self.assertFalse(toc_has_trigram_extension('3036; 0 0 COMMENT - EXTENSION pg_trgm'))
        self.assertFalse(toc_has_trigram_extension('2; 3079 16400 EXTENSION - pg_trgm_other owner'))

    def test_existing_public_schema_skip_preserves_all_other_toc_entries(self):
        toc = ('; archive header\n5; 2615 2200 SCHEMA - public pg_database_owner\n'
               '6; 2615 2201 SCHEMA - another owner\n'
               '7; 3079 16400 EXTENSION - pg_trgm owner\n'
               '10; 1259 16450 TABLE public evidence owner\n'
               '11; 0 16450 TABLE DATA public evidence owner\n'
               '12; 0 0 COMMENT - SCHEMA public pg_database_owner\n')
        filtered, omitted = skip_existing_public_schema(toc)
        self.assertEqual(['5; 2615 2200 SCHEMA - public pg_database_owner'], omitted)
        import re
        before = {m[1] for m in re.finditer(r'(?m)^(\d+);', toc)}
        after = {m[1] for m in re.finditer(r'(?m)^(\d+);', filtered)}
        self.assertEqual(before - {'5'}, after)
        self.assertIn('12; 0 0 COMMENT - SCHEMA public pg_database_owner', filtered)
        self.assertTrue(toc_has_trigram_extension(filtered))

    def test_ambiguous_public_schema_definitions_are_not_ignored(self):
        with self.assertRaises(ValueError):
            skip_existing_public_schema('5; 2615 2200 SCHEMA - public owner\n6; 2615 2201 SCHEMA - public owner\n')
        other = '6; 2615 2201 SCHEMA - public_other owner\n'
        self.assertEqual((other, []), skip_existing_public_schema(other))

    def source_assets(self):
        source = self.directory / 'source'
        (source / 'data/raw').mkdir(parents=True)
        (source / 'source-archives/raw').mkdir(parents=True)
        (source / 'data/raw/a').write_bytes(b'SYNTHETIC immutable original body')
        (source / 'source-archives/raw/b').write_bytes(b'SYNTHETIC archive body')
        (source / 'private/share-login').mkdir(parents=True)
        (source / 'private/share-login/auth.json').write_text('{"test_only":"SYNTHETIC hash"}')
        (source / 'private/share-login/VIEWER-CREDENTIALS.txt').write_text('SYNTHETIC plaintext password excluded')
        (source / 'data/service').mkdir()
        (source / 'data/service/runtime.json').write_text('{"SYNTHETIC": "old PID"}')
        return source

    def test_asset_roundtrip_keeps_bytes_and_excludes_plain_password_old_host(self):
        source = self.source_assets()
        archive = self.directory / 'assets.tar'
        manifest = archive_assets(source, archive)
        self.assertFalse(manifest['changed_during_export'])
        names = {row['path'] for row in manifest['files']}
        self.assertNotIn('private/share-login/VIEWER-CREDENTIALS.txt', names)
        self.assertNotIn('data/service/runtime.json', names)
        target = self.directory / 'target'
        result = restore_assets(archive, manifest['files'], target)
        self.assertEqual(3, result['verified_files'])
        self.assertEqual((source / 'data/raw/a').read_bytes(), (target / 'data/raw/a').read_bytes())
        repeated = restore_assets(archive, manifest['files'], target)
        self.assertEqual(3, repeated['same_hash_files_reused'])

    def test_existing_different_data_is_never_overwritten(self):
        source = self.source_assets()
        archive = self.directory / 'assets.tar'
        manifest = archive_assets(source, archive)
        target = self.directory / 'target'
        (target / 'data/raw').mkdir(parents=True)
        original = target / 'data/raw/a'
        original.write_bytes(b'Existing user data must remain')
        with self.assertRaises(ValueError):
            restore_assets(archive, manifest['files'], target)
        self.assertEqual(b'Existing user data must remain', original.read_bytes())

    def test_unsafe_tar_names_and_links_are_rejected(self):
        for name in ('../escape', '/data/file', 'data/../private/file', 'data\\file', 'D:/private', 'private/other'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_member(name)
        archive = self.directory / 'link.tar'
        with tarfile.open(archive, 'w') as target:
            info = tarfile.TarInfo('data/link')
            info.type, info.linkname = tarfile.SYMTYPE, '/etc/passwd'
            target.addfile(info)
        records = [{'path': 'data/link', 'bytes': 0, 'sha256': hashlib.sha256(b'').hexdigest()}]
        with self.assertRaises(ValueError):
            restore_assets(archive, records, self.directory / 'target')

    def test_asset_content_mismatch_retains_failure_and_does_not_publish_target(self):
        archive = self.directory / 'bad.tar'
        with tarfile.open(archive, 'w') as target:
            info = tarfile.TarInfo('data/raw/a')
            info.size = 3
            target.addfile(info, io.BytesIO(b'BAD'))
        records = [{'path': 'data/raw/a', 'bytes': 3, 'sha256': hashlib.sha256(b'YES').hexdigest()}]
        runtime = self.directory / 'target'
        with self.assertRaises(ValueError):
            restore_assets(archive, records, runtime)
        self.assertFalse((runtime / 'data/raw/a').exists())
        self.assertEqual(1, len(list((runtime / 'data/raw').glob('a.importing-*'))))


if __name__ == '__main__':
    unittest.main(verbosity=2)
