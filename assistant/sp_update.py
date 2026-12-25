"""檢查更新、安裝、還原。只用 Python 內建的東西，其他檔案壞掉時也能靠它還原。

更新來源是 GitHub 倉庫（帳號/名稱，讀它最新的發佈頁）或一個資料夾，裡面都是：
    latest.json    {"app": {"version", "zip", "size", "sha256", "new": [新增了什麼]}, "brain": {...}}
    app-1.1.0.zip  裡面是要換掉的檔案，加上 files.json（每個檔案的 sha256）
app 是程式，brain 是紅藤的打法檔，兩份版本分開算，可以只更新其中一份。

網路只連 GitHub，只讀不傳，不帶帳號也不帶任何本機資料；倉庫要公開才讀得到。
sha256 能擋下載壞掉、檔案不齊；擋不了有人拿到倉庫的帳號後換掉發佈的檔案，所以那個帳號要顧好。

安裝順序：核對整包 -> 解到暫存、逐檔核對 -> 備份舊檔 -> 寫下「正在更新」 -> 換檔 -> 試開新版 -> 擦掉「正在更新」。
中途失敗會立刻還原；中途斷電，下次打開時 recover() 會先還原。
設定、金鑰、經驗、紀錄都在 blocked() 裡，更新包裡只要有一個就整包拒絕。
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                # 測試時會換成暫存資料夾
PARTS = {"app": "程式", "brain": "紅藤打法"}
FOLDERS = ("assistant", "coffee", "daily", "dodge", "scarlet", "silver_palace")      # 只准更新這些資料夾
PRIVATE = {"config.yaml", "diary.json", "scarlet.yaml", "version.json", "deepseek_key.txt", "打法設定.json", "records.json"}      # 使用者自己的檔案
PRIVATE_FOLDERS = {"logs", "mine", "run", "shots", "samples", "問題紀錄", "實機紀錄", "tests", "__pycache__"}
KEEP = 3                                          # 舊版最多留幾份
BIGGEST = 500 << 20                               # 下載和解開後最多多大
GITHUB = "https://github.com"


class UpdateError(Exception):
    """說明可以直接給使用者看。"""


def work():
    return ROOT / ".cache" / "更新"


def journal():
    return work() / "正在更新.json"


def olds():
    """留著的舊版，新的在後面。"""
    return sorted((p for p in (work() / "舊版").glob("*") if (p / "undo.json").exists()), key=lambda p: int(p.name.split("_")[0]))


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def installed():
    """現在裝的版本：{"app": {"version", "new"}, "brain": {...}}"""
    try:
        data = json.loads((ROOT / "assistant" / "version.json").read_text(encoding="utf-8"))
        return {p: {"version": str(data[p]["version"]), "new": [str(x) for x in data[p].get("new", [])]} for p in PARTS if p in data}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def number(version):
    if not isinstance(version, str) or not re.fullmatch(r"\d{1,6}(\.\d{1,6}){0,3}", version):
        raise UpdateError("更新資料的版本號看不懂")
    n = [int(x) for x in version.split(".")]
    return tuple(n + [0] * (4 - len(n)))


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while part := f.read(1 << 20):
            h.update(part)
    return h.hexdigest()


def blocked(name):
    """更新包裡不能有的檔案，回傳原因；可以就回傳空字串。"""
    p = PurePosixPath(name)
    if not name or "\\" in name or ":" in name or p.is_absolute() or any(x in ("", ".", "..") or x != x.rstrip(". ") for x in name.split("/")):
        return "路徑不對"
    low = [x.lower() for x in p.parts]
    if len(low) < 2 or low[0] not in FOLDERS:
        return "不在程式資料夾裡"
    if low[-1] in PRIVATE or set(low[:-1]) & PRIVATE_FOLDERS or low[-1].endswith((".log", ".tmp")):
        return "是使用者自己的資料"
    return ""


# ---- 網路 ----
def release(source):
    """GitHub 倉庫最新發佈頁的下載位置；不是 GitHub 就回傳空字串。可以填「帳號/名稱」或網址。"""
    m = re.fullmatch(r"(?:(?:https?://)?(?:www\.)?github\.com/)?([A-Za-z0-9-]+)/([\w.-]+?)(?:\.git)?(?:/.*)?", source, re.ASCII | re.I)
    if not m or m[2] in (".", "..") or ("github.com/" not in source.lower() and source.count("/") != 1):
        return ""
    return f"{GITHUB}/{m[1]}/{m[2]}/releases/latest/download/"


def trusted(url):
    """GitHub 會把下載轉到 githubusercontent.com；其他地方一律不去。"""
    u = urlsplit(url)
    host = u.hostname or ""
    return u.scheme == "https" and (host == "github.com" or host.endswith(".githubusercontent.com"))


class _Follow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted(newurl):
            raise UpdateError("下載被轉到 GitHub 以外的地方，已經停下")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _stream(url, limit, missing):
    """一段一段讀。只有網路的錯在這裡說明，存檔的錯由呼叫的人處理。"""
    if not trusted(url):
        raise UpdateError("更新來源不是 GitHub，沒有下載")
    got = 0
    try:
        with urllib.request.build_opener(_Follow).open(url, timeout=20) as r:
            while part := r.read1(1 << 16):
                got += len(part)
                if got > limit:
                    raise UpdateError("更新檔比公布的大，沒有安裝")
                yield part
    except urllib.error.HTTPError as e:
        raise UpdateError(missing if e.code == 404 else f"GitHub 現在沒辦法下載（代碼 {e.code}），請稍後再試") from None
    except (OSError, http.client.HTTPException):
        raise UpdateError("連不上 GitHub，請確認網路後再試") from None


def fetch(items, tick=lambda done, total: None):
    """把要從網路拿的更新檔全部先下載並核對，回傳改成本機檔案的清單。tick 可以丟出 UpdateError 來中斷。"""
    out, done, total = [], 0, sum(i["size"] for i in items if isinstance(i["zip"], str))
    for i in items:
        if isinstance(i["zip"], str):
            to = work() / "下載" / f"{i['part']}.zip"
            try:
                to.parent.mkdir(parents=True, exist_ok=True)
                with open(to, "wb") as f:
                    for part in _stream(i["zip"], i["size"], "GitHub 上的更新檔剛換過，請再檢查一次更新"):
                        done += len(part)
                        tick(done, total)
                        f.write(part)
                if to.stat().st_size != i["size"] or digest(to) != i["sha256"]:
                    raise UpdateError("下載的更新檔不完整，沒有安裝，請再試一次")
            except OSError as e:
                raise UpdateError(f"更新檔存不進去（{e.strerror or e}），沒有安裝") from e
            i = {**i, "zip": to}
        out.append(i)
    return out


# ---- 檢查 ----
def check(source):
    """有哪些更新：[{"part", "version", "now", "new", "size", "sha256", "zip"}]，程式排在打法前面。zip 是檔案，或 GitHub 網址（文字）。"""
    source = str(source).strip()
    if not source:
        raise UpdateError("還沒設定更新來源")
    web = release(source)
    if not web and re.match(r"[a-z]+://", source, re.I):
        raise UpdateError("更新來源只能是 GitHub 倉庫或資料夾")
    try:
        if web:
            raw = b"".join(_stream(web + "latest.json", 1 << 20, "GitHub 上找不到更新，請確認名稱沒打錯、倉庫是公開的，而且發佈過"))
        else:
            raw = (Path(source) / "latest.json").read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except OSError:
        raise UpdateError("更新來源打不開，請確認資料夾還在") from None
    except ValueError:
        raise UpdateError("更新資料是壞的，請稍後再試") from None
    if not isinstance(data, dict):
        raise UpdateError("更新資料是壞的，請稍後再試")
    now, out = installed(), []
    for part in PARTS:
        if part not in data:
            continue
        try:
            d = data[part]
            item = {"part": part, "version": d["version"], "now": now.get(part, {}).get("version", "0"), "new": [str(x) for x in d["new"]],
                    "size": int(d["size"]), "sha256": str(d["sha256"]).lower(), "zip": web + quote(d["zip"]) if web else Path(source) / d["zip"]}
            if Path(d["zip"]).name != d["zip"] or not 0 < item["size"] <= BIGGEST:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise UpdateError("更新資料是壞的，請稍後再試") from None
        if number(item["version"]) > number(item["now"]):
            out.append(item)
    return out


# ---- 安裝 ----
def unpack(item):
    """核對並解到暫存資料夾，回傳 (資料夾, 檔案清單)。這一步完全不動正式檔案。"""
    box = work() / "暫存"
    shutil.rmtree(box, ignore_errors=True)
    box.mkdir(parents=True)
    pack = box / "pack.zip"
    try:
        if item["zip"].stat().st_size != item["size"]:
            raise UpdateError("更新檔不完整，沒有安裝")
        shutil.copyfile(item["zip"], pack)                # 先複製再核對，核對過的就是要用的那一份
    except OSError:
        raise UpdateError("更新檔讀不到，沒有安裝") from None
    if digest(pack) != item["sha256"]:
        raise UpdateError("更新檔和公布的不一樣，沒有安裝")
    new = box / "new"
    try:
        with zipfile.ZipFile(pack) as z:
            files = json.loads(z.read("files.json"))
            names = [i.filename for i in z.infolist()]
            if not files or len(names) != len(set(n.lower() for n in names)) or set(names) != set(files) | {"files.json"}:
                raise UpdateError("更新檔的內容和清單對不上，沒有安裝")
            for name in files:
                if why := blocked(name):
                    raise UpdateError(f"更新檔裡有不該更新的檔案（{name}：{why}），沒有安裝")
            if sum(i.file_size for i in z.infolist()) > BIGGEST:
                raise UpdateError("更新檔太大，沒有安裝")
            for name, want in files.items():
                to = new / name
                to.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as a, open(to, "wb") as b:
                    shutil.copyfileobj(a, b)
                if digest(to) != want:
                    raise UpdateError(f"更新檔裡的 {name} 是壞的，沒有安裝")
    except (zipfile.BadZipFile, KeyError, ValueError, AttributeError, RuntimeError, NotImplementedError):
        raise UpdateError("更新檔打不開，沒有安裝") from None
    return new, sorted(files)


def _put(src, dst):
    """先放旁邊再換過去，每個檔案不是舊的就是新的，不會只寫一半。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".update")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def install(item, test=None):
    """裝一份更新。失敗會還原再丟出 UpdateError。test()：試開新版，回傳空字串表示正常。"""
    if journal().exists():
        recover()
    try:
        new, files = unpack(item)
        last = olds()
        old = work() / "舊版" / f"{int(last[-1].name.split('_')[0]) + 1 if last else 1}_{item['part']}"
        shutil.rmtree(old, ignore_errors=True)
        had = [n for n in files if (ROOT / n).exists()]
        for n in had:
            _put(ROOT / n, old / "files" / n)
            if digest(ROOT / n) != digest(old / "files" / n):
                raise UpdateError("舊版沒有備份成功，沒有安裝")
        before = installed()
        _write(old / "undo.json", {"part": item["part"], "to": item["now"], "from": item["version"], "had": had,
                                   "added": [n for n in files if n not in had], "installed": before})
        _write(journal(), {"old": old.name})
    except OSError as e:
        raise UpdateError(f"準備更新時檔案存不進去（{e.strerror or e}），沒有安裝") from e
    try:
        for n in files:
            _put(new / n, ROOT / n)
        for n in files:
            if digest(ROOT / n) != digest(new / n):
                raise UpdateError(f"{n} 沒有換成功")
        _write(ROOT / "assistant" / "version.json", {**before, item["part"]: {"version": item["version"], "new": item["new"]}})
        if test and (why := test()):
            raise UpdateError(f"新版打不開：{why}")
    except Exception as e:
        why = str(e) if isinstance(e, UpdateError) else f"有檔案換不進去（{getattr(e, 'strerror', None) or e}）"
        try:
            recover()
        except OSError as e2:
            raise UpdateError(f"{why}。還原也沒有完成（{e2.strerror or e2}），請關掉輔助工具再打開一次，它會繼續還原") from e
        raise UpdateError(f"{why}。已經還原成原本的版本") from e
    journal().unlink()
    shutil.rmtree(work() / "暫存", ignore_errors=True)
    (work() / "下載" / f"{item['part']}.zip").unlink(missing_ok=True)
    for extra in olds()[:-KEEP]:
        shutil.rmtree(extra, ignore_errors=True)


