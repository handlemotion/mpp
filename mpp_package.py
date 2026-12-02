"""Portable Maya ASCII ZIPs. Run as a CLI or install the shelf button with install_mpp.py.

The bundled scene and its .ma references keep their saved render settings.
The recipient extracts the ZIP, sets its root as the Maya project, and opens
the shot in scenes/. Supports Maya file textures, UDIMs, file/image-plane
sequences, audio, and nested .ma references. External plugin-specific graphs,
binary references, and caches with their own dependency trees need separate review.
"""

import argparse
from collections import defaultdict
import errno
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from threading import Thread
import zipfile

QUOTED = r'"((?:\\.|[^"\\])*)"'
REF = re.compile(r'(?m)^file[ \t]+-r(?:di)?\s(?:[^";]|"(?:\\.|[^"\\])*")*;')
NODE = re.compile(r'(?m)^createNode (\S+)[^\n]*\n(?:[ \t][^\n]*\n)*')
ASSET = re.compile(
    r'(?m)^[ \t]*setAttr\s+"\.(ftn|fileTextureName|imn|imageName|f|af)"'
    r'\s+-type\s+"string"\s+' + QUOTED + r'\s*;'
)
TILE = re.compile(r'<UDIM>|<UVTILE>', re.I)
NUMBER = re.compile(r'(?<!\d)(\d+)(?=\.[^.]+$)')
INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = re.compile(r'(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)')
_packaging = False
WORKSPACE = {
    'scene': 'scenes', 'mayaAscii': 'scenes', 'sourceImages': 'sourceimages',
    'audio': 'sound', 'sound': 'sound', 'images': 'images',
}


class MissingAssets(ValueError):
    def __init__(self, items):
        self.items = items
        super().__init__('Missing assets:\n' + '\n'.join(items))


def clean(name):
    name = INVALID.sub('_', name).rstrip('. ') or '_'
    return '_' + name if RESERVED.match(name) else name


def normalize(token):
    return token.replace('\\\\', '/').replace('\\', '/')


def enabled(block, *names):
    options = '|'.join(map(re.escape, names))
    return bool(re.search(r'(?m)^\s*setAttr "\.(?:' + options + r')"\s+(?:yes|on|1);', block))


def members(candidate, kind):
    name = candidate.name
    tile = TILE.search(name)
    start = end = None
    if tile:
        start, end = tile.span()
        number = r'1\d{3}' if tile[0].lower() == '<udim>' else r'u\d+_v\d+'
    elif kind:
        digits = NUMBER.search(name)
        if digits:
            start, end = digits.span()
            number = r'1\d{3}' if kind == 'udim' else r'\d{%d}' % len(digits[0])
        elif kind == 'udim':
            uv = re.search(r'u\d+_v\d+(?=\.[^.]+$)', name)
            if uv:
                start, end = uv.span()
                number = r'u\d+_v\d+'
    if start is None:
        return (candidate, [candidate]) if candidate.is_file() else (None, [])
    match = re.compile(re.escape(name[:start]) + number + re.escape(name[end:]), re.I)
    siblings = sorted(p for p in candidate.parent.iterdir() if p.is_file() and match.fullmatch(p.name)) if candidate.parent.is_dir() else []
    if candidate.is_file():
        return candidate, siblings or [candidate]
    if tile and siblings:
        # Maya derives the UDIM pattern from a real tile on reopen.
        return siblings[0], siblings
    return None, []


