"""setup.bat / setup.sh から呼ばれ、同梱するPythonの上に実行環境を組み立てる(標準ライブラリだけで動く)。"""
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT, DL = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
PY = OUT / "python"
WIN = sys.platform == "win32"
PYEXE = PY / "python.exe" if WIN else PY / "bin" / "python3"
RUN = "run.bat" if WIN else "run.sh"
PIP, VC = "26.3.1", "14.51.36231"
COMMIT = "339d8e458774f8f63b833135df16ccae500eb04a"      # 動作を確認した NDLOCR-Lite v2.0
MODELS = {
    "deim-s-1024x1024-261124.onnx": "f9a41c8453dd687f370bee199fd6d47ecf583cc14f1d839a0b416db39b356e8c",
    "parseq-ndl-24x256-30-tiny-499epoch-261124.onnx": "063ec5b3201bce79d56c3ad73b5726cf76ec6a82f42e11a89466ae683755296c",
    "parseq-ndl-24x384-50-tiny-278epoch-261124.onnx": "d3dd9e7733aeff5c9f50687c7da6e8d01915a0bf07cfbefe1d9ac58241c61471",
    "parseq-ndl-24x768-100-tiny-153epoch-261124.onnx": "06462b0dbd5b0b8508545c8c3d485cf20dbf4ffa652fe145e69c9e7457080602",
    "tablecenternet_s_800_v3.onnx": "fc26e20e0ece97be0d03b495481c33a3982f268966920297061b8c90215cdefa",
}

PIP_ARGS = ["--quiet", "--no-warn-script-location", "--disable-pip-version-check", "--only-binary=:all:",
            "--cache-dir", str(DL / "pip"), "-r", str(HERE / "requirements.txt")]


def say(msg):
    print(msg, flush=True)


def fetch(url, path, sha=None):
    if not path.exists():
        tmp = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as w:
            shutil.copyfileobj(r, w, 1 << 20)
        tmp.replace(path)
    if sha and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        path.unlink()
        sys.exit(f"[中止] {path.name} の中身が正しくありません。もう一度実行してください。")
    return path


def pypi(name, version):
    """PyPIの公式情報から、そのwheelのURLとハッシュを得て取得する。"""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as r:
        files = [f for f in json.load(r)["urls"] if f["packagetype"] == "bdist_wheel" and ("any.whl" in f["filename"] or "win_amd64" in f["filename"])]
    f = next((f for f in files if "any.whl" in f["filename"] or "cp313" in f["filename"] or "py3" in f["filename"] or "py2.py3" in f["filename"]), files[0])
    return fetch(f["url"], DL / f["filename"], f["digests"]["sha256"])


def libraries_windows():
    say("  - pip")
    pip = pypi("pip", PIP)
    site = PY / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    pth = next(PY.glob("python3*._pth"))        # 埋め込み版は、このファイルに書いた場所だけを読む
    pth.write_text(f"{pth.stem}.zip\n.\nLib\\site-packages\n..\n", encoding="ascii")

    say("  - Visual C++ ランタイム(OCRに必要。PCへのインストールは不要)")
    with zipfile.ZipFile(pypi("msvc-runtime", VC)) as z:
        for n in z.namelist():
            if "/data/Scripts/" in n and n.endswith(".dll"):
                dll = PY / n.rsplit("/", 1)[1]
                if dll.exists():                # 今動いているPythonが使用中で、上書きはできないが、移すことはできる
                    os.replace(dll, DL / f"{dll.name}.old")
                dll.write_bytes(z.read(n))

    say("  - ライブラリ(数分かかります)")
    code = f"import sys; sys.path.insert(0, {str(pip)!r}); from pip._internal.cli.main import main; sys.exit(main(sys.argv[1:]))"
    subprocess.check_call([sys.executable, "-c", code, "install", *PIP_ARGS, "--target", str(site)])
    shutil.rmtree(site / "bin", ignore_errors=True)


def libraries_unix():
    say("  - ライブラリ(数分かかります)")
    subprocess.check_call([str(PYEXE), "-I", "-m", "pip", "install", *PIP_ARGS])


def pack():
    """持ち込み用にまとめる。Mac と Linux は実行権限とリンクを保つため tar.gz にする。"""
    if WIN:
        dst = HERE / "anycaster-portable.zip"
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for p in sorted(OUT.rglob("*")):
                rel = p.relative_to(OUT)
                if p.is_file() and rel.parts[0] not in ("work", "logs"):      # 起動中のサーバーの一時フォルダと、このPCの利用記録
                    z.write(p, Path("anycaster-portable") / rel)
        return dst
    cpu = {"aarch64": "arm64"}.get(platform.machine(), platform.machine())
    dst = HERE / f"anycaster-portable-{'mac' if sys.platform == 'darwin' else 'linux'}-{cpu}.tar.gz"

    def anonymous(i):                           # 作った人のユーザー名、起動中のサーバーの一時フォルダ、このPCの利用記録を入れない
        if i.name.split("/")[1:2] in (["work"], ["logs"]):
            return None
        i.uid = i.gid = 0
        i.uname = i.gname = ""
        return i
    with tarfile.open(dst, "w:gz", compresslevel=3) as t:
        t.add(OUT, "anycaster-portable", filter=anonymous)
    return dst


