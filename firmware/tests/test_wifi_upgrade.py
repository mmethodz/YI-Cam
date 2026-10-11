"""Offline checks for the explicit stock/local01 -> wifi01 installation sources."""
import copy
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import wifi_install as wifi
from workshop import digest, read_profile
from test_inspection import filesystem


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.target = read_profile('ak3918e-local01-wifi01')
        self.installed = read_profile('ak3918e-local01')

    def test_stock_installations_keep_original_expectations(self):
        for name in ('ak3918e-local01', 'ak3918e-local02', 'ak3918e-local01-wifi01'):
            with self.subTest(name=name):
                profile = read_profile(name)
                source = wifi.installation_source(profile, profile['source_version'])
                self.assertEqual(source['profile'], 'stock')
                self.assertEqual(source['squashfs_sha256'], profile['source_squashfs_sha256'])
                self.assertEqual(source['binaries'], {s['path']: s['source_sha256'] for s in profile['binaries']})

    def test_only_explicit_local01_upgrade_uses_result_fingerprints(self):
        source = wifi.installation_source(self.target, self.installed['target_version'])
        self.assertEqual(source['profile'], 'ak3918e-local01')
        self.assertEqual(source['firmware'], self.installed['target_version'])
        self.assertEqual(source['squashfs_sha256'], 'a89b926739ef5ca15794569188aed59a3464abb048cc5836dce3d826a25efe91')
        self.assertEqual(source['binaries'], {s['path']: s['result_sha256'] for s in self.installed['binaries']})

    def test_unknown_version_downgrade_reflash_and_keyless_switch_rejected(self):
        local02 = read_profile('ak3918e-local02')
        for target, version in ((self.target, 'unrecognized'), (self.target, self.target['target_version']),
                                (self.installed, self.target['target_version']),
                                (local02, self.installed['target_version']),
                                (self.target, local02['target_version'])):
            with self.subTest(target=target['id'], version=version):
                with self.assertRaisesRegex(ValueError, 'not an approved installation source'):
                    wifi.installation_source(target, version)

    def test_upgrade_profile_must_have_same_stock_ancestry(self):
        for field in ('id', 'target_version', 'source_version', 'source_squashfs_sha256'):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.installed); changed[field] = 'unexpected'
                with patch.object(wifi, 'read_profile', return_value=changed), self.assertRaises(ValueError):
                    wifi.installation_source(self.target, self.installed['target_version'])
        changed = copy.deepcopy(self.installed); changed['binaries'][0]['source_sha256'] = '0' * 64
        with patch.object(wifi, 'read_profile', return_value=changed), self.assertRaisesRegex(ValueError, 'binary sources'):
            wifi.installation_source(self.target, self.installed['target_version'])


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.target = read_profile('ak3918e-local01-wifi01')
        self.installed = read_profile('ak3918e-local01')
        self.stock_files, self.installed_files = {}, {}
        for source, target in zip(self.installed['binaries'], self.target['binaries'], strict=True):
            self.assertEqual(source['path'], target['path'])
            path = '/usr/' + source['path']
            self.stock_files[path] = ('stock ' + path).encode()
            self.installed_files[path] = ('local01 ' + path).encode()
            source['source_sha256'] = target['source_sha256'] = digest(self.stock_files[path])
            source['result_sha256'] = digest(self.installed_files[path])
        self.files = {
            '/usr/fw_version': (self.installed['target_version'] + '\n').encode(),
            '/proc/cpuinfo': wifi.raw.BOARD.encode(), '/sys/class/mtd/mtd0/type': b'nor\n',
            '/sys/class/mtd/mtd0/size': str(wifi.raw.FLASH_BYTES).encode(),
            '/proc/mtd': b'mtd5: 002f5000 00001000 "B"\n',
            '/bin/busybox': b'fixture busybox', '/sbin/updater': b'fixture updater',
            '/usr/sbin/update.sh': b'fixture update script',
            '/sys/class/net/wlan0/address': b'00:11:22:33:44:55\n',
            '/proc/meminfo': b'MemFree: 32768 kB\nBuffers: 1024 kB\nCached: 1024 kB\n',
            **self.installed_files,
        }

    def preflight(self, *, staged=False):
        ftp = Mock()
        with patch.object(wifi, 'read_profile', return_value=self.installed), \
             patch.object(wifi, 'get', side_effect=lambda ftp, path, *args: self.files[path]), \
             patch.object(wifi, 'absent', return_value=not staged), \
             patch.object(wifi.raw, 'BUSYBOX_SHA256', digest(self.files['/bin/busybox'])), \
             patch.object(wifi, 'UPDATER_SHA', digest(self.files['/sbin/updater'])), \
             patch.object(wifi, 'SCRIPT_SHA', digest(self.files['/usr/sbin/update.sh'])):
            try:
                return wifi.preflight(ftp, self.target)
            finally:
                ftp.storbinary.assert_not_called(); ftp.rename.assert_not_called(); ftp.delete.assert_not_called()

    def test_local01_preflight_pins_all_installed_binaries(self):
        identity, _, _ = self.preflight()
        self.assertEqual(identity['source_profile'], 'ak3918e-local01')
        self.assertEqual(identity['firmware'], self.installed['target_version'])
        self.assertEqual(identity['source_squashfs_sha256'], 'a89b926739ef5ca15794569188aed59a3464abb048cc5836dce3d826a25efe91')

    def test_stock_preflight_still_accepts_stock_binaries(self):
        self.files.update(self.stock_files)
        self.files['/usr/fw_version'] = (self.target['source_version'] + '\n').encode()
        identity, _, _ = self.preflight()
        self.assertEqual(identity['source_profile'], 'stock')
        self.assertEqual(identity['source_squashfs_sha256'], self.target['source_squashfs_sha256'])

    def test_matching_version_cannot_hide_mixed_or_modified_binaries(self):
        for path in self.installed_files:
            with self.subTest(path=path):
                before = self.files[path]
                try:
                    self.files[path] = self.stock_files[path]
                    with self.assertRaisesRegex(ValueError, 'Live binary differs'):
                        self.preflight()
                    self.files[path] = before + b'changed'
                    with self.assertRaisesRegex(ValueError, 'Live binary differs'):
                        self.preflight()
                finally:
                    self.files[path] = before

    def test_board_partition_and_staging_guards_remain_required(self):
        for path, wrong in (('/proc/cpuinfo', b'other board'), ('/sys/class/mtd/mtd0/type', b'nand'),
                            ('/sys/class/mtd/mtd0/size', b'16777216'), ('/proc/mtd', b'wrong partition map')):
            with self.subTest(path=path):
                before = self.files[path]
                try:
                    self.files[path] = wrong
                    with self.assertRaises(ValueError): self.preflight()
                finally:
                    self.files[path] = before
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.preflight(staged=True)


