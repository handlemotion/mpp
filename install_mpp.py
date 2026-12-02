"""Drag this file from the extracted MPP release into the Maya viewport."""

import json
import os
from pathlib import Path
import shutil
import tempfile

BUTTON_TAG = 'mpp/packageScene'
BUTTON_COMMAND = (
    'import mpp_package; mpp_package.package_current_scene()'
)


def install_shelf(cmds, mel):
    top = mel.eval('$mppShelfTop = $gShelfTopLevel')
    shelves = cmds.shelfTabLayout(top, query=True, childArray=True) or []
    shelf = next((item for item in shelves if item.rsplit('|', 1)[-1] == 'Custom'), None)
    if not shelf:
        shelf = cmds.shelfTabLayout(top, query=True, selectTab=True)
    if not shelf:
        raise RuntimeError('Show the Maya shelf and try again.')

    name = shelf.rsplit('|', 1)[-1]
    # Maya lazily loads inactive shelves, so load existing buttons before saving.
    mel.eval(f'loadNamedShelf({json.dumps(name, ensure_ascii=False)})')
    path = shelf if '|' in shelf else f'{top}|{shelf}'
    button = None
    for child in cmds.shelfLayout(path, query=True, childArray=True) or []:
        control = child if '|' in child else f'{path}|{child}'
        if cmds.shelfButton(control, exists=True) and cmds.shelfButton(control, query=True, docTag=True) == BUTTON_TAG:
            button = control
            break

    options = dict(label='Package Scene', annotation='MPP · Package this scene as a portable ZIP',
                   image='fileSave.png', imageOverlayLabel='ZIP', sourceType='python',
                   command=BUTTON_COMMAND, docTag=BUTTON_TAG)
    if button:
        cmds.shelfButton(button, edit=True, **options)
    else:
        cmds.shelfButton(parent=path, **options)

    save_path = Path(cmds.internalVar(userShelfDir=True)) / f'shelf_{name}'
    if not cmds.saveShelf(path, str(save_path)):
        raise RuntimeError(f'Maya could not save the shelf at {save_path}.')
    return name


def install():
    import maya.cmds as cmds
    import maya.mel as mel

    source = Path(__file__).resolve().with_name('mpp_package.py')
    scripts = Path(cmds.internalVar(userScriptDir=True))
    try:
        scripts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scripts, prefix='.mpp-install-') as temporary:
            staged = Path(temporary) / source.name
            shutil.copyfile(source, staged)
            os.replace(staged, scripts / source.name)
        shelf = install_shelf(cmds, mel)
    except (OSError, RuntimeError) as error:
        cmds.confirmDialog(title='Maya Portable Package', message=f'Installation failed. {error}', button=['OK'])
        return
    cmds.inViewMessage(amg=f'MPP installed on the {shelf} shelf. Look for ZIP.',
                       pos='topCenter', fade=True)


def onMayaDroppedPythonFile(*_args):
    from maya.utils import executeDeferred

    executeDeferred(install)


if __name__ == '__main__':
    onMayaDroppedPythonFile()