class Package:
    def __init__(self, project):
        self.project = project
        self.rules = dict(re.findall(
            r'(?m)^\s*workspace\s+-fr\s+"([^"]+)"\s+"([^"]*)"',
            (project / 'workspace.mel').read_text(errors='replace'),
        )) if (project / 'workspace.mel').is_file() else {}
        self.assets = {}
        self.scenes = {}
        self.scene_names = {}
        self.folders = {}
        self.claimed = set()
        self.missing = []
        self.relinked = {}
        self.project_index = None

    def unique(self, parent, name):
        candidate = PurePosixPath(parent, clean(name))
        target = candidate
        i = 2
        while str(target).casefold() in self.claimed:
            target = candidate.with_name(f'{candidate.stem}_{i}{candidate.suffix}')
            i += 1
        self.claimed.add(str(target).casefold())
        return str(target)

    def resolve(self, owner, path, rule, kind=None):
        path = Path(normalize(path)).expanduser()
        if path.is_absolute():
            candidates = [path]
        elif re.match(r'^[a-zA-Z]:', str(path)) and not path.is_absolute():
            candidates = []
        else:
            candidates = [self.project / path, owner.parent / path]
            if self.rules.get(rule):
                candidates.append(self.project / self.rules[rule] / path)
        for candidate in dict.fromkeys(candidates):
            hit, family = members(candidate, kind)
            if hit is not None:
                return hit.resolve(), [p.resolve() for p in family]
        return None, []

    def find_local(self, token, kind):
        # Recover a moved input only when there is one exact filename match in the project.
        name = PurePosixPath(normalize(token)).name
        if TILE.search(name):
            return None, []
        if self.project_index is None:
            self.project_index = defaultdict(list)
            for directory, folders, files in os.walk(self.project):
                folders[:] = [f for f in folders if not f.startswith('.') and
                              f not in {'images', 'renderData', 'autosave', 'backup'}]
                for file in files:
                    self.project_index[file].append(Path(directory) / file)
        hits = self.project_index.get(name, ())
        if len(hits) != 1:
            return None, []
        hit, family = members(hits[0], kind)
        return hit, family

    def asset(self, owner, token, category, rule, kind):
        hit, family = self.resolve(owner, token, rule, kind)
        if not hit:
            hit, family = self.find_local(token, kind)
            if hit:
                self.relinked[owner.name, PurePosixPath(normalize(token)).name] = hit
        if not hit:
            name = PurePosixPath(normalize(token)).name
            self.missing.append(f'{owner.name}: {name}')
            return self.unique(category + '/_missing', name)
        # A family shares one destination directory and keeps its frame/tile filenames.
        key = (category, hit.parent)
        if key not in self.folders:
            self.folders[key] = self.unique(category, hit.parent.name)
        parent = self.folders[key]
        for item in family:
            if (category, item) not in self.assets:
                self.assets[category, item] = self.unique(parent, item.name)
        return self.assets[category, hit]

    def scene(self, source, main=False):
        if source in self.scene_names:
            return self.scene_names[source]
        if source.suffix.lower() != '.ma':
            raise ValueError(f'Save {source.name} as Maya ASCII (.ma) before packaging.')
        name = self.unique('scenes' if main else 'scenes/refs', source.name)
        self.scene_names[source] = name
        original = source.read_bytes().decode('utf-8', errors='surrogateescape')

        def reference(match):
            path = list(re.finditer(QUOTED, match[0]))[-1]
            ref, _ = self.resolve(source, path[1], 'scene')
            if not ref:
                raise ValueError(f'Missing reference in {source.name}: {normalize(path[1])}')
            return match[0][:path.start(1)] + self.scene(ref) + match[0][path.end(1):]

        # Resolve references from the actual file commands, including deferred and nested references.
        text = REF.sub(reference, original)
        indexed_assets = {'file': ('sourceimages', 'sourceImages'),
                          'imagePlane': ('sourceimages', 'sourceImages'),
                          'audio': ('sound', 'audio'),
                          'timeEditorClip': ('sound', 'audio')}

        def node(match):
            node_type, block = match[1], match[0]
            if node_type not in indexed_assets:
                return block
            category, rule = indexed_assets[node_type]
            kind = 'sequence' if enabled(block, 'ufe', 'useFrameExtension') else None
            if re.search(r'(?m)^\s*setAttr "\.(?:uvt|uvTilingMode)"\s+[123];', block):
                kind = 'udim'

            def rewrite(path):
                token = path[2]
                if not Path(normalize(token)).suffix:
                    return path[0]
                target = self.asset(source, token, category, rule, kind)
                start, end = path.span(2)
                return block[path.start():start] + target + block[end:path.end()]

            return ASSET.sub(rewrite, block)

        text = NODE.sub(node, text)
        self.scenes[name] = text.encode('utf-8', errors='surrogateescape')
        return name

    def write(self, scene, destination, allow_missing=False):
        entry = self.scene(scene, main=True)
        missing = sorted(set(self.missing))
        if missing and not allow_missing:
            raise MissingAssets(missing)
        workspace = ''.join(f'workspace -fr "{key}" "{value}";\n' for key, value in WORKSPACE.items())
        readme = f'Extract this ZIP. In Maya, use File > Set Project on the extracted folder.\nOpen {entry}.\nRender settings are copied as saved.\n'
        if missing:
            readme += 'Review MISSING-ASSETS.txt before rendering.\n'
        # Exclusive publication prevents replacing a newer ZIP if two jobs use the same name.
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.maya-package-') as temporary:
            archive = Path(temporary) / 'package.zip'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=2) as out:
                out.writestr('workspace.mel', workspace)
                out.writestr('START-HERE.txt', readme)
                if missing:
                    out.writestr('MISSING-ASSETS.txt', '\n'.join(missing) + '\n')
                if self.relinked:
                    out.writestr('RELINKED-ASSETS.txt', '\n'.join(
                        f'{owner}: {name} -> {asset.relative_to(self.project)}'
                        for (owner, name), asset in sorted(self.relinked.items())
                    ) + '\n')
                for name, data in self.scenes.items():
                    out.writestr(name, data)
                for (_, asset), name in self.assets.items():
                    out.write(asset, name)
            with zipfile.ZipFile(archive) as check:
                bad = check.testzip()
                if bad is not None:
                    raise ValueError(f'ZIP verification failed for {bad}')
            publish_archive(archive, destination)
        return entry, missing


