# PyInstaller spec for the desktop sidecar (Milestone 8). Build: pyinstaller growth-os-backend.spec
# Produces dist/growth-os-backend(.exe), a single file the Tauri shell starts with a random LOCAL_API_TOKEN.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hidden = (collect_submodules("app") + collect_submodules("uvicorn") + collect_submodules("keyring.backends")
          + collect_submodules("apscheduler") + ["tzdata"])
datas = [("alembic", "alembic"), ("alembic.ini", "."), ("app/assets", "app/assets")] + collect_data_files("tzdata")

a = Analysis(["app/serve.py"], pathex=["."], hiddenimports=hidden, datas=datas,
             excludes=["pytest", "tkinter", "psycopg"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="growth-os-backend", console=False, upx=False,
          strip=False, debug=False)