# ---- 還原 ----
def undo(old):
    """把一份舊版放回去。可以重複做，中途斷掉再做一次也一樣。"""
    d = json.loads((old / "undo.json").read_text(encoding="utf-8"))
    for n in (*d["had"], *d["added"]):
        if why := blocked(n):
            raise UpdateError(f"舊版的清單不對（{n}：{why}）")
    for n in d["had"]:
        _put(old / "files" / n, ROOT / n)
    for n in d["added"]:
        (ROOT / n).unlink(missing_ok=True)
    version = ROOT / "assistant" / "version.json"
    _write(version, d["installed"]) if d["installed"] else version.unlink(missing_ok=True)
    return d


def recover():
    """上次更新到一半就中斷：還原。回傳有沒有做。每次打開程式最先執行。"""
    if not journal().exists():
        return False
    try:
        name = json.loads(journal().read_text(encoding="utf-8"))["old"]
    except (ValueError, KeyError, TypeError):
        raise UpdateError("更新紀錄是壞的，沒辦法自動還原") from None
    old = work() / "舊版" / Path(name).name
    undo(old)
    journal().unlink()
    shutil.rmtree(old, ignore_errors=True)
    return True


def previous():
    """可以退回哪一版：{"part", "to", "from"}；沒有就是 None。"""
    try:
        d = json.loads((olds()[-1] / "undo.json").read_text(encoding="utf-8"))
        return {k: d[k] for k in ("part", "to", "from")}
    except (IndexError, OSError, ValueError, KeyError):
        return None


