import json
import os
import re
import shutil
import ssl
import sys
import urllib.request
import zipfile


def _get_ssl_context():
    return ssl._create_unverified_context()

from core.ffmpeg_utils import generate_uid, safe_cleanup, t_file

APP_VERSION = "2.8.0"
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPDATE_CONFIG_PATH = os.path.join(APP_DIR, "update_config.json")


def parse_version(ver_str):
    nums = re.findall(r"\d+", str(ver_str or "0"))
    if not nums:
        return (0,)
    return tuple(int(n) for n in nums)


DEFAULT_UPDATE_URL = (
    "https://api.github.com/repos/ghoangh773-wq/auto-cat-gep-nhac-quyet/releases/latest"
)


def load_update_config():
    default_cfg = {
        "update_url": DEFAULT_UPDATE_URL,
        "auto_check": True,
    }
    if os.path.exists(UPDATE_CONFIG_PATH):
        try:
            with open(UPDATE_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                default_cfg.update(data)
        except Exception:
            pass
    return default_cfg


def save_update_config(cfg):
    with open(UPDATE_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _fetch_json_from_source(source):
    import time

    source = str(source).strip()
    if os.path.exists(source):
        with open(source, "r", encoding="utf-8-sig") as f:
            return json.load(f)

    headers = {
        "User-Agent": f"AutoVideoEditorPro/{APP_VERSION}",
        "Connection": "close",
    }
    last_err = None
    for attempt in range(3):
        try:
            try:
                import requests
                import urllib3

                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
                r = requests.get(source, headers=headers, timeout=15, verify=False)
                r.raise_for_status()
                return r.json()
            except ImportError:
                req = urllib.request.Request(source, headers=headers)
                with urllib.request.urlopen(req, timeout=15, context=_get_ssl_context()) as resp:
                    raw = resp.read().decode("utf-8-sig")
                return json.loads(raw)
        except Exception as ex:
            last_err = ex
            if attempt < 2:
                time.sleep(1.0)
    raise last_err


def check_for_updates(custom_url=None):
    """
    Kiểm tra bản cập nhật mới từ JSON manifest hoặc GitHub Releases API (hoặc file JSON nội bộ).
    Trả về dict:
      - status: 'update_available' | 'up_to_date' | 'no_url' | 'error'
    """
    cfg = load_update_config()
    url = (custom_url if custom_url is not None else cfg.get("update_url", "")).strip()
    if not url:
        return {
            "status": "no_url",
            "current_version": APP_VERSION,
            "message": "Chưa cấu hình Link hoặc File kiểm tra cập nhật.",
        }

    try:
        data = _fetch_json_from_source(url)
        # Hỗ trợ chuẩn manifest đơn giản lẫn GitHub Releases API
        latest_ver = str(data.get("version") or data.get("tag_name") or "").strip()
        if not latest_ver:
            raise ValueError("File cập nhật không có trường 'version'.")

        changelog = str(data.get("changelog") or data.get("body") or "Cải thiện hiệu năng và sửa lỗi.").strip()
        download_url = str(data.get("download_url") or "").strip()
        if not download_url and isinstance(data.get("assets"), list) and data["assets"]:
            download_url = str(data["assets"][0].get("browser_download_url", "")).strip()
        if not download_url:
            download_url = str(data.get("zipball_url") or "").strip()

        if parse_version(latest_ver) > parse_version(APP_VERSION):
            return {
                "status": "update_available",
                "current_version": APP_VERSION,
                "latest_version": latest_ver.lstrip("vV"),
                "changelog": changelog,
                "download_url": download_url,
            }
        return {
            "status": "up_to_date",
            "current_version": APP_VERSION,
            "latest_version": latest_ver.lstrip("vV"),
        }
    except Exception as ex:
        return {
            "status": "error",
            "current_version": APP_VERSION,
            "message": str(ex),
        }


def download_and_apply_update(download_url, progress_cb=None):
    """
    Tải gói cập nhật (.zip) và giải nén ghi đè vào thư mục ứng dụng.
    Giữ nguyên update_config.json của người dùng.
    """
    if not download_url:
        raise ValueError("Bản cập nhật chưa có đường dẫn tải file (.zip)!")

    uid = generate_uid()
    zip_path = t_file(f"update_{uid}.zip")
    extract_dir = t_file(f"update_ext_{uid}")

    try:
        if os.path.exists(download_url):
            shutil.copy2(download_url, zip_path)
            if progress_cb:
                progress_cb(50.0)
        else:
            import time

            headers = {
                "User-Agent": f"AutoVideoEditorPro/{APP_VERSION}",
                "Connection": "close",
            }
            last_err = None
            for attempt in range(3):
                try:
                    try:
                        import requests
                        import urllib3

                        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
                        with requests.get(
                            download_url, headers=headers, stream=True, timeout=60, verify=False
                        ) as r:
                            r.raise_for_status()
                            total = int(r.headers.get("Content-Length") or 0)
                            downloaded = 0
                            with open(zip_path, "wb") as out_f:
                                for chunk in r.iter_content(chunk_size=131072):
                                    if not chunk:
                                        continue
                                    out_f.write(chunk)
                                    downloaded += len(chunk)
                                    if progress_cb and total > 0:
                                        progress_cb(min(70.0, (downloaded / total) * 70.0))
                    except ImportError:
                        req = urllib.request.Request(download_url, headers=headers)
                        with urllib.request.urlopen(req, timeout=60, context=_get_ssl_context()) as resp:
                            total = int(resp.headers.get("Content-Length") or 0)
                            downloaded = 0
                            with open(zip_path, "wb") as out_f:
                                while True:
                                    chunk = resp.read(131072)
                                    if not chunk:
                                        break
                                    out_f.write(chunk)
                                    downloaded += len(chunk)
                                    if progress_cb and total > 0:
                                        progress_cb(min(70.0, (downloaded / total) * 70.0))
                    last_err = None
                    break
                except Exception as ex:
                    last_err = ex
                    if attempt < 2:
                        time.sleep(1.5)
            if last_err is not None:
                raise last_err

        if progress_cb:
            progress_cb(71.0)
        os.makedirs(extract_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = zf.infolist()
            total_m = max(1, len(members))
            for idx_m, member in enumerate(members):
                zf.extract(member, extract_dir)
                if progress_cb and (idx_m % 25 == 0 or idx_m == total_m - 1):
                    progress_cb(71.0 + ((idx_m + 1) / total_m) * 14.0)
        if progress_cb:
            progress_cb(85.0)

        # Nếu zip có 1 thư mục gốc bọc ngoài (như GitHub zipball) thì đi vào thư mục đó
        entries = os.listdir(extract_dir)
        src_root = extract_dir
        if len(entries) == 1 and os.path.isdir(os.path.join(extract_dir, entries[0])):
            src_root = os.path.join(extract_dir, entries[0])

        all_files = []
        for root_dir, _, files in os.walk(src_root):
            rel_dir = os.path.relpath(root_dir, src_root)
            dst_dir = APP_DIR if rel_dir == "." else os.path.join(APP_DIR, rel_dir)
            os.makedirs(dst_dir, exist_ok=True)
            for fname in files:
                if fname == "update_config.json":
                    continue
                all_files.append((os.path.join(root_dir, fname), os.path.join(dst_dir, fname)))

        total_f = max(1, len(all_files))
        for idx_f, (src_file, dst_file) in enumerate(all_files):
            try:
                shutil.copy2(src_file, dst_file)
            except PermissionError:
                old_file = dst_file + ".old"
                try:
                    if os.path.exists(old_file):
                        os.remove(old_file)
                except Exception:
                    pass
                try:
                    os.rename(dst_file, old_file)
                    shutil.copy2(src_file, dst_file)
                except Exception:
                    pass
            if progress_cb and (idx_f % 25 == 0 or idx_f == total_f - 1):
                progress_cb(85.0 + ((idx_f + 1) / total_f) * 14.0)

        if progress_cb:
            progress_cb(100.0)
        return True
    finally:
        safe_cleanup([zip_path])
        shutil.rmtree(extract_dir, ignore_errors=True)


def restart_application():
    if getattr(sys, "frozen", False):
        os.execl(sys.executable, sys.executable)
    else:
        os.execl(sys.executable, sys.executable, *sys.argv)