def main():
    libraries_windows() if WIN else libraries_unix()

    say("  - NDLOCR-Lite(国立国会図書館、約340MB)")
    z = fetch(f"https://codeload.github.com/ndl-lab/ndlocr-lite/zip/{COMMIT}", DL / "ndlocr-lite.zip")
    dst = OUT / "ndlocr-lite"
    with zipfile.ZipFile(z) as z:
        for i in z.infolist():
            rel = i.filename.split("/", 1)[1]
            if i.is_dir() or not (rel.startswith("src/") or rel in ("LICENCE", "LICENCE_DEPENDENCEIES", "README.md")):
                continue
            p = dst / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as r, open(p, "wb") as w:
                shutil.copyfileobj(r, w)
    for name, sha in MODELS.items():
        p = dst / "src" / "model" / name
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != sha:
            sys.exit(f"[中止] OCRのモデル {name} が正しくありません。download フォルダを消して、もう一度実行してください。")

    (dst / "COMMIT").write_text(COMMIT, encoding="ascii")
    say("  - アプリ本体")
    copy_app()
    test(OUT)
    shutil.rmtree(OUT / "work", ignore_errors=True)
    finish("完成しました。")


def copy_app(keep_run=False):
    """アプリを入れ替える。なくなったファイルが残らないよう、フォルダごと作り直す。"""
    for d in ("app", "docs", "tests"):
        shutil.rmtree(OUT / d, ignore_errors=True)
    src = [p for d in ("app", "docs", "tests") for p in (HERE / d).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    for p in src + [HERE / f for f in ("serve.py", RUN, "README.md", "LICENSE", "requirements.txt")]:
        dst = OUT / p.relative_to(HERE)
        if keep_run and p.name == RUN and dst.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(p, dst)                     # 実行権限も写す


def test(root):
    say("  - 動作試験(1〜2分)")
    r = subprocess.run([str(PYEXE), "-B", str(root / "tests" / "test_all.py")], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8", "NDLOCR_DIR": str(OUT / "ndlocr-lite")})
    last = r.stdout.decode("utf-8", "replace").strip().splitlines()[-15:]
    if r.returncode:
        sys.exit("[中止] 試験に合格しませんでした。\n" + "\n".join(last))
    say("    " + last[-1])


def finish(msg):
    say("  - 持ち込み用ファイル")
    for d in OUT.rglob("__pycache__"):
        shutil.rmtree(d, ignore_errors=True)
    made = pack()
    say(f"\n{msg}このPCで使うときは、anycaster-portable フォルダの {RUN} を実行してください。\n"
        f"閉域のサーバーで使うときは、{made.name}({made.stat().st_size >> 20}MB)を移し、展開して {RUN} を実行してください。")


def update():
    """ダウンロードせずに、アプリだけを入れ替える。試験に合格するまで、今の環境には触らない。"""
    read = lambda p: p.read_text(encoding="utf-8") if p.is_file() else ""
    commit = read(OUT / "ndlocr-lite" / "COMMIT")       # この印がない古い環境は、そのまま使えるとみなす
    if read(HERE / "requirements.txt") != read(OUT / "requirements.txt") or commit not in ("", COMMIT):
        sys.exit("[中止] ライブラリか NDLOCR-Lite の版が変わっているため、アプリだけの入れ替えでは動きません。\n"
                 "anycaster-portable フォルダを消して、setup を最初から実行してください(download フォルダは残してかまいません)。")
    test(HERE)
    say("  - アプリ本体")
    copy_app(keep_run=True)
    if read(OUT / RUN) != read(HERE / RUN):
        say(f"    {RUN} は、設定を残すため入れ替えていません(新しいものと中身が違います)。")
    finish("アプリを入れ替えました。起動中のときは、一度止めて起動し直してください。\n")


try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    update() if sys.argv[3:] == ["update"] else main()
except urllib.error.URLError as e:
    sys.exit(f"[中止] ダウンロードできませんでした: {e.reason}\nプロキシが必要な場合は、先に  {'set' if WIN else 'export'} HTTPS_PROXY=http://プロキシ:ポート  を実行してください。")
except subprocess.CalledProcessError:
    sys.exit("[中止] ライブラリを取得できませんでした。上の表示を確認してください。")
