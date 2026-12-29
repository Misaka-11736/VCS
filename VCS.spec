# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['vcs_boot.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('app.ico', '.'),
        ('gamedata.json', '.'),
        ('update_manifest.json', '.'),
        ('models/ch_PP-OCRv5_det_mobile.onnx', 'models'),
        ('models/ch_PP-OCRv5_rec_mobile.onnx', 'models'),
    ],
    hiddenimports=[
        'xuhuan_advisor',
        'updater',
        'store',
        'ocr_engine',
        'vision_ocr',
        'solver',
        'corebox_solver',
        'schedule_solver',
        'urllib.request',
        'urllib.error',
        'ssl',
        'hashlib',
        'shutil',
        'subprocess',
        'webbrowser',
        'zipfile',
        'importlib.util',
        'importlib.abc',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'rapidocr_onnxruntime',
        'shapely',
        'pyclipper',
        'winrt',
        'openai',
        'pydantic',
        'pydantic_core',
        'httpx',
        'httpcore',
        'anyio',
        'jiter',
        'sniffio',
        'distro',
        'tqdm',
        'yaml',
        'requests',
        'urllib3',
        'certifi',
        'tkinter',
        'unittest',
        'pydoc',
        'torch',
        'matplotlib',
        'scipy',
        'pandas',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineQuick',
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DRender',
        'PySide6.Qt3DInput',
        'PySide6.Qt3DLogic',
        'PySide6.Qt3DExtras',
        'PySide6.Qt3DAnimation',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtDesigner',
        'PySide6.QtHelp',
        'PySide6.QtSql',
        'PySide6.QtSvg',
        'PySide6.QtSvgWidgets',
        'PySide6.QtTest',
        'PySide6.QtXml',
        'PySide6.QtNetwork',
        'PySide6.QtOpenGL',
        'PySide6.QtOpenGLWidgets',
        'PySide6.QtDBus',
        'PySide6.QtVirtualKeyboard',
    ],
    noarchive=False,
    optimize=0,
)

_STRIP_BINARY_TOKENS = (
    'opengl32sw.dll',
    'qt6quick',
    'qt6qml',
    'qt6pdf',
    'qt6opengl',
    'qt6network',
    'qt6svg',
    'qt6virtualkeyboard',
    '_avif',
    '_webp',
    'opencv_videoio_ffmpeg',
)
a.binaries = [
    entry
    for entry in a.binaries
    if not any(tok in entry[0].lower() for tok in _STRIP_BINARY_TOKENS)
]

def _is_qt_translation(entry):
    path = entry[0].replace('\\', '/').lower()
    return (
        'pyside6/translations' in path
        or ('translations/qt' in path and path.endswith('.qm'))
    )


a.datas = [entry for entry in a.datas if not _is_qt_translation(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='VCS',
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
    uac_admin=True,
    icon=['app.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='VCS',
)
