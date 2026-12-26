"""このフォルダの .py を自動で読み込み、register() された機能を画面に出す。"""
import importlib
import pkgutil

for m in sorted(m.name for m in pkgutil.iter_modules(__path__)):
    importlib.import_module(f"{__name__}.{m}")
