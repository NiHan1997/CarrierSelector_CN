"""RC4 source freeze and local-only build regression tests."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build_native
from tools.find_update_pair import search


class SourceManifestTests(unittest.TestCase):
    def test_exact_hash_and_tamper(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            target=root/'source.py'
            target.write_bytes(b'original')
            digest=hashlib.sha256(target.read_bytes()).hexdigest()
            (root/'RC4-SHA256.txt').write_text(f'{digest}  source.py\n')
            self.assertEqual(build_native.read_source_manifest(root,'RC4-SHA256.txt'),{'source.py':digest})
            target.write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError,'source/resource differs'):
                build_native.read_source_manifest(root,'RC4-SHA256.txt')

    def test_unsafe_duplicate_empty_and_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            target=root/'source.py'
            target.write_bytes(b'original')
            digest=hashlib.sha256(target.read_bytes()).hexdigest()
            manifest=root/'RC4-SHA256.txt'
            line=f'{digest}  source.py\n'
            for data in ('',line+line,f'{digest}  ../source.py\n',f'{digest}  {target}\n'):
                manifest.write_text(data)
                with self.assertRaises(RuntimeError):
                    build_native.read_source_manifest(root,'RC4-SHA256.txt')
            try:
                (root/'alias.py').symlink_to(target)
            except OSError:
                return
            manifest.write_text(f'{digest}  alias.py\n')
            with self.assertRaisesRegex(RuntimeError,'unsafe source'):
                build_native.read_source_manifest(root,'RC4-SHA256.txt')

    def test_distribution_denied_before_build(self):
        with patch('sys.argv',['build_native.py']), patch.object(build_native,'run') as run:
            with self.assertRaises(SystemExit) as exc:
                build_native.main()
            self.assertEqual(exc.exception.code,2)
            run.assert_not_called()

    def test_missing_cache_is_read_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch('carrier_cdn.discovery.request_json',side_effect=AssertionError('network forbidden')):
                self.assertEqual(search(root/'cache',root/'catalog'),[])
            self.assertEqual(list(root.iterdir()),[])
