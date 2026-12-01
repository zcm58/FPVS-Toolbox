# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PyInstaller.utils.hooks import collect_all

REPO_ROOT = Path(SPECPATH).parents[1]
SRC_ROOT = REPO_ROOT / 'src'
MAIN_SCRIPT = SRC_ROOT / 'main.py'
APP_ICON = REPO_ROOT / 'assets' / 'ToolBox_Icon.ico'

import sys
sys.path.insert(0, str(Path(SPECPATH)))
from updater_metadata import version_data
from runtime_imports import active_runtime_imports
metadata, _version = version_data(REPO_ROOT)
datas = [
    (str(metadata), "."),
    (str(APP_ICON), "assets"),
    (str(REPO_ROOT / "assets" / "experiment_library"), "assets/experiment_library"),
    (str(SRC_ROOT / "Tools" / "Publication_Maps" / "data"), "Tools/Publication_Maps/data"),
    (str(SRC_ROOT / "Main_App" / "gui" / "checkbox-check.svg"), "Main_App/gui"),
    (str(SRC_ROOT / "Main_App" / "gui" / "checkbox-check-dark.svg"), "Main_App/gui"),
    (str(SRC_ROOT / "Main_App" / "gui" / "chevron-down.svg"), "Main_App/gui"),
    (str(SRC_ROOT / "Main_App" / "gui" / "chevron-down-dark.svg"), "Main_App/gui"),
    (str(SRC_ROOT / "Main_App" / "gui" / "chevron-up.svg"), "Main_App/gui"),
    (str(SRC_ROOT / "Main_App" / "gui" / "chevron-up-dark.svg"), "Main_App/gui"),
]
binaries = []
hiddenimports = [
    'mne.io.edf', 'scipy', 'scipy._cyutility', 'pandas', 'numpy', 'statsmodels', 'pyvista', 'patsy',
    # savefig resolves vector backends lazily even when the interactive/Agg
    # backend is already loaded. Publication exports require these modules.
    'matplotlib.backends.backend_pdf', 'matplotlib.backends.backend_svg',
    'mne_icalabel.iclabel.network.onnx', 'onnxruntime',
]
# Public lazy adapters import their owning modules by string; the normal import
# graph cannot discover those names from package __getattr__ implementations.
hiddenimports += active_runtime_imports(SRC_ROOT)
datas += collect_data_files('mne')
# The CPU classifier loads its trained network via importlib.resources.
datas += collect_data_files('mne_icalabel', includes=['iclabel/network/assets/ICLabelNet.onnx'])
datas += copy_metadata('mne-icalabel') + copy_metadata('onnxruntime')
for distribution in ('mne', 'pyprep', 'scikit-learn', 'numpy', 'scipy', 'pandas', 'threadpoolctl', 'statsmodels'):
    datas += copy_metadata(distribution)
tmp_ret = collect_all('mne')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# BIDS readers resolve format adapters and bundled metadata lazily.
tmp_ret = collect_all('mne_bids')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    [str(MAIN_SCRIPT)],
    pathex=[str(SRC_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FPVS_Toolbox',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(APP_ICON)],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='FPVS_Toolbox',
)
