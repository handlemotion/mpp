import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from mpp_package import MissingAssets, package, publish_archive


class PackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.destination = self.root / 'shot.zip'

    def write(self, name, content='data'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def test_portable_project_preserves_render_settings_and_texture_families(self):
        self.write('workspace.mel', 'workspace -fr "sourceImages" "assets";')
        for number in ('1001', '1002'):
            self.write(f'assets/skin.{number}.png')
        for number in ('001', '002'):
            self.write(f'assets/eyes.{number}.png')
        self.write('scenes/ref/set.ma', f'''createNode file -n "skin";
    setAttr ".uvt" 3;
    setAttr ".ftn" -type "string" "{(self.root / 'assets/skin.<UDIM>.png').as_posix()}";
''')
        self.write('scenes/ref/rig.ma', 'file -rdi 1 -ns "set" "set.ma";\n')
        settings = 'createNode renderGlobals -n "defaultRenderGlobals";\n    setAttr ".fs" 96;\n'
        original = '''file -r -ns "rig" "scenes/ref/rig.ma";
createNode file -n "eyes";
    setAttr ".ufe" yes;
    setAttr ".ftn" -type "string" "eyes.001.png";
''' + settings
        scene = self.write('scenes/shot.ma', original)

        _, entry, missing = package(scene, self.destination)

        self.assertEqual(scene.read_text(), original)
        self.assertEqual(missing, [])
        with zipfile.ZipFile(self.destination) as archive:
            names = archive.namelist()
            self.assertIsNone(archive.testzip())
            self.assertIn('workspace.mel', names)
            self.assertIn('scenes/refs/rig.ma', names)
            self.assertIn('scenes/refs/set.ma', names)
            self.assertIn('sourceimages/assets/skin.1002.png', names)
            self.assertIn('sourceimages/assets/eyes.002.png', names)
            self.assertIn('"scenes/refs/rig.ma"', archive.read(entry).decode())
            self.assertIn(settings, archive.read(entry).decode())
            self.assertIn('"sourceimages/assets/skin.1001.png"', archive.read('scenes/refs/set.ma').decode())

    def test_missing_media_requires_opt_in_and_existing_zip_is_preserved(self):
        scene = self.write('shot.ma', 'createNode file -n "texture";\n'
                                      '    setAttr ".ftn" -type "string" "missing.png";\n')
        with self.assertRaises(MissingAssets):
            package(scene, self.destination)
        self.assertFalse(self.destination.exists())
        package(scene, self.destination, allow_missing=True)
        with zipfile.ZipFile(self.destination) as archive:
            self.assertIn(b'missing.png', archive.read('MISSING-ASSETS.txt'))
        with self.assertRaises(FileExistsError):
            package(scene, self.destination)

    def test_publish_when_filesystem_does_not_support_hardlinks(self):
        staged = self.write('staged.zip')
        with patch.object(type(staged), 'hardlink_to', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
            publish_archive(staged, self.destination)
            with self.assertRaises(FileExistsError):
                publish_archive(staged, self.destination)
        self.assertEqual(self.destination.read_text(), 'data')