def publish_archive(archive, destination):
    try:
        destination.hardlink_to(archive)
    except OSError as error:
        # Filesystems such as exFAT cannot create hard links. Claim the name
        # exclusively before replacing the placeholder with the verified ZIP.
        if error.errno not in (errno.EPERM, errno.ENOSYS, errno.ENOTSUP, errno.EXDEV):
            raise
        with destination.open('xb'):
            pass
        try:
            archive.replace(destination)
        except OSError:
            destination.unlink()
            raise


def package(scene, destination, project=None, allow_missing=False):
    scene = Path(scene).resolve(strict=True)
    destination = Path(destination).expanduser().absolute()
    if destination.suffix.lower() != '.zip':
        destination = destination.with_name(destination.name + '.zip')
    if destination.exists():
        raise FileExistsError(f'Choose a new ZIP name: {destination}')
    root = Path(project).resolve(strict=True) if project else next(
        (parent for parent in scene.parents if (parent / 'workspace.mel').is_file()), scene.parent
    )
    entry, missing = Package(root).write(scene, destination, allow_missing)
    return destination, entry, missing


def package_current_scene():
    import maya.cmds as cmds
    import maya.utils

    global _packaging
    if _packaging:
        cmds.warning('A portable ZIP is already being built.')
        return
    scene = cmds.file(query=True, sceneName=True)
    if not scene or Path(scene).suffix.lower() != '.ma' or cmds.file(query=True, modified=True):
        cmds.confirmDialog(title='Portable Package', message='Save your Maya ASCII scene before packaging.', button=['OK'])
        return
    destination = cmds.fileDialog2(fileMode=0, dialogStyle=2, caption='Save Portable Maya ZIP',
                                   startingDirectory=str(Path(scene).parent), fileFilter='ZIP (*.zip)')
    if not destination:
        return
    workspace = Path(cmds.workspace(query=True, rootDirectory=True))
    project = workspace if (workspace / 'workspace.mel').is_file() else None

    def finished(result, error):
        global _packaging
        _packaging = False
        if isinstance(error, MissingAssets):
            print(str(error))
            summary = '\n'.join(error.items[:10])
            if len(error.items) > 10:
                summary += f'\n… plus {len(error.items) - 10} more. See Script Editor.'
            choice = cmds.confirmDialog(title='Missing Assets', message=summary,
                                        button=['Cancel', 'Package With Missing Assets'],
                                        defaultButton='Cancel', cancelButton='Cancel',
                                        dismissString='Cancel')
            if choice == 'Package With Missing Assets':
                start(True)
        elif error:
            cmds.confirmDialog(title='Packaging Failed', message=str(error), button=['OK'])
        else:
            cmds.confirmDialog(title='Portable Package', message=f'Saved {result[0]}', button=['OK'])

    def start(allow_missing=False):
        global _packaging
        _packaging = True
        cmds.inViewMessage(amg='Building portable Maya ZIP…', pos='topCenter', fade=True)

        def worker():
            try:
                result = package(scene, destination[0], project, allow_missing)
            except Exception as error:
                maya.utils.executeDeferred(finished, None, error)
            else:
                maya.utils.executeDeferred(finished, result, None)

        Thread(target=worker, daemon=True).start()

    start()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scene')
    parser.add_argument('zip')
    parser.add_argument('--project', help='Source workspace root, if outside the scene directory tree')
    parser.add_argument('--allow-missing', action='store_true')
    args = parser.parse_args()
    try:
        path, main, missing = package(args.scene, args.zip, args.project, args.allow_missing)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f'{error}\n')
    print(f'{path}\nEntry scene: {main}')
    if missing:
        print(f'{len(missing)} unresolved paths. See MISSING-ASSETS.txt in the ZIP.')
