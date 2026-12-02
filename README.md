# MPP · Maya Portable Package

Package a Maya ASCII scene as a ZIP you can open on another machine. MPP collects references and supported media, then rewrites paths in the packaged copies so they resolve from one Maya project folder.

## Install

1. [Download the latest release ZIP](https://github.com/handlemotion/mpp/releases/latest) and extract it.
2. Drag the installer Python file into the Maya viewport. Keep it beside `mpp_package.py` when you drag it.
3. Open Maya’s **Custom** shelf and look for the **ZIP** icon labeled **Package Scene**. If your workspace doesn’t have a Custom shelf, look on the shelf you had selected.

For a manual install, run this in the **Python** tab of Maya’s Script Editor, using the path to the extracted installer.

```python
import runpy
_ = runpy.run_path(r"/path/to/install_mpp.py", run_name="__main__")
```

To update, drop the new installer and restart Maya if you’ve already used MPP in that session. To uninstall, remove the **Package Scene** button in Maya’s Shelf Editor, save the shelf, and delete `mpp_package.py` from the Maya scripts directory reported by `cmds.internalVar(userScriptDir=True)`.

## Package a scene

1. Set the source project and save your shot as Maya ASCII (`.ma`).
2. Click **Package Scene** and choose a ZIP destination. MPP reports missing assets before writing the archive.
3. On the receiving machine, extract the ZIP, choose **File → Set Project**, select the folder containing `workspace.mel`, and open the shot under `scenes/`.

| ZIP path | Content |
| --- | --- |
| `scenes/` | The shot |
| `scenes/refs/` | Nested and unloaded Maya ASCII references |
| `sourceimages/` | Textures, UDIM families, image planes, and numbered image sequences |
| `sound/` | Audio |
| `workspace.mel` | Maya project file |

Source scenes, connections, and saved render settings are kept intact. MPP omits render launchers. If an input moved, MPP can recover a unique exact filename match inside the source project and records it in `RELINKED-ASSETS.txt`. Missing references stop packaging. If you explicitly continue with missing media, the ZIP includes `MISSING-ASSETS.txt`.

## Compatibility

MPP uses Python 3.10+ and the standard library. The packaging workflow was developed with Maya 2027 on macOS. Windows and Linux Maya UI compatibility are unverified. Recipients still need Maya and the plug-ins required by the shot. Binary Maya scenes and references (`.mb`), texture paths stored as reference edits, plug-in-specific dependencies, and simulation caches are outside the current coverage.

## Command line

```sh
python mpp_package.py path/to/shot.ma path/to/shot.zip --project path/to/source-project
```

`--project` is optional. MPP otherwise looks for `workspace.mel` above the scene.

Run the tests with `python -m unittest discover -s tests`.
