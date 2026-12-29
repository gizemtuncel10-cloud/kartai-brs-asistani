# PyInstaller tanımı: tek dosya, konsolsuz Windows uygulaması.
#   pyinstaller packaging/kartai_brs.spec --noconfirm
# Çıktı: dist/KartAI-BRS-Asistani.exe
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = SPECPATH + "/.."

# Uygulamanın kullanmadığı büyük Qt modülleri pakete girmesin.
QT_EXCLUDES = [f"PySide6.{m}" for m in (
    "Qt3DAnimation", "Qt3DCore", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender", "QtBluetooth",
    "QtCharts", "QtDataVisualization", "QtGraphs", "QtLocation", "QtMultimedia", "QtMultimediaWidgets",
    "QtNetworkAuth", "QtNfc", "QtPdf", "QtPdfWidgets", "QtPositioning", "QtQml", "QtQuick", "QtQuick3D",
    "QtQuickControls2", "QtQuickWidgets", "QtRemoteObjects", "QtScxml", "QtSensors", "QtSerialBus",
    "QtSerialPort", "QtSpatialAudio", "QtSql", "QtSvgWidgets", "QtTest", "QtTextToSpeech", "QtWebChannel",
    "QtWebEngineCore", "QtWebEngineQuick", "QtWebEngineWidgets", "QtWebSockets", "QtWebView", "QtDesigner",
    "QtHelp", "QtOpenGL", "QtOpenGLWidgets", "QtUiTools", "QtXml", "QtHttpServer", "QtConcurrent",
)]

a = Analysis(
    [SPECPATH + "/launcher.py"],
    pathex=[ROOT + "/src"],
    datas=collect_data_files("kartai_brs") + collect_data_files("docx"),
    hiddenimports=collect_submodules("kartai_brs") + collect_submodules("keyring.backends") + ["truststore"]
    + collect_submodules("openpyxl"),
    excludes=QT_EXCLUDES + ["tkinter", "pytest", "matplotlib", "numpy", "scipy", "pandas", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="KartAI-BRS-Asistani",
    console=False,
    upx=False,
)