def flash_fixture():
    data = bytearray(wifi.raw.FLASH_BYTES)
    image = filesystem()
    data[0x2b3000:0x2b3000 + len(image)] = image
    kernel = b'fixture kernel payload'
    header = bytearray(64)
    struct.pack_into('>7I', header, 0, 0x27051956, 0, 0, len(kernel), 0, 0, zlib.crc32(kernel))
    struct.pack_into('>I', header, 4, zlib.crc32(header))
    data[0x31000:0x31040] = header
    data[0x31040:0x31040 + len(kernel)] = kernel
    return data, digest(image[:struct.unpack_from('<Q', image, 40)[0]])


class BackupTests(unittest.TestCase):
    def validate(self, first, second, expected):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'mtd0-full-pass1.bin').write_bytes(first)
            (path / 'mtd0-full-pass2.bin').write_bytes(second)
            return wifi.validate_backup(path, expected)

    def test_installed_image_hash_is_required_in_both_complete_backups(self):
        data, expected = flash_fixture()
        self.assertEqual(self.validate(data, data, expected), data)
        with self.assertRaisesRegex(ValueError, 'approved installation source'):
            self.validate(data, data, '0' * 64)
        with self.assertRaisesRegex(ValueError, 'Incomplete fresh backup'):
            self.validate(data, data[:-1], expected)

    def test_only_mutable_c_may_differ_between_backup_passes(self):
        data, expected = flash_fixture(); second = bytearray(data)
        second[0x5a8000] ^= 1
        self.validate(data, second, expected)
        second[0x5b8000] ^= 1
        with self.assertRaisesRegex(ValueError, 'outside mutable C'):
            self.validate(data, second, expected)

    def test_squashfs_extent_and_kernel_crc_guards_remain_required(self):
        data, expected = flash_fixture()
        for used in (0, 95, 0x2f5001, (1 << 64) - 1):
            with self.subTest(used=used):
                broken = bytearray(data); struct.pack_into('<Q', broken, 0x2b3000 + 40, used)
                with self.assertRaisesRegex(ValueError, 'Invalid backup application SquashFS'):
                    self.validate(broken, broken, expected)
        broken = bytearray(data); broken[0x31040] ^= 1
        with self.assertRaisesRegex(ValueError, 'kernel checksum'):
            self.validate(broken, broken, expected)


if __name__ == '__main__':
    unittest.main()