def go_back():
    """手動退回上一版。做到一半中斷，下次打開會接著做完。"""
    if not previous():
        raise UpdateError("沒有可以退回的版本")
    old = olds()[-1]
    try:
        _write(journal(), {"old": old.name})
        recover()
    except OSError as e:
        raise UpdateError(f"退回時有檔案換不進去（{e.strerror or e}）。請關掉輔助工具再打開一次，它會接著做完") from e


# ---- 試開與重開 ----
def try_open():
    """另外開一個看不見的新版，確認畫面建得起來。不會存設定、不會執行功能。"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    try:
        r = subprocess.run([sys.executable, str(ROOT / "assistant" / "sp_main.py"), "--check"], cwd=ROOT / "assistant", env=env, timeout=90,
                           capture_output=True, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "等太久沒有反應"
    except OSError as e:
        return str(e.strerror or e)
    if r.returncode == 0:
        return ""
    lines = r.stderr.decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:200] if lines else f"代碼 {r.returncode}"


def reopen():
    """開新的一個，它會等這個關掉。"""
    subprocess.Popen([sys.executable, str(ROOT / "assistant" / "sp_main.py"), "--after", str(os.getpid())], cwd=ROOT / "assistant", close_fds=True)


def wait_for(pid, ms=20000):
    """等舊的那個程式結束。"""
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes, k.CloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_uint32], [ctypes.c_void_p]
    if h := k.OpenProcess(0x00100000, False, int(pid)):
        k.WaitForSingleObject(h, ms)
        k.CloseHandle(h)
