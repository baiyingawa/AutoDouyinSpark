"""
抖音自动续火花脚本

"""

import json
import os
import time
import sys
import re
import unicodedata
import ctypes
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from process_status import is_process_running


def _get_real_appdata():
    """绕过 Microsoft Store Python 的 APPDATA 虚拟化，始终返回真实 Roaming 路径"""
    # Win32 API: SHGetFolderPathW(CSIDL_APPDATA=26)
    try:
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 26, None, 0, buf)
        return buf.value
    except Exception:
        return os.environ.get('APPDATA', os.path.expanduser('~'))


class LoginExpiredException(Exception):
    """Cookie 已过期异常——页面检测到「登录后」/「扫码登录」"""
    pass


class RiskVerificationRequired(Exception):
    pass


RISK_VERIFICATION_REQUIRED = False


# 自动探测 Playwright Chromium 路径（优先使用已安装的完整版 Chrome）
def _get_chromium_executable():
    """返回可用的 Chromium/Chrome 可执行文件路径，或 None（让 Playwright 自动下载）"""
    import sys
    script_dir = os.path.dirname(os.path.abspath(__file__))
    # 候选的 ms-playwright 根目录（按优先级排序）
    base_dirs = [
        # 1. 环境变量指定（用户可自定义）
        os.environ.get('PLAYWRIGHT_BROWSERS_PATH'),
        # 2. 标准位置：%LOCALAPPDATA%\ms-playwright
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'ms-playwright'),
        # 3. Linux/macOS 位置
        os.path.join(os.path.expanduser('~'), '.cache', 'ms-playwright'),
        # 4. 脚本同目录（打包场景：ms-playwright 随脚本分发）
        os.path.join(script_dir, 'ms-playwright'),
        # 5. Python 可执行文件同目录（嵌入式 Python 场景）
        os.path.join(os.path.dirname(sys.executable), 'ms-playwright'),
        # 6. Python prefix 下（虚拟环境场景）
        os.path.join(sys.prefix, 'ms-playwright'),
    ]
    # 搜索已有的 chromium 目录（完整版或 headless shell 均可）
    for base in base_dirs:
        if not base or not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            if not entry.startswith('chromium'):
                continue
            # 完整版 chromium
            for rel in ('chrome-win64/chrome.exe', 'chrome-win/chrome.exe'):
                cand = os.path.join(base, entry, rel)
                if os.path.isfile(cand):
                    return cand
            # headless shell
            for rel in ('chrome-headless-shell-win64/chrome-headless-shell.exe',):
                cand = os.path.join(base, entry, rel)
                if os.path.isfile(cand):
                    return cand
    return None

CHROMIUM_EXECUTABLE = _get_chromium_executable()

# 可选：Cookie 过期邮件提醒（无配置时静默跳过）
_EMAIL_ALERT_AVAILABLE = False
try:
    from email_alert import check_and_alert
    _EMAIL_ALERT_AVAILABLE = True
except ImportError:
    pass

# ==== 配置 ====
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# 统一状态文件路径（所有实例共用）
SHARED_DATA_DIR = os.path.join(_get_real_appdata(), 'AutoDouyinSpark', 'data')
os.makedirs(SHARED_DATA_DIR, exist_ok=True)

# 迁移旧文件（从 SCRIPT_DIR 到 SHARED_DATA_DIR，仅首次）
def _migrate_legacy_files(src_dir, dst_dir):
    """将旧目录中的状态文件复制到新共享目录（不存在时才复制）"""
    legacy_files = [
        "spark_config.json", "cookie_export.json",
        ".spark_state", ".spark_streak", ".spark_log",
        ".spark_days_cache", ".spark_confirm", ".spark_login_check", ".spark_avatars"
    ]
    migrated = False
    for fname in legacy_files:
        src = os.path.join(src_dir, fname)
        dst = os.path.join(dst_dir, fname)
        if os.path.exists(src) and not os.path.exists(dst):
            try:
                import shutil
                shutil.copy2(src, dst)
                migrated = True
            except:
                pass
    if migrated:
        print(f"[migrate] 已迁移旧文件到 {dst_dir}")
_migrate_legacy_files(SCRIPT_DIR, SHARED_DATA_DIR)

_CONFIG_FILE = os.path.join(SHARED_DATA_DIR, "spark_config.json")
# 好友列表唯一来源为共享数据目录中的 spark_config.json；没有配置时不发送任何对象。
TARGET_USERS = []
if os.path.exists(_CONFIG_FILE):
    try:
        with open(_CONFIG_FILE, "r", encoding="utf-8") as _f:
            _cfg = json.load(_f)
            _users = _cfg.get("target_users")
            if _users and isinstance(_users, list) and len(_users) > 0:
                TARGET_USERS = _users
    except Exception:
        pass
# 去重：配置既支持字符串，也支持包含 name 字段的好友对象。
_seen_target_users = set()
_deduped_target_users = []
for _target_user in TARGET_USERS:
    _target_name = _target_user.get("name", "") if isinstance(_target_user, dict) else _target_user
    if _target_name and _target_name not in _seen_target_users:
        _seen_target_users.add(_target_name)
        _deduped_target_users.append(_target_name)
TARGET_USERS = _deduped_target_users
COOKIE_FILE = os.path.join(SHARED_DATA_DIR, "cookie_export.json")
STATE_FILE = os.path.join(SHARED_DATA_DIR, ".spark_state")
STREAK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_streak")
LOG_FILE = os.path.join(SHARED_DATA_DIR, ".spark_log")
DAYS_CACHE = os.path.join(SHARED_DATA_DIR, ".spark_days_cache")
DAYS_HISTORY = os.path.join(SHARED_DATA_DIR, ".spark_days_history")  # 按日存档，供趋势图使用
HISTORY_BACKUP_DIR = os.path.join(SHARED_DATA_DIR, "history_backups")
HISTORY_LOCK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_days_history.lock")
CONFIRM_FILE = os.path.join(SHARED_DATA_DIR, ".spark_confirm")
LOGIN_CHECK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_login_check")
AVATARS_FILE = os.path.join(SHARED_DATA_DIR, ".spark_avatars")
LOCK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_lock")
CHINA_TZ = timezone(timedelta(hours=8))
_PID = os.getpid()  # 用于日志标记 + 并发锁
_DATA_WRITE_LOCK = threading.Lock()
# 当前进程最近一次并发发送结果，供统一引擎汇总前端结果。
LAST_SEND_RESULTS = {}

# 浏览器模式（可通过 engine.py 覆写为 False 解决反爬）
HEADLESS = True

# Cookie 实测检查间隔（秒）— 默认 1 小时
_COOKIE_CHECK_INTERVAL = 3600
# 抖音聊天页会延迟加载会话和信任验证弹窗；不能用过短等待误判发送失败。
_CHAT_PAGE_READY_TIMEOUT = 90
_CHAT_INPUT_READY_TIMEOUT = 45


def _acquire_lock(timeout=10):
    """获取进程互斥锁，防止多个浏览器同时运行"""
    import time as _time
    waited = 0
    while waited < timeout:
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write(str(_PID))
            return True
        except FileExistsError:
            try:
                with open(LOCK_FILE, "r", encoding="utf-8") as f:
                    old_pid = int(f.read().strip())
                if not is_process_running(old_pid):
                    os.remove(LOCK_FILE)
            except (ValueError, OSError):
                pass
            _time.sleep(1)
            waited += 1
        except OSError:
            _time.sleep(1)
            waited += 1
    return False


def _release_lock():
    """释放进程互斥锁"""
    try:
        if os.path.exists(LOCK_FILE):
            with open(LOCK_FILE, "r") as f:
                pid = int(f.read().strip())
            if pid == _PID:
                os.remove(LOCK_FILE)
    except:
        pass


def _atomic_json_write(path, data):
    """原子写入 JSON，避免进程中断留下 0 字节或半截历史文件。"""
    temp_path = f"{path}.tmp.{_PID}"
    with _DATA_WRITE_LOCK:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)


def _acquire_history_lock(timeout=10):
    """跨进程串行化历史读改写，避免多线程/多实例互相覆盖。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            fd = os.open(HISTORY_LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(str(_PID))
            return True
        except FileExistsError:
            try:
                with open(HISTORY_LOCK_FILE, "r", encoding="utf-8") as stream:
                    old_pid = int(stream.read().strip())
                if not is_process_running(old_pid):
                    os.remove(HISTORY_LOCK_FILE)
            except (ValueError, OSError):
                pass
            time.sleep(0.05)
        except OSError:
            time.sleep(0.05)
    return False


def _release_history_lock():
    try:
        if os.path.exists(HISTORY_LOCK_FILE):
            with open(HISTORY_LOCK_FILE, "r", encoding="utf-8") as stream:
                if int(stream.read().strip()) == _PID:
                    os.remove(HISTORY_LOCK_FILE)
    except (ValueError, OSError):
        pass


def _write_days_history(days):
    """按日合并历史，并在距离上次备份超过三天时备份旧文件。"""
    if not isinstance(days, dict) or not days:
        return False
    if not _acquire_history_lock():
        log("⚠️ 历史记录写入锁超时，跳过本次写入")
        return False
    try:
        history = []
        history_exists = os.path.exists(DAYS_HISTORY)
        if history_exists:
            try:
                with open(DAYS_HISTORY, "r", encoding="utf-8") as stream:
                    raw = json.load(stream)
                if isinstance(raw, list):
                    history = raw
            except Exception:
                # 先保留损坏原件，再用当前数据重建，避免损坏继续阻塞自动续火。
                os.makedirs(HISTORY_BACKUP_DIR, exist_ok=True)
                corrupt_path = os.path.join(HISTORY_BACKUP_DIR, f"spark_days_history_corrupt_{datetime.now(CHINA_TZ).strftime('%Y%m%d_%H%M%S')}.json")
                try:
                    import shutil
                    shutil.copy2(DAYS_HISTORY, corrupt_path)
                except OSError:
                    pass
                history = []

        today_str = datetime.now(CHINA_TZ).strftime("%Y-%m-%d")
        found = False
        for entry in history:
            if isinstance(entry, dict) and entry.get("date") == today_str:
                previous = entry.get("days")
                entry["days"] = {**(previous if isinstance(previous, dict) else {}), **days}
                found = True
                break
        if not found:
            history.append({"date": today_str, "days": days})

        if history_exists:
            os.makedirs(HISTORY_BACKUP_DIR, exist_ok=True)
            backups = [os.path.join(HISTORY_BACKUP_DIR, name) for name in os.listdir(HISTORY_BACKUP_DIR) if name.startswith("spark_days_history_") and name.endswith(".json")]
            newest_backup = max((os.path.getmtime(item) for item in backups if os.path.isfile(item)), default=0)
            if not newest_backup or time.time() - newest_backup >= 3 * 24 * 60 * 60:
                import shutil
                backup_path = os.path.join(HISTORY_BACKUP_DIR, f"spark_days_history_{datetime.now(CHINA_TZ).strftime('%Y%m%d_%H%M%S')}.json")
                shutil.copy2(DAYS_HISTORY, backup_path)

        _atomic_json_write(DAYS_HISTORY, history)
        return True
    finally:
        _release_history_lock()


# ==== 好友数据模型（备注名 / 抖音号 / 头像 三级匹配）====

AVATAR_DIR = os.path.join(SHARED_DATA_DIR, "avatars")
os.makedirs(AVATAR_DIR, exist_ok=True)

FRIEND_NAME_KEY = "name"
FRIEND_ID_KEY = "douyin_id"
FRIEND_AVATAR_KEY = "avatar_file"

# 头像匹配阈值（dHash 64 位汉明距离）
_AVATAR_MATCH_THRESHOLD = 10

TARGET_FRIENDS = []


def _strip_invisible(text):
    if not text:
        return ""
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0"):
        text = text.replace(ch, "")
    return unicodedata.normalize("NFC", text)


def _clean_chat_display_name(text):
    """去掉聊天列表拼接到昵称后的火花标记和进度信息。"""
    cleaned = _strip_invisible((text or "").strip())
    cleaned = re.sub(r"\s*🔥\ufe0f?\s*\d+\s*天?\s*$", "", cleaned)
    cleaned = re.sub(r"\s*重燃中\s*\d+\s*/\s*\d+\s*$", "", cleaned)
    return cleaned.strip()


def _is_group_chat_title(text):
    """抖音群聊标题会在末尾显示人数，例如“群名(536)”。"""
    return bool(re.search(r"[（(]\s*\d+\s*[）)]\s*$", _clean_chat_display_name(text)))


def normalize_friend(user):
    """把配置里的字符串或字典统一成好友对象 {name, douyin_id, avatar_file}。"""
    if isinstance(user, dict):
        return {
            FRIEND_NAME_KEY: _strip_invisible((user.get(FRIEND_NAME_KEY) or "").strip()),
            FRIEND_ID_KEY: (user.get(FRIEND_ID_KEY) or "").strip(),
            FRIEND_AVATAR_KEY: (user.get(FRIEND_AVATAR_KEY) or "").strip(),
        }
    if isinstance(user, str):
        return {FRIEND_NAME_KEY: _strip_invisible(user.strip()), FRIEND_ID_KEY: "", FRIEND_AVATAR_KEY: ""}
    return None


def _read_friends_from_config():
    users = []
    try:
        if os.path.exists(_CONFIG_FILE):
            with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            users = cfg.get("target_users") or []
    except Exception:
        users = []
    friends = []
    seen = set()
    for u in users:
        fr = normalize_friend(u)
        if not fr or not fr[FRIEND_NAME_KEY]:
            continue
        if fr[FRIEND_NAME_KEY] in seen:
            continue
        seen.add(fr[FRIEND_NAME_KEY])
        friends.append(fr)
    return friends


def reload_friends():
    """重新从配置读取好友列表，同步 TARGET_USERS 名字列表。"""
    global TARGET_FRIENDS, TARGET_USERS
    TARGET_FRIENDS = _read_friends_from_config()
    TARGET_USERS = [f[FRIEND_NAME_KEY] for f in TARGET_FRIENDS]


def _rebind_paths():
    """根据 SHARED_DATA_DIR 重新计算全部数据文件路径（engine.py 注入数据目录时调用）。"""
    global _CONFIG_FILE, COOKIE_FILE, STATE_FILE, STREAK_FILE, LOG_FILE
    global DAYS_CACHE, DAYS_HISTORY, HISTORY_BACKUP_DIR, HISTORY_LOCK_FILE, CONFIRM_FILE, LOGIN_CHECK_FILE
    global AVATARS_FILE, LOCK_FILE, AVATAR_DIR
    _CONFIG_FILE = os.path.join(SHARED_DATA_DIR, "spark_config.json")
    COOKIE_FILE = os.path.join(SHARED_DATA_DIR, "cookie_export.json")
    STATE_FILE = os.path.join(SHARED_DATA_DIR, ".spark_state")
    STREAK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_streak")
    LOG_FILE = os.path.join(SHARED_DATA_DIR, ".spark_log")
    DAYS_CACHE = os.path.join(SHARED_DATA_DIR, ".spark_days_cache")
    DAYS_HISTORY = os.path.join(SHARED_DATA_DIR, ".spark_days_history")
    HISTORY_BACKUP_DIR = os.path.join(SHARED_DATA_DIR, "history_backups")
    HISTORY_LOCK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_days_history.lock")
    CONFIRM_FILE = os.path.join(SHARED_DATA_DIR, ".spark_confirm")
    LOGIN_CHECK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_login_check")
    AVATARS_FILE = os.path.join(SHARED_DATA_DIR, ".spark_avatars")
    LOCK_FILE = os.path.join(SHARED_DATA_DIR, ".spark_lock")
    AVATAR_DIR = os.path.join(SHARED_DATA_DIR, "avatars")
    os.makedirs(AVATAR_DIR, exist_ok=True)
    reload_friends()


reload_friends()


def _avatar_path_for(friend):
    name = friend.get(FRIEND_NAME_KEY) or "friend"
    safe = re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "friend"
    return os.path.join(AVATAR_DIR, safe + ".png")


def _dhash_of_bytes(page, img_bytes):
    """在页面内用 canvas 计算 9x8 灰度差值哈希，返回 64 位 01 字符串。"""
    import base64 as _b64
    b64 = "data:image/png;base64," + _b64.b64encode(img_bytes).decode("ascii")
    try:
        return page.evaluate(
            """async (b64) => {
                const img = new Image();
                img.src = b64;
                try { await img.decode(); } catch (e) { return null; }
                const c = document.createElement('canvas');
                c.width = 9; c.height = 8;
                const ctx = c.getContext('2d');
                ctx.drawImage(img, 0, 0, 9, 8);
                const d = ctx.getImageData(0, 0, 9, 8).data;
                let bits = '';
                for (let y = 0; y < 8; y++) {
                    for (let x = 0; x < 8; x++) {
                        const g = (i) => 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
                        bits += g((y * 9 + x) * 4) > g((y * 9 + x + 1) * 4) ? '1' : '0';
                    }
                }
                return bits;
            }""",
            b64,
        )
    except Exception:
        return None


def _dhash_distance(a, b):
    if not a or not b or len(a) != len(b):
        return 64
    return sum(1 for x, y in zip(a, b) if x != y)


def _download_image_bytes(page, src):
    """用当前浏览上下文下载图片字节（page.request 可带 Cookie，规避 CORS）。"""
    if not src:
        return None
    try:
        resp = page.request.get(src, timeout=15000)
        if resp.ok:
            return resp.body()
    except Exception:
        pass
    try:
        import base64 as _b64
        data = page.evaluate(
            """async (src) => {
                const r = await fetch(src);
                if (!r.ok) return null;
                const buf = await r.arrayBuffer();
                let bin = '';
                const bytes = new Uint8Array(buf);
                const chunk = 0x8000;
                for (let i = 0; i < bytes.length; i += chunk) {
                    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                }
                return btoa(bin);
            }""",
            src,
        )
        if data:
            return _b64.b64decode(data)
    except Exception:
        pass
    return None


def _save_friend_avatar(page, friend, img_bytes=None, img_src=None):
    """保存好友头像文件并更新 .spark_avatars 缓存（data URL，供界面显示）。"""
    if not img_bytes and img_src:
        img_bytes = _download_image_bytes(page, img_src)
    if not img_bytes:
        return None
    path = _avatar_path_for(friend)
    try:
        import base64 as _b64
        with _DATA_WRITE_LOCK:
            with open(path, "wb") as f:
                f.write(img_bytes)
            avatars = {}
            if os.path.exists(AVATARS_FILE):
                with open(AVATARS_FILE, "r", encoding="utf-8") as f:
                    avatars = json.load(f)
            avatars[friend[FRIEND_NAME_KEY]] = "data:image/png;base64," + _b64.b64encode(img_bytes).decode("ascii")
            with open(AVATARS_FILE, "w", encoding="utf-8") as f:
                json.dump(avatars, f, ensure_ascii=False)
    except Exception:
        return None
    return path


def _get_active_chat_title(page):
    """读取右侧聊天窗口顶部标题，返回标题或 None。"""
    try:
        titles = page.evaluate(
            """() => {
                const preferred = Array.from(document.querySelectorAll('[class~="RightPanelHeadertitle"]'));
                const preferredTexts = preferred.map(el => (el.textContent || '').trim()).filter(Boolean);
                if (preferredTexts.length) return preferredTexts;
                const minX = window.innerWidth * 0.2;
                const out = [];
                document.querySelectorAll('h1,h2,h3,h4,header,div,span,[class*="title"],[class*="name"]').forEach(el => {
                    const t = (el.textContent || '').trim();
                    if (!t || t.length > 40) return;
                    const r = el.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0 && r.x >= minX && r.y < 150) out.push(t);
                });
                return out;
            }"""
        )
        for t in titles or []:
            if t:
                return _clean_chat_display_name(t)
    except Exception:
        pass
    return None


def _get_active_chat_kind(page):
    """返回 friend/group/unknown；群聊人数括号是硬禁止条件。"""
    try:
        return page.evaluate(
            """() => {
                const headers = Array.from(document.querySelectorAll('[class*="RightPanelHeader"]'));
                for (const header of headers) {
                    const r = header.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) continue;
                    const text = (header.innerText || header.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (/[（(]\\s*\\d+\\s*[）)](?:\\s*🔥?\\s*\\d+\\s*天?)?$/.test(text)) return 'group';
                    if (header.querySelector('.commonConversationIconnoDrag')) return 'group';
                    if (header.querySelector('.commonIMAvataravatarContainer, [class*="RightPanelHeadertitle"]')) return 'friend';
                }
                return 'unknown';
            }"""
        ) or "unknown"
    except Exception:
        return "unknown"


def _get_chat_header_avatar(page):
    """返回聊天窗口头部头像的 src 与字节。"""
    try:
        src = page.evaluate(
            """() => {
                const minX = window.innerWidth * 0.2;
                const headerImages = Array.from(document.querySelectorAll('[class*="RightPanelHeader"] img')).filter(img => {
                    const r = img.getBoundingClientRect();
                    return img.src && r.width >= 24 && r.width <= 96 && r.height >= 24 && r.height <= 96 && r.x >= minX && r.y < 100;
                });
                if (headerImages.length) return headerImages[0].src;
                let best = null;
                document.querySelectorAll('img').forEach(img => {
                    const r = img.getBoundingClientRect();
                    const s = img.src || '';
                    if (!s || r.width < 24 || r.width > 96 || r.height < 24 || r.height > 96) return;
                    if (r.x < minX || r.y > 200) return;
                    if (!best) best = s;
                });
                return best;
            }"""
        )
        if not src:
            return None, None
        return src, _download_image_bytes(page, src)
    except Exception:
        return None, None


def _extract_douyin_id_from_text(text):
    m = re.search(r"抖音号\s*[:：]?\s*([A-Za-z0-9_.\-]{3,40})", text or "")
    return m.group(1) if m else ""


def _extract_douyin_id_via_panel(page):
    """从聊天头像打开的个人页读取「抖音号」，不把聊天页文本当成个人页。"""
    try:
        body = page.locator("body").first.inner_text()[:20000]
    except Exception:
        body = ""
    found = _extract_douyin_id_from_text(body)
    if found:
        return found

    original_url = page.url
    profile_card = page.locator('[data-apm-action="个人页卡片"]').first
    try:
        has_profile_card = profile_card.count() > 0 and profile_card.is_visible(timeout=1500)
    except Exception:
        has_profile_card = False

    # 抖音聊天页的头像卡片会打开新的个人页标签；优先读取新页的正文。
    if has_profile_card:
        popup = None
        try:
            with page.context.expect_page(timeout=5000) as page_info:
                profile_card.click(timeout=5000)
            popup = page_info.value
            popup.wait_for_load_state("domcontentloaded", timeout=30000)
            time.sleep(2)
            try:
                body = popup.locator("body").first.inner_text()[:30000]
            except Exception:
                body = ""
            found = _extract_douyin_id_from_text(body)
            try:
                popup.close()
            except Exception:
                pass
            if found:
                return found
        except Exception:
            if popup:
                try:
                    popup.close()
                except Exception:
                    pass

        # 某些版本会在当前标签页打开个人页，读取后回到聊天页。
        try:
            time.sleep(2)
            body = page.locator("body").first.inner_text()[:30000]
            found = _extract_douyin_id_from_text(body)
            if page.url != original_url:
                page.go_back(wait_until="domcontentloaded", timeout=30000)
                time.sleep(1)
            if found:
                return found
        except Exception:
            pass

    # 兼容未渲染个人页卡片的旧版页面：点击聊天头部头像，读取弹出的资料面板。
    try:
        clicked = page.evaluate(
            """() => {
                const minX = window.innerWidth * 0.2;
                const imgs = Array.from(document.querySelectorAll('img'));
                const cand = imgs.find(img => {
                    const r = img.getBoundingClientRect();
                    const s = img.src || '';
                    return s && r.width >= 24 && r.width <= 96 && r.height >= 24 && r.height <= 96 && r.x >= minX && r.y < 200;
                });
                if (cand) { cand.click(); return true; }
                return false;
            }"""
        )
        if clicked:
            time.sleep(2)
            try:
                body = page.locator("body").first.inner_text()[:20000]
            except Exception:
                body = ""
            found = _extract_douyin_id_from_text(body)
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            time.sleep(0.4)
            try:
                page.mouse.click(60, 500)
            except Exception:
                pass
            time.sleep(0.4)
    except Exception:
        pass
    return found or ""


def _scan_search_results(page, max_items=10):
    """扫描搜索下拉结果，返回 [{index, name, src}]。"""
    try:
        return page.evaluate(
            """(maxItems) => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('img').forEach((img, index) => {
                    const src = img.src || '';
                    if (!src || src.startsWith('data:') || src.includes('svg')) return;
                    const r = img.getBoundingClientRect();
                    if (r.width < 28 || r.height < 28 || r.width > 160 || r.height > 160) return;
                    if (r.y > window.innerHeight * 0.6) return;
                    if (seen.has(src)) return;
                    seen.add(src);
                    let name = '';
                    const li = img.closest('li') || img.closest('[class*="item"]') || img.parentElement;
                    if (li) name = (li.textContent || '').trim().slice(0, 120);
                    out.push({ index, name, src });
                });
                return out.slice(0, maxItems);
            }""",
            max_items,
        )
    except Exception:
        return []


def _find_search_input(page):
    search_selectors = [
        'input[placeholder="搜索"]',
        'input[placeholder*="搜索"]',
        'input[class*="search"]:visible',
        'input[class*="search-input"]',
        'input[data-e2e="search-input"]',
        '[class*="search"] input:visible',
        'span[class*="search"] + input',
    ]
    for sel in search_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=1500):
                return loc
        except Exception:
            continue
    return None


def _fill_search(page, keyword):
    inp = _find_search_input(page)
    if inp is None:
        return False
    try:
        inp.click(timeout=5000)
        time.sleep(0.6)
        inp.fill("")
        time.sleep(0.2)
        inp.type(keyword, delay=40)
        time.sleep(2)
        return True
    except Exception:
        return False


def _click_send_button(page):
    for send_selector in [
        'text=发消息', 'text=发私信',
        'button:has-text("发消息")', 'button:has-text("发私信")',
    ]:
        try:
            btn = page.locator(send_selector).first
            if btn.count() > 0 and btn.is_visible(timeout=800):
                btn.click(timeout=5000)
                time.sleep(1.5)
                return True
        except Exception:
            continue
    return False


def _click_private_search_result(page, keyword):
    """只点击精确匹配且没有人数括号的好友会话，绝不点击泛化的“发消息”。"""
    try:
        result = page.evaluate(
            """(target) => {
                const clean = (value) => (value || '')
                    .replace(/\\u200b|\\u200c|\\u200d|\\ufeff|\\u00a0/g, '')
                    .replace(/\\s+/g, ' ').trim()
                    .replace(/\\s*[🔥]\\s*\\d+\\s*$/, '')
                    .replace(/\\s*重燃中\\s*\\d+\\s*\\/\\s*\\d+\\s*$/, '')
                    .trim();
                const isGroup = (value) => /\\(\\s*\\d+\\s*\\)\\s*$/.test(clean(value));
                const searchItems = Array.from(document.querySelectorAll('[class*="SearchPanelitembox"]'));
                const searchItem = searchItems.find((candidate) => {
                    const title = candidate.querySelector('[class*="SearchPanelitemtitle"]');
                    const titleText = title?.textContent || '';
                    return clean(titleText) === target && !isGroup(titleText);
                });
                if (searchItem) {
                    const chatButton = searchItem.querySelector('[class*="SearchPanelitemchat_btn"]');
                    (chatButton || searchItem).click();
                    return { clicked: true, name: target, source: 'search_panel' };
                }
                const rows = Array.from(document.querySelectorAll('[data-e2e="conversation-item"]'));
                const row = rows.find((candidate) => {
                    const title = candidate.querySelector('.conversationConversationItemtitle');
                    const rawName = title?.textContent || '';
                    const name = clean(rawName);
                    return name === target && !isGroup(rawName) &&
                        !candidate.querySelector('.commonConversationIconnoDrag') &&
                        !!candidate.querySelector('.commonIMAvataravatarContainer');
                });
                if (!row) return { clicked: false, reason: 'private_result_not_found' };
                row.scrollIntoView({ block: 'center' });
                (row.querySelector('.conversationConversationItemrowArea2') || row).click();
                return { clicked: true, name: clean(row.querySelector('.conversationConversationItemtitle')?.textContent) || target };
            }""",
            keyword,
        )
        if result and result.get("clicked"):
            time.sleep(1.5)
            return True
    except Exception:
        pass
    return False


def _click_result_img(page, index):
    try:
        ok = page.evaluate(
            """(idx) => {
                const el = document.querySelectorAll('img')[idx];
                if (!el) return false;
                el.scrollIntoView({ block: 'center' });
                el.click();
                return true;
            }""",
            index,
        )
        time.sleep(1.5)
        return bool(ok)
    except Exception:
        return False


def _enter_chat_fallback(page):
    for sel in [
        'text=发消息', 'text=发私信',
        'button:has-text("发消息")', 'button:has-text("私信")',
        'span:has-text("发消息")', 'span:has-text("私信")',
    ]:
        try:
            btn = page.locator(sel).first
            if btn.count() > 0 and btn.is_visible(timeout=800):
                btn.click(timeout=5000)
                time.sleep(1.5)
                return True
        except Exception:
            continue
    return False


def _wait_chat_ready(page, expected_title="", previous_title="", timeout=_CHAT_INPUT_READY_TIMEOUT):
    """等待目标会话切换完成，不能只因旧会话输入框存在就判定就绪。"""
    deadline = time.time() + timeout
    input_el = page.locator('[contenteditable="true"]').first
    expected_title = _clean_chat_display_name(expected_title)
    previous_title = _clean_chat_display_name(previous_title)
    while time.time() < deadline:
        _dismiss_trust_dialog(page)
        try:
            if input_el.is_visible(timeout=800):
                # 输入框在旧会话中也会常驻，必须等待聊天顶部标题确认会话已切换。
                time.sleep(1.5)
                _dismiss_trust_dialog(page)
                current_title = _clean_chat_display_name(_get_active_chat_title(page) or "")
                if not current_title or _is_group_chat_title(current_title):
                    time.sleep(0.5)
                    continue
                if expected_title and current_title == expected_title:
                    return True
                if previous_title and current_title != previous_title:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    log(f"  ⚠️ 会话未在 {timeout}s 内切换完成，未发送消息")
    return False


def _search_and_open(page, keyword):
    """搜索关键词并打开会话。"""
    if not _fill_search(page, keyword):
        return False
    # 只能点击精确的好友会话行；不能点击页面上第一个“发消息”按钮。
    previous_title = _get_active_chat_title(page) or ""
    if _click_private_search_result(page, keyword) and _wait_chat_ready(
        page, expected_title=keyword, previous_title=previous_title,
    ):
        return True
    return False


def _search_and_open_by_avatar(page, friend, stored_path):
    """名字与抖音号都失败时：扫描搜索结果头像与历史头像比对后打开会话。"""
    if not _fill_search(page, friend[FRIEND_NAME_KEY]):
        return False
    try:
        with open(stored_path, "rb") as f:
            stored_bytes = f.read()
    except Exception:
        return False
    stored_hash = _dhash_of_bytes(page, stored_bytes)
    if not stored_hash:
        return False
    candidates = _scan_search_results(page)
    best = None
    best_dist = 999
    for cand in candidates:
        img_bytes = _download_image_bytes(page, cand.get("src"))
        if not img_bytes:
            continue
        dh = _dhash_of_bytes(page, img_bytes)
        dist = _dhash_distance(stored_hash, dh)
        if dist < best_dist:
            best_dist = dist
            best = cand
        if dist <= _AVATAR_MATCH_THRESHOLD:
            break
    if best is None or best_dist > _AVATAR_MATCH_THRESHOLD:
        log(f"  🖼️ 头像匹配未命中（最佳距离 {best_dist}）")
        return False
    log(f"  🖼️ 头像匹配命中候选（距离 {best_dist}）")
    previous_title = _get_active_chat_title(page) or ""
    if _click_result_img(page, best.get("index")):
        if _wait_chat_ready(page, expected_title=friend[FRIEND_NAME_KEY], previous_title=previous_title):
            return True
    return _enter_chat_fallback(page) and _wait_chat_ready(
        page, expected_title=friend[FRIEND_NAME_KEY], previous_title=previous_title,
    )


def _verify_chat_target(page, friend, title):
    """校验当前聊天窗口属于目标好友；群聊或无法判定的窗口一律禁止发送。"""
    name = friend[FRIEND_NAME_KEY]
    chat_kind = _get_active_chat_kind(page)
    if _is_group_chat_title(title) or chat_kind == "group":
        log(f"  ⛔ 检测到群聊窗口「{title or name}」，禁止发送")
        return False, name
    if chat_kind == "friend" and title and name and title == name:
        return True, title
    return False, name


def _send_message_into_chat(page, msg):
    try:
        input_el = page.locator('[contenteditable="true"]').first
        input_el.click(timeout=10000)
        time.sleep(0.5)
        input_el.type(msg, delay=40)
        time.sleep(1)
        page.keyboard.press("Enter")
        time.sleep(2)
        return True
    except Exception as e:
        log(f"❌ 消息输入失败: {e}")
        return False


def _migrate_cache_key(path, field, old_name, new_name):
    """改名时同步迁移缓存文件里的键名。"""
    try:
        if not os.path.exists(path) or not new_name:
            return
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        def _swap(d):
            if isinstance(d, dict):
                for k in list(d.keys()):
                    if k == old_name and new_name not in d:
                        d[new_name] = d.pop(k)

        if field:
            _swap(data.get(field, {}))
        elif isinstance(data, dict):
            _swap(data)
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    _swap(item.get("days", {}))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _update_friend_in_config_unlocked(old_name, new_name=None, douyin_id=None, avatar_file=None):
    """更新 spark_config.json 中的好友字段；成功后同步全局列表并迁移缓存键。"""
    try:
        if not os.path.exists(_CONFIG_FILE):
            return False
        with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        users = cfg.get("target_users") or []
        changed = False
        new_users = []
        seen_names = set()
        for u in users:
            fr = normalize_friend(u)
            if not fr or not fr[FRIEND_NAME_KEY]:
                continue
            # 仅更新首个同名记录，并顺带去重（防重复发送）
            if fr[FRIEND_NAME_KEY] in seen_names:
                continue
            if not changed and fr[FRIEND_NAME_KEY] == old_name:
                if new_name:
                    fr[FRIEND_NAME_KEY] = new_name
                if douyin_id:
                    fr[FRIEND_ID_KEY] = douyin_id
                if avatar_file:
                    fr[FRIEND_AVATAR_KEY] = avatar_file
                changed = True
            seen_names.add(fr[FRIEND_NAME_KEY])
            new_users.append(fr)
        if changed:
            cfg["target_users"] = new_users
            with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            if new_name:
                _migrate_cache_key(DAYS_CACHE, "days", old_name, new_name)
                _migrate_cache_key(DAYS_HISTORY, None, old_name, new_name)
                _migrate_cache_key(AVATARS_FILE, None, old_name, new_name)
            reload_friends()
        return changed
    except Exception as e:
        log(f"⚠️ 更新好友配置失败: {e}")
        return False


def update_friend_in_config(old_name, new_name=None, douyin_id=None, avatar_file=None):
    with _DATA_WRITE_LOCK:
        return _update_friend_in_config_unlocked(old_name, new_name, douyin_id, avatar_file)


def send_to_friend(page, friend, msg):
    """多层级定位并发送：
    1) 按备注名搜索；2) 按抖音号搜索；3) 头像匹配搜索结果。
    成功且标题变化时自动改名，并保存头像/补齐抖音号。
    返回 {'ok': bool, 'name': str, 'douyin_id': str}
    """
    name = friend.get(FRIEND_NAME_KEY, "")
    douyin_id = friend.get(FRIEND_ID_KEY) or ""
    avatar_file = friend.get(FRIEND_AVATAR_KEY) or ""
    stored_path = os.path.join(AVATAR_DIR, avatar_file) if avatar_file else _avatar_path_for(friend)

    strategies = [("name", name)]
    if douyin_id and douyin_id != name:
        strategies.append(("douyin_id", douyin_id))
    if os.path.exists(stored_path):
        strategies.append(("avatar", stored_path))

    for kind, key in strategies:
        log(f"  🔍 [{kind}] 尝试定位「{name}」...")
        try:
            if kind == "avatar":
                ok = _search_and_open_by_avatar(page, friend, stored_path)
            else:
                ok = _search_and_open(page, key)
        except Exception as e:
            log(f"  ⚠️ 定位异常: {e}")
            ok = False
        if not ok:
            continue

        title = _clean_chat_display_name(_get_active_chat_title(page) or "")
        verified, new_name = _verify_chat_target(page, friend, title)
        if not verified:
            log(f"  ❌ [{kind}] 当前窗口不是「{name}」，跳过以避免误发")
            continue

        if not _send_message_into_chat(page, msg):
            log(f"  ❌ [{kind}] 消息发送失败")
            continue

        log(f"  ✅ 已发送 → 「{new_name or name}」")
        saved_file = None
        src, img_bytes = _get_chat_header_avatar(page)
        if img_bytes:
            saved_path = _save_friend_avatar(page, {FRIEND_NAME_KEY: new_name}, img_bytes=img_bytes)
            if saved_path:
                saved_file = os.path.basename(saved_path)
                log(f"  📸 头像已保存: {saved_file}")
        # 抖音号识别只在“识别好友”操作中执行；发送流程不点击头像，
        # 保证发送成功后的截图仍然停留在刚刚校验过的私聊窗口。
        found_id = ""
        if new_name != name or found_id or saved_file:
            update_friend_in_config(
                old_name=name,
                new_name=(new_name if new_name != name else None),
                douyin_id=(found_id or None),
                avatar_file=saved_file,
            )
        return {"ok": True, "name": new_name, "douyin_id": found_id or douyin_id}

    return {"ok": False, "name": name, "douyin_id": douyin_id, "error": "未找到匹配的私聊会话或当前窗口校验未通过"}


def _save_spark_screenshot(page, display_name, shot_time):
    """把已校验私聊窗口原子保存到共享数据目录，避免半截 PNG。"""
    ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
    os.makedirs(ss_dir, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|]', "_", display_name).strip() or "friend"
    final_path = os.path.join(ss_dir, f"{shot_time.strftime('%Y-%m-%d')}_{safe}.png")
    temp_path = final_path + ".tmp.png"
    try:
        page.screenshot(path=temp_path, full_page=False)
        if not os.path.isfile(temp_path) or os.path.getsize(temp_path) <= 0:
            return None
        os.replace(temp_path, final_path)
        return final_path
    except Exception as e:
        log(f"  ⚠️ 截图保存失败: {e}")
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        return None


def _send_friend_worker(friend, msg, cookies, shot_time):
    """单个好友独立浏览器会话；每个 worker 只允许操作一个私聊。"""
    browser = None
    playwright_ctx = None
    name = friend.get(FRIEND_NAME_KEY, "")
    try:
        playwright_ctx = sync_playwright()
        p = playwright_ctx.__enter__()
        launch_kwargs = {"headless": HEADLESS}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
        )
        context.add_cookies(cookies)
        page = context.new_page()
        page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=120000)
        if not _wait_until_page_ready(page, timeout=_CHAT_PAGE_READY_TIMEOUT):
            return {"ok": False, "name": name, "douyin_id": "", "error": "聊天页加载超时，未执行发送"}
        if _is_memory_error_page(page):
            return {"ok": False, "name": name, "douyin_id": "", "memoryError": True, "error": "浏览器提示 Out of memory"}
        _dismiss_trust_dialog(page)
        _raise_if_captcha(page)
        result = send_to_friend(page, friend, msg)
        if result.get("ok"):
            final_name = result.get("name") or name
            shot = _save_spark_screenshot(page, final_name, shot_time)
            result["screenshot"] = shot
            if shot:
                log(f"  📸 火花截图已保存: {os.path.basename(shot)}")
        return result
    except LoginExpiredException:
        raise
    except RiskVerificationRequired:
        raise
    except Exception as e:
        log(f"  ❌ 「{name}」worker 异常: {e}")
        error_text = str(e)
        return {"ok": False, "name": name, "douyin_id": "", "memoryError": _is_memory_error_text(error_text), "error": error_text}
    finally:
        try:
            if browser:
                browser.close()
        except Exception:
            pass
        if playwright_ctx is not None:
            try:
                playwright_ctx.__exit__(None, None, None)
            except Exception:
                pass


def _is_memory_error_text(text):
    normalized = str(text or "").lower().replace("_", " ").replace("-", " ")
    return any(marker in normalized for marker in (
        "out of memory", "not enough memory", "memoryerror", "err oom", "oom",
        "内存不足", "内存溢出", "内存不够",
    ))


def _is_memory_error_page(page):
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    try:
        body = page.locator("body").first.inner_text(timeout=1000)[:3000]
    except Exception:
        body = ""
    return _is_memory_error_text(f"{title}\n{body}")


def _run_spark_session_parallel(force=False):
    """最多 8 个独立浏览器并发；检测内存提示后本轮降至 2/1 个并发。"""
    global LAST_SEND_RESULTS
    LAST_SEND_RESULTS = {}
    now = datetime.now(CHINA_TZ)
    msg_template = "[Auto]火花火花！{time}"
    try:
        if os.path.exists(_CONFIG_FILE):
            with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            msg_template = cfg.get("message_template") or msg_template
    except Exception:
        pass
    msg = msg_template.replace("{time}", now.strftime("%Y-%m-%d %H:%M:%S"))
    with open(COOKIE_FILE, "r", encoding="utf-8") as f:
        cookies = normalize_cookies(json.load(f), ".douyin.com")

    friends = []
    seen = set()
    selected_names = set(TARGET_USERS)
    for friend in TARGET_FRIENDS:
        name = friend.get(FRIEND_NAME_KEY, "")
        if name and name in selected_names and name not in seen:
            seen.add(name)
            friends.append(dict(friend))
    log(f"🚀 并发续火花启动: {len(friends)} 人，初始最大 8 线程")
    if not friends:
        return False

    result_by_name = {}
    interrupted = None
    pending = list(friends)
    workers = min(8, len(pending))
    retried_after_memory = set()
    while pending:
        batch = pending[:workers]
        pending = pending[workers:]
        memory_detected = False
        memory_retry = []
        log(f"🚀 本批次启动 {len(batch)} 个浏览器，并发 {workers}")
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="spark") as pool:
            futures = {pool.submit(_send_friend_worker, friend, msg, cookies, now): friend for friend in batch}
            for future in as_completed(futures):
                friend = futures[future]
                name = friend.get(FRIEND_NAME_KEY, "")
                try:
                    result = future.result()
                except (LoginExpiredException, RiskVerificationRequired) as exc:
                    interrupted = exc
                    result_by_name[name] = False
                    continue
                except Exception as e:
                    log(f"❌ 「{name}」发送异常: {e}")
                    result = {"ok": False, "name": name, "memoryError": _is_memory_error_text(e)}
                if result.get("ok"):
                    result_by_name[name] = True
                    log(f"✅ 「{result.get('name') or name}」发送成功")
                else:
                    result_by_name[name] = False
                    if result.get("memoryError"):
                        memory_detected = True
                        if name not in retried_after_memory:
                            retried_after_memory.add(name)
                            memory_retry.append(friend)
                        log(f"⚠️ 「{name}」检测到浏览器内存不足，本轮降低并发")
                    else:
                        log(f"❌ 「{name}」发送失败，未写入消息")
        if interrupted:
            break
        if memory_detected:
            next_workers = 1 if workers <= 2 else 2
            if workers != next_workers:
                workers = next_workers
                log(f"⚠️ 检测到 Out of memory，后续任务并发降至 {workers}")
            pending = memory_retry + pending
    all_ok = all(result_by_name.get(friend.get(FRIEND_NAME_KEY, ""), False) for friend in friends)
    LAST_SEND_RESULTS = {
        friend[FRIEND_NAME_KEY]: result_by_name.get(friend[FRIEND_NAME_KEY], False)
        for friend in friends
    }
    if interrupted:
        raise interrupted
    try:
        reload_friends()
        _update_spark_days(force=True)
    except Exception as e:
        log(f"⚠️ 并发发送后刷新火花天数失败: {e}")
    return all_ok


def identify_friend(keyword):
    """独立会话：搜索好友，识别抖音号并保存头像。"""
    if not os.path.exists(COOKIE_FILE):
        return {"success": False, "error": "Cookie 文件不存在"}
    result = {"success": False, "name": keyword, "douyin_id": "", "avatar_file": ""}
    _p = None
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        cookies = normalize_cookies(raw, ".douyin.com")
        _p = sync_playwright()
        p = _p.__enter__()
        launch_kwargs = {"headless": HEADLESS}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        )
        context.add_cookies(cookies)
        page = context.new_page()
        page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=120000)
        _wait_until_page_ready(page)
        _raise_if_captcha(page)
        if not _search_and_open(page, keyword):
            return {**result, "error": "搜索不到该好友"}
        title = _clean_chat_display_name(_get_active_chat_title(page) or keyword)
        douyin_id = _extract_douyin_id_via_panel(page)
        src, img_bytes = _get_chat_header_avatar(page)
        saved_file = ""
        if img_bytes:
            saved = _save_friend_avatar(page, {FRIEND_NAME_KEY: title}, img_bytes=img_bytes)
            if saved:
                saved_file = os.path.basename(saved)
        result = {
            "success": True,
            "name": title,
            "douyin_id": douyin_id,
            "avatar_file": saved_file,
        }
        try:
            browser.close()
        except Exception:
            pass
        return result
    except LoginExpiredException:
        return {**result, "error": "Cookie 已过期"}
    except Exception as e:
        return {**result, "error": str(e)}
    finally:
        if _p is not None:
            try:
                _p.__exit__(None, None, None)
            except Exception:
                pass


def identify_self():
    """打开个人页，识别当前账户的抖音号、头像和名称。"""
    if not os.path.exists(COOKIE_FILE):
        return {"success": False, "error": "Cookie 文件不存在"}
    result = {"success": False, "name": "", "douyin_id": "", "avatar_file": ""}
    playwright_context = None
    browser = None
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            cookies = normalize_cookies(json.load(f), ".douyin.com")
        playwright_context = sync_playwright()
        p = playwright_context.__enter__()
        launch_kwargs = {"headless": HEADLESS}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36")
        context.add_cookies(cookies)
        page = context.new_page()
        page.goto("https://www.douyin.com/user/self", wait_until="domcontentloaded", timeout=120000)
        _wait_until_page_ready(page, selectors=['body', 'main', 'h1'])
        body = page.locator("body").first.inner_text()[:30000]
        douyin_id = _extract_douyin_id_from_text(body)
        if not douyin_id:
            douyin_id = page.locator('[data-e2e*="user-id"], [class*="user-id"], [class*="抖音号"]').first.inner_text(timeout=2000).strip()
            douyin_id = _extract_douyin_id_from_text("抖音号 " + douyin_id) or douyin_id
        name = ""
        for selector in ['h1', '[data-e2e="user-info-name"]', '[class*="user-info"] [class*="name"]']:
            try:
                candidate = page.locator(selector).first.inner_text(timeout=1500).strip()
                if candidate and len(candidate) <= 80 and "抖音号" not in candidate:
                    name = candidate
                    break
            except Exception:
                pass
        if not name:
            name = (page.title() or "").replace(" - 抖音", "").strip()
        avatar_src = page.locator('img[src*="douyinpic"], img[alt*="头像"], img').first.get_attribute("src")
        avatar_file = ""
        if avatar_src:
            saved = _save_friend_avatar(page, {FRIEND_NAME_KEY: name or "self"}, img_src=avatar_src)
            if saved:
                avatar_file = os.path.basename(saved)
        return {"success": bool(name or douyin_id), "name": name, "douyin_id": douyin_id, "avatar_file": avatar_file}
    except LoginExpiredException:
        return {**result, "error": "Cookie 已过期"}
    except Exception as e:
        return {**result, "error": str(e)}
    finally:
        if browser is not None:
            try: browser.close()
            except Exception: pass
        if playwright_context is not None:
            try: playwright_context.__exit__(None, None, None)
            except Exception: pass


def _check_login_status_playwright_detail():
    """实测 Cookie 状态；仅页面明确要求登录时才确认 valid=False。"""
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        cookies = normalize_cookies(raw, ".douyin.com")
    except Exception as e:
        return {"valid": False, "confirmed": True, "error": f"Cookie 文件无法读取: {e}"}
    if not cookies:
        return {"valid": False, "confirmed": True, "error": "Cookie 文件中没有可用条目"}

    # 并发锁：避免多个检测实例同时开浏览器
    if not _acquire_lock():
        log("⚠️ 已有浏览器在运行，登录检测跳过")
        return {"valid": None, "confirmed": False, "error": "已有浏览器在运行"}

    browser = None
    try:
        with sync_playwright() as p:
            # 登录检测始终用 headless，不与用户手动登录的浏览器冲突
            launch_kwargs = {"headless": True}
            if CHROMIUM_EXECUTABLE:
                launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies(cookies)
            page = context.new_page()
            page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=30000)
            ready = _wait_until_page_ready(page, timeout=60, stop_for_login=True)
            _raise_if_captcha(page)
            if _login_required(page):
                return {"valid": False, "confirmed": True}
            if not ready:
                return {"valid": None, "confirmed": False, "error": "聊天页加载超时"}
            return {"valid": True, "confirmed": True}
    except Exception as e:
        # 网络波动、浏览器启动失败等不等于 Cookie 失效，绝不能据此把用户赶回登录页。
        log(f"⚠️ 登录实测未完成，保留当前登录状态: {e}")
        return {"valid": None, "confirmed": False, "error": str(e)}
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        _release_lock()


def _check_login_status_playwright():
    """兼容旧调用：检测不确定时保守地维持现有登录态。"""
    status = _check_login_status_playwright_detail()
    return status.get("valid") is not False


def _invalidate_login_cache():
    """清除登录状态缓存，强制下次调用做个实测检查"""
    try:
        if os.path.exists(LOGIN_CHECK_FILE):
            os.remove(LOGIN_CHECK_FILE)
    except:
        pass


def get_cookie_valid_status():
    """返回 Cookie 有效性状态（缓存最多 1 小时，网络异常不判定为失效）。"""
    now = datetime.now(CHINA_TZ)
    if os.path.exists(LOGIN_CHECK_FILE):
        try:
            with open(LOGIN_CHECK_FILE, "r", encoding="utf-8") as f:
                st = json.load(f)
            last = datetime.fromisoformat(st.get("checked_at", "2000-01-01"))
            if (now - last).total_seconds() < _COOKIE_CHECK_INTERVAL:
                if st.get("confirmed") is True or (
                    st.get("valid") is True and "confirmed" not in st
                ):
                    return st
        except:
            pass
    # 实测：只有明确出现登录页或 Cookie 文件不可用时才标记失效。
    checked = _check_login_status_playwright_detail()
    if checked.get("valid") is None:
        return {
            "valid": True,
            "confirmed": False,
            "checked_at": now.isoformat(),
            "error": checked.get("error", "登录实测未完成"),
        }
    result = {
        "valid": checked.get("valid") is True,
        "confirmed": True,
        "checked_at": now.isoformat(),
    }
    if checked.get("error"):
        result["error"] = checked["error"]
    os.makedirs(os.path.dirname(LOGIN_CHECK_FILE), exist_ok=True)
    _atomic_json_write(LOGIN_CHECK_FILE, result)
    return result

# 北京时间窗口（小时）- 从配置文件读取，默认全天
def _load_time_windows():
    """从配置文件加载时间窗口设置，返回 (enabled, windows)"""
    enabled = False
    windows = []
    try:
        if os.path.exists(_CONFIG_FILE):
            with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            # 新格式
            if "timeWindowsEnabled" in cfg:
                enabled = cfg.get("timeWindowsEnabled", False)
                windows = cfg.get("timeWindows", [])
            # 兼容旧格式
            elif cfg.get("morningStart") is not None:
                enabled = True
                windows = []
                if cfg.get("morningStart") is not None:
                    windows.append({"start": cfg["morningStart"], "end": cfg.get("morningEnd", 7)})
                if cfg.get("eveningStart") is not None:
                    windows.append({"start": cfg["eveningStart"], "end": cfg.get("eveningEnd", 19)})
    except:
        pass
    return enabled, windows


def log(msg):
    """写日志文件（含 PID 标记，便于区分多实例日志）"""
    now = datetime.now(CHINA_TZ).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] [PID:{_PID}] {msg}"
    # 输出到 stderr（避免与 stdout 的 JSON 结果混合）
    print(line, file=sys.stderr, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except:
        pass


def already_sent_today():
    """检查今天是否已经发送过消息"""
    today = datetime.now(CHINA_TZ).strftime("%Y-%m-%d")
    if not os.path.exists(STATE_FILE):
        return False
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            saved_date = f.read().strip()
        return saved_date == today
    except:
        return False


def mark_sent():
    """记录今天已发送，并更新连续火花天数"""
    now = datetime.now(CHINA_TZ)
    today = now.strftime("%Y-%m-%d")
    # 写状态
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(today)
    # 更新连续天数
    streak = 1
    if os.path.exists(STREAK_FILE):
        try:
            with open(STREAK_FILE, "r", encoding="utf-8") as f:
                prev = json.load(f)
            prev_date = prev.get("last_date", "")
            prev_streak = prev.get("streak", 0)
            # 如果是连续的第2天（昨天也发了），累加
            yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
            if prev_date == yesterday:
                streak = prev_streak + 1
            elif prev_date == today:
                streak = prev_streak
        except:
            streak = 1
    with open(STREAK_FILE, "w", encoding="utf-8") as f:
        json.dump({"last_date": today, "streak": streak}, f)


def in_time_window():
    """判断当前北京时间是否在允许的时间窗口内"""
    enabled, windows = _load_time_windows()
    if not enabled or not windows:
        return "always"  # 全天可发送
    now = datetime.now(CHINA_TZ)
    hour = now.hour
    for win in windows:
        start = win.get("start", 0)
        end = win.get("end", 23)
        if start <= hour <= end:
            return f"{start}:00-{end}:00"
    return None


def normalize_cookies(raw_data, target_domain):
    cookies = []
    if isinstance(raw_data, list):
        for c in raw_data:
            if not isinstance(c, dict):
                continue
            name = c.get("name", "")
            if not name:
                continue
            cookie = {
                "name": name,
                "value": c.get("value", ""),
                "domain": c.get("domain", target_domain),
                "path": c.get("path", "/"),
            }
            if "expirationDate" in c and c["expirationDate"]:
                cookie["expires"] = c["expirationDate"]
            elif "expires" in c and c["expires"]:
                cookie["expires"] = c["expires"]
            for key in ("httpOnly", "secure"):
                if c.get(key):
                    cookie[key] = True
            same_site = c.get("sameSite")
            same_site_map = {
                "no_restriction": "None", "strict": "Strict",
                "lax": "Lax", "Strict": "Strict", "Lax": "Lax", "None": "None",
            }
            if isinstance(same_site, str) and same_site in same_site_map:
                cookie["sameSite"] = same_site_map[same_site]
            cookies.append(cookie)
    return cookies


def _dismiss_trust_dialog(page):
    """检测并关闭信任登录弹窗（如果存在），避免遮罩层拦截点击"""
    try:
        # 先检测遮罩层是否存在且可见
        mask = page.locator('[class*="trust-login-dialog-mask"]').first
        if mask.is_visible(timeout=500):
            log("🔒 检测到信任登录弹窗遮罩，正在关闭...")
            # 点击"取消"按钮关闭弹窗
            cancel_btn = page.locator('[class*="trust-login-dialog-button-cancel"]')
            if cancel_btn.count() > 0 and cancel_btn.first.is_visible(timeout=300):
                cancel_btn.first.click(timeout=1000)
                time.sleep(1)
                log("✅ 信任登录弹窗已关闭")
                return True
            # 备选：直接点弹窗内容中的取消按钮
            content = page.locator('[class*="trust-login-dialog-content"]').first
            if content.is_visible(timeout=300):
                cancel_btn2 = content.locator('button:has-text("取消")')
                if cancel_btn2.count() > 0:
                    cancel_btn2.first.click(timeout=1000)
                    time.sleep(1)
                    log("✅ 信任登录弹窗已关闭（备选方式）")
                    return True
    except Exception:
        pass

    # 通用：扫描所有可见的"取消"按钮并点击
    try:
        cancel_any = page.locator('button:has-text("取消"), span:has-text("取消"), div:has-text("取消")')
        for i in range(cancel_any.count()):
            try:
                if cancel_any.nth(i).is_visible(timeout=300):
                    cancel_any.nth(i).click(timeout=1000)
                    time.sleep(1)
                    log("✅ 已点击「取消」按钮")
                    return True
            except:
                continue
    except Exception:
        pass
    return False


def _login_required(page):
    url = urlsplit(page.url)
    path_prefix = url.path.strip("/").split("/", 1)[0].lower()
    if url.hostname == "passport.douyin.com" or path_prefix in ("login", "passport"):
        return True
    dialog = page.locator(
        '[class*="login-modal"], [class*="login-dialog"], [class*="loginPanel"], '
        '[class*="login-panel"], [role="dialog"], [class*="LoginModal"]'
    ).filter(has_text=re.compile("扫码登录|打开抖音APP扫码|登录过期|登录后使用"))
    if any(element.is_visible() for element in dialog.all()):
        return True
    # The current QR panel uses generated classes. Its own tabs and instructions
    # identify it independently from text that happens to appear in a chat.
    qr_panel = page.get_by_text("扫码登录", exact=True).locator(
        "xpath=ancestor::div[contains(., '如何扫码') and contains(., '验证码登录') and contains(., '密码登录')][1]"
    )
    return any(element.is_visible() for element in qr_panel.all())


def _wait_until_page_ready(page, selectors=None, timeout=_CHAT_PAGE_READY_TIMEOUT, stop_for_login=False):
    """等待页面加载完成、主界面出现，再处理延迟挂载的弹窗。"""
    try:
        # 抖音会保留长连接，等待完整 load 可能一直不返回；以 DOM 就绪和界面稳定为准。
        page.wait_for_load_state("domcontentloaded", timeout=min(timeout, 15) * 1000)
    except Exception:
        pass
    selectors = selectors or [
        'input[placeholder*="搜索"]', 'input[class*="search"]',
        '[contenteditable="true"]', '.chat-container', '[class*="conversation"]',
    ]
    deadline = time.time() + timeout
    while time.time() < deadline:
        if stop_for_login and _login_required(page):
            return False
        for selector in selectors:
            try:
                if page.locator(selector).first.is_visible(timeout=300):
                    time.sleep(2)
                    for _ in range(3):
                        _dismiss_trust_dialog(page)
                        time.sleep(0.8)
                    # 弹窗关闭后确认主界面没有在加载过程中消失。
                    if page.locator(selector).first.is_visible(timeout=800):
                        return True
            except Exception:
                continue
        time.sleep(0.5)
    time.sleep(2)
    for _ in range(3):
        _dismiss_trust_dialog(page)
        time.sleep(0.8)
    return False


def _is_captcha_interstitial(page):
    """检测风控验证码中转页，避免继续操作聊天页面。"""
    try:
        title = (page.title() or "").strip()
    except Exception:
        title = ""
    try:
        body = page.locator("body").first.inner_text(timeout=1000)[:3000]
    except Exception:
        body = ""
    return "验证码中转页" in title or "验证码中转页" in body


def _raise_if_captcha(page):
    if _is_captcha_interstitial(page):
        log("⚠️ 检测到验证码中转页，暂停本次操作，等待人工验证")
        raise RiskVerificationRequired("检测到验证码中转页")


def wait_for_risk_verification():
    """打开可见抖音浏览器，直到验证码中转页消失后自动关闭。"""
    if not os.path.exists(COOKIE_FILE):
        return {"success": False, "error": "Cookie 文件不存在"}
    playwright_context = None
    browser = None
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            cookies = normalize_cookies(json.load(f), ".douyin.com")
        playwright_context = sync_playwright()
        p = playwright_context.__enter__()
        launch_kwargs = {"headless": False}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_cookies(cookies)
        page = context.new_page()
        page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=120000)
        time.sleep(3)
        deadline = time.time() + 600
        while time.time() < deadline:
            if not _is_captcha_interstitial(page):
                try:
                    refreshed = context.cookies()
                    if len(refreshed) >= 5:
                        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
                            json.dump(refreshed, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass
                return {"success": True, "verified": True}
            time.sleep(2)
        return {"success": False, "verified": False, "error": "验证码验证超时"}
    except Exception as e:
        return {"success": False, "verified": False, "error": str(e)}
    finally:
        if browser is not None:
            try: browser.close()
            except Exception: pass
        if playwright_context is not None:
            try: playwright_context.__exit__(None, None, None)
            except Exception: pass


def _clean_text(text):
    """清理文本中的不可见 Unicode 字符并 NFC 归一化"""
    if not text:
        return text
    # 移除常见的不可见字符
    for ch in ('\u200b', '\u200c', '\u200d', '\ufeff', '\u00a0'):
        text = text.replace(ch, '')
    # NFC 归一化
    return unicodedata.normalize('NFC', text)


def _open_session_list(page):
    """在私信聊天界面中，点击汉堡菜单展开会话列表"""
    time.sleep(0.5)
    for sel in [
        'span:has(svg rect[rx="1"])',
        'div:has(svg rect[rx="1"])',
        'span svg[width="24"]',
        'div[class*="header"] svg',
    ]:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=300):
                loc.locator('..').click(timeout=500) if sel == 'span svg[width="24"]' else loc.click(timeout=500)
                time.sleep(1.5)
                return True
        except:
            pass
    # 不输出警告（天数字取不需要）
    return False


def _active_chat_matches(page, username):
    """确认右侧当前打开的聊天窗口确实属于目标用户。"""
    try:
        return bool(page.evaluate("""(target) => {
            const minChatX = window.innerWidth * 0.2;
            const elements = document.querySelectorAll('h1,h2,h3,header,[class*="header"],[class*="title"],div,span');
            return Array.from(elements).some((el) => {
                if ((el.textContent || '').trim() !== target) return false;
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0 && rect.x >= minChatX && rect.y < 150;
            });
        }""", username))
    except Exception:
        return False


def _wait_for_active_chat(page, username, timeout=8):
    """等待聊天标题切换到目标用户，避免沿用上一个会话。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _active_chat_matches(page, username):
            return True
        time.sleep(0.4)
    return False


def _legacy_send_to_user(page, username, msg):
    """给单个用户发送消息 - 使用搜索功能定位用户"""
    log(f"  🔍 正在搜索「{username}」...")

    # 1. 用搜索功能查找用户
    clicked = False

    search_input = None
    # 等待搜索框出现（页面完全渲染需要时间）
    # 多选择器兜底：抖音可能改 placeholder 文字
    search_selectors = [
        'input[placeholder="搜索"]',
        'input[placeholder*="搜索"]',
        'input[class*="search"]:visible',
        'input[class*="search-input"]',
        'input[data-e2e="search-input"]',
        '[class*="search"] input:visible',
        'span[class*="search"] + input',
    ]
    found = False
    for sel in search_selectors:
        try:
            page.wait_for_selector(sel, timeout=3000)
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                search_input = loc
                log(f"  ✅ 找到搜索框: {sel}")
                found = True
                break
        except:
            continue

    if not found:
        # 尝试点击搜索图标来展开搜索输入框
        log(f"  ⚠️ 搜索框未出现，尝试点击搜索图标...")
        for icon_sel in ['[class*="search-icon"]', 'svg[class*="search"]', 'span:has(svg):near(:text("搜索"))']:
            try:
                icon = page.locator(icon_sel).first
                if icon.count() > 0:
                    icon.click(timeout=3000)
                    time.sleep(1)
                    break
            except:
                pass
        # 再试查找
        for sel in ['input:visible[type="text"]', 'input:visible']:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    search_input = loc
                    log(f"  ✅ 找到通用输入框: {sel}")
                    break
            except:
                pass

    if search_input is not None:
        try:
            search_input.click(timeout=5000)
            time.sleep(1)
            search_input.fill("")
            time.sleep(0.3)
            search_input.type(username, delay=50)
            log(f"  ✏️ 已输入搜索关键词: {username}")
            time.sleep(2)  # 等待搜索结果

            # 抖音搜索结果当前使用“发消息”，旧版本使用“发私信”。
            for send_selector, label in [
                ('text=发消息', '发消息'),
                ('text=发私信', '发私信'),
                ('button:has-text("发消息")', '发消息'),
                ('button:has-text("发私信")', '发私信'),
            ]:
                try:
                    send_btn = page.locator(send_selector).first
                    if send_btn.count() > 0 and send_btn.is_visible():
                        send_btn.click(timeout=5000)
                        log(f"  🖱️ 点击「{label}」")
                        clicked = True
                        time.sleep(2)
                        break
                except:
                    continue

            # 如果"发私信"没找到，降级点用户名
            if not clicked:
                try:
                    result = page.locator(f'text={username}').first
                    if result.count() > 0:
                        result.click(timeout=5000)
                        log(f"  🖱️ 点击用户名: {username}")
                        clicked = True
                        time.sleep(2)
                except:
                    pass

            if not clicked:
                # 尝试 evaluate 遍历
                items = page.evaluate("""(target) => {
                    const els = document.querySelectorAll('div, span, a, li');
                    const results = [];
                    const seen = new Set();
                    els.forEach(el => {
                        const t = el.textContent.trim();
                        if (t === target && !seen.has(t) && el.offsetHeight > 0) {
                            seen.add(t);
                            const r = el.getBoundingClientRect();
                            results.push({x: r.x, y: r.y, w: r.width, h: r.height});
                        }
                    });
                    return results;
                }""", username)
                if items:
                    item = items[0]
                    page.mouse.click(item['x'] + item['w'] / 2, item['y'] + item['h'] / 2)
                    log(f"  🖱️ 点击: {username}")
                    clicked = True
                    time.sleep(2)
        except Exception as e:
            log(f"  ⚠️ 搜索失败: {e}")
    else:
        log(f"  ⚠️ 未找到搜索框")

    # 搜索失败则放弃
    if not clicked:
        log(f"  ❌ 无法找到「{username}」的会话（搜索不到即不存在）")
        return False

    # 点击后等待对话框加载，检查是否真的进入了私信界面
    time.sleep(1)
    chat_ready = False
    try:
        page.wait_for_selector('[contenteditable="true"]', timeout=8000)
        chat_ready = True
    except:
        pass

    if not chat_ready:
        # 可能进了用户主页而非私信对话框，尝试找"发私信"按钮
        log(f"  ⚠️ 未进入私信对话框，尝试备选入口...")
        try:
            dm_btn_selectors = [
                'text=发消息',
                'text=发私信',
                '[class*="chat"] [class*="btn"]',
                'button:has-text("发消息")',
                'button:has-text("私信")',
                'span:has-text("发消息")',
                'span:has-text("私信")',
            ]
            for sel in dm_btn_selectors:
                btn = page.locator(sel).first
                if btn.count() > 0 and btn.is_visible():
                    btn.click(timeout=5000)
                    log(f"  🖱️ 点击备选私信按钮: {sel}")
                    time.sleep(2)
                    chat_ready = True
                    break
        except:
            pass

    if not chat_ready:
        # 截图诊断
        try:
            ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
            os.makedirs(ss_dir, exist_ok=True)
            ss_path = os.path.join(ss_dir, f"debug_{username}_{datetime.now(CHINA_TZ).strftime('%H%M%S')}.png")
            page.screenshot(path=ss_path)
            log(f"  📸 诊断截图: {ss_path}")
        except:
            pass

    # 搜索结果点击成功不代表右侧会话已经切换；必须校验标题，
    # 否则第二个用户可能会被误发到第一个用户的聊天窗口。
    if not _wait_for_active_chat(page, username):
        log(f"  ❌ 当前聊天窗口不是「{username}」，取消发送以避免误发")
        try:
            ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
            os.makedirs(ss_dir, exist_ok=True)
            ss_path = os.path.join(ss_dir, f"fail_{username}_{datetime.now(CHINA_TZ).strftime('%H%M%S')}.png")
            page.screenshot(path=ss_path)
            log(f"  📷 会话校验失败截图: {ss_path}")
        except:
            pass
        return False

    try:
        input_el = page.locator('[contenteditable="true"]').first
        input_el.click(timeout=10000)
        time.sleep(0.5)
        log(f"  ✏️ 正在输入消息...")
        input_el.type(msg, delay=50)
        time.sleep(1)
        page.keyboard.press("Enter")
        time.sleep(2)
        log(f"✅ 已发送 → 「{username}」: {msg}")
        return True
    except Exception as e:
        log(f"❌ 发送给 [{username}] 失败: {e}")
        # 截一张诊断图
        try:
            ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
            os.makedirs(ss_dir, exist_ok=True)
            ss_path = os.path.join(ss_dir, f"fail_{username}_{datetime.now(CHINA_TZ).strftime('%H%M%S')}.png")
            page.screenshot(path=ss_path)
            log(f"  📸 失败截图: {ss_path}")
        except:
            pass
        return False


def send_to_user(page, username, msg):
    """兼容旧调用：按名字定位发送（旧入口保留，引擎已改用 send_to_friend）。"""
    friend = {FRIEND_NAME_KEY: username, FRIEND_ID_KEY: "", FRIEND_AVATAR_KEY: ""}
    return send_to_friend(page, friend, msg).get("ok", False)


def send_messages():
    """发送消息给所有目标用户"""
    now = datetime.now(CHINA_TZ)
    msg_template = "[Auto]火花火花！{time}"
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE, "r", encoding="utf-8") as _f:
                _cfg = json.load(_f)
                _tmpl = _cfg.get("message_template", "")
                if _tmpl:
                    msg_template = _tmpl
        except Exception:
            pass
    msg = msg_template.replace("{time}", now.strftime("%Y-%m-%d %H:%M:%S"))

    with open(COOKIE_FILE, "r", encoding="utf-8") as f:
        raw = json.load(f)
    cookies = normalize_cookies(raw, ".douyin.com")
    log(f"加载了 {len(cookies)} 个 cookie")

    all_ok = False  # 默认失败
    _p = None
    try:
        _p = sync_playwright()
        p = _p.__enter__()
        log("🚀 启动 Chromium 浏览器")
        t0 = time.time()
        launch_kwargs = {"headless": HEADLESS}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
        )
        context.add_cookies(cookies)
        page = context.new_page()
        log(f"✅ 浏览器就绪 ({time.time()-t0:.1f}s)")

        # 1. 先访问主页建立 Cookie/Session，再跳转聊天页
        log("🌐 正在打开 douyin.com...")
        log("🌐 正在打开 douyin.com/chat...")
        page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=120000)
        log(f"✅ 聊天页面加载完成 ({time.time()-t0:.1f}s)，等待页面组件就绪")
        _wait_until_page_ready(page)
        log(f"✅ 页面组件已就绪 ({time.time()-t0:.1f}s)，已完成弹窗检查")
        _raise_if_captcha(page)

        # === 登录过期检测 ===
        try:
            body_text = page.locator('body').first.inner_text()[:500]
            if '登录后' in body_text or '扫码登录' in body_text or '登录过期' in body_text:
                log("🔒 Cookie 已过期！检测到页面登录提示，请重新登录")
                _invalidate_login_cache()
                raise LoginExpiredException("Cookie 已过期")
        except LoginExpiredException:
            raise
        except Exception:
            pass

        # 2. 等待页面稳定（首页加载慢，首次要十几秒）
        try:
            page.wait_for_selector('[contenteditable="true"], .chat-container, [class*="chat"]', timeout=60000)
            log(f"✅ 聊天界面就绪 ({time.time()-t0:.1f}s)")
        except:
            log(f"⚠️ 聊天界面等待超时，继续... ({time.time()-t0:.1f}s)")
        time.sleep(3)

        # 3. 页面稳定后再次关闭延迟出现的信任登录弹窗
        for _ in range(2):
            _dismiss_trust_dialog(page)
            time.sleep(0.8)
        _raise_if_captcha(page)
        # 抓取头像
        _scrape_avatars(page)
        time.sleep(1)

        # 4. 逐个发送
        all_ok = True
        for idx, user in enumerate(TARGET_USERS):
            log(f"👤 [{idx+1}/{len(TARGET_USERS)}] 正在发送给「{user}」...")
            time.sleep(1)
            ok = send_to_user(page, user, msg)
            if ok:
                log(f"✅ [{idx+1}/{len(TARGET_USERS)}] 「{user}」发送成功")
                # 每个用户发送成功后截图（日期_用户名）
                ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
                os.makedirs(ss_dir, exist_ok=True)
                today_str = now.strftime("%Y-%m-%d")
                ss_user = os.path.join(ss_dir, f"{today_str}_{user}.png")
                page.screenshot(path=ss_user)
                log(f"📸 火花截图已保存: {today_str}_{user}.png")
            if not ok:
                log(f"❌ [{idx+1}/{len(TARGET_USERS)}] 「{user}」发送失败")
                all_ok = False

        # 顺手抓取火花天数
        try:
            _scrape_spark_days(page)
        except Exception as e:
            log(f"⚠️ 抓取火花天数失败: {e}")

        # 关闭浏览器（异常保护）
        try:
            browser.close()
        except Exception as e:
            log(f"⚠️ 关闭浏览器异常: {e}")

        return all_ok
    finally:
        if _p is not None:
            try:
                _p.__exit__(None, None, None)
            except:
                pass
    return all_ok


_CONVERSATION_ROWS = '[data-e2e="conversation-item"], [class*="conversationConversationItemrowArea"]'

_COLLECT_SPARK_ROWS = r"""({ rowSelector, targets }) => {
    const clean = text => (text || '').replace(/[\u200b-\u200d\ufeff]/g, '').trim().normalize('NFC');
    const visible = node => {
        const rect = node.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && node.checkVisibility({ visibilityProperty: true });
    };
    const titleSelector = '[class*="conversationConversationItemtitle"], [data-e2e*="conversation-title"], [data-e2e*="conversation-name"]';
    const badgeSelector = '[class*="spark" i], [class*="streak" i], [class*="flame" i], [data-e2e*="spark" i], [data-e2e*="streak" i], [alt*="火花"], [aria-label*="火花"], [title*="火花"]';
    const fireNumber = /^🔥\ufe0f?\s*(\d{1,3})\s*天?$/;
    const labelNumber = /^(?:连续)?火花(?:天数)?\s*[:：]?\s*(\d{1,3})\s*天?$/;
    const number = /^(\d{1,3})\s*天?$/;
    const names = new Set(targets);
    const rows = new Map();
    for (const row of document.querySelectorAll(rowSelector)) {
        if (visible(row)) rows.set(row, row.querySelector(titleSelector));
    }

    // Fall back to avatar-bearing sidebar rows when the site changes its classes.
    // Work from an exact, visible nickname, never from a message-preview string.
    for (const label of document.querySelectorAll('span, div, a, p, strong')) {
        const text = clean(label.textContent);
        const match = text.match(/^(.+?)\s*🔥\ufe0f?\s*\d{1,3}\s*天?$/);
        if (label.childElementCount || !names.has(match ? clean(match[1]) : text) || !visible(label)) continue;
        const position = label.getBoundingClientRect();
        if (position.left >= window.innerWidth * 0.4) continue;
        for (let row = label.parentElement; row && row !== document.body; row = row.parentElement) {
            const rect = row.getBoundingClientRect();
            if (rect.height > 112 || rect.width > window.innerWidth * 0.5) break;
            const avatars = Array.from(row.querySelectorAll('img')).filter(img => {
                const box = img.getBoundingClientRect();
                return box.width >= 28 && box.height >= 28 && box.right <= position.left + 2;
            });
            if (avatars.length !== 1 || !visible(row)) continue;
            if (!rows.get(row)) rows.set(row, label);
            break;
        }
    }

    const output = [];
    for (const [row, initialTitle] of rows) {
        let title = initialTitle;
        if (!title || !visible(title)) continue;
        let name = clean(title.innerText || title.textContent);
        const direct = name.match(/^(.+?)\s*🔥\ufe0f?\s*(\d{1,3})\s*天?$/);
        if (!direct && !names.has(name)) {
            const label = Array.from(title.querySelectorAll('span, a, strong')).find(node =>
                !node.childElementCount && names.has(clean(node.textContent)) && visible(node)
            );
            if (!label) continue;
            title = label;
            name = clean(label.textContent);
        }
        const friend = direct ? clean(direct[1]) : name;
        if (!names.has(friend) || /[（(]\s*\d+\s*[）)]$/.test(friend)) continue;
        let count = direct ? Number(direct[2]) : null;
        const titleBox = title.getBoundingClientRect();
        const beside = (node, anchor, gap) => {
            const box = node.getBoundingClientRect();
            return box.left >= anchor.right - 2 && box.left <= anchor.right + gap &&
                Math.abs((box.top + box.bottom - anchor.top - anchor.bottom) / 2) <= 6;
        };
        const groupCount = /^[（(]\s*\d+\s*[）)]$/;
        if (Array.from(row.querySelectorAll('span, div')).some(node =>
            visible(node) && beside(node, titleBox, 16) && groupCount.test(clean(node.textContent))
        )) continue;
        // Only consider the title band, before the timestamp and above the preview.
        for (const node of row.querySelectorAll('span, div, svg, img, i')) {
            if (count !== null) break;
            if (!visible(node) || !beside(node, titleBox, 22)) continue;
            const content = clean(node.innerText || node.textContent);
            const label = clean(node.getAttribute('aria-label') || node.getAttribute('title') || node.getAttribute('alt'));
            const semantic = node.matches(badgeSelector);
            const explicit = content.match(fireNumber) || label.match(labelNumber) ||
                (semantic && (content.match(labelNumber) || content.match(number)));
            if (explicit) {
                count = Number(explicit[1]);
                break;
            }
            const box = node.getBoundingClientRect();
            const smallIcon = node.matches('svg, img') && box.width >= 8 && box.width <= 24 &&
                box.height >= 8 && box.height <= 24;
            if (!(semantic || smallIcon) || content) continue;
            const next = node.nextElementSibling ||
                (node.parentElement !== row ? node.parentElement?.nextElementSibling : null);
            const digits = clean(next?.innerText || next?.textContent).match(number);
            if (digits && visible(next) && beside(next, box, 8)) {
                count = Number(digits[1]);
            }
        }

        let scroller = row.parentElement;
        while (scroller && scroller !== document.body) {
            if (/(auto|scroll)/.test(getComputedStyle(scroller).overflowY) &&
                scroller.scrollHeight > scroller.clientHeight + 8) break;
            scroller = scroller.parentElement;
        }
        if (scroller && scroller !== document.body) scroller.dataset.sparkScanList = '';
        output.push({ friend, count });
    }
    // Mark the known list even if this part of it contains no configured friends.
    if (!document.querySelector('[data-spark-scan-list]')) {
        const seed = rows.keys().next().value;
        for (let node = seed?.parentElement; node && node !== document.body; node = node.parentElement) {
            if (/(auto|scroll)/.test(getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight + 8) {
                node.dataset.sparkScanList = '';
                break;
            }
        }
    }
    return { rows: output, candidates: rows.size };
}"""


def _collect_conversation_rows(page, max_scrolls=24):
    """Read the conversation list, including rows rendered only after scrolling."""
    result = {}
    candidates = 0
    scan = {"rowSelector": _CONVERSATION_ROWS, "targets": TARGET_USERS}
    old_scroll = None
    try:
        snapshot = page.evaluate(_COLLECT_SPARK_ROWS, scan)
        old_scroll = page.evaluate("""() => {
            const list = document.querySelector('[data-spark-scan-list]');
            if (!list) return null;
            const before = list.scrollTop;
            list.scrollTop = 0;
            return before;
        }""")
        if old_scroll:
            page.wait_for_timeout(250)
            snapshot = page.evaluate(_COLLECT_SPARK_ROWS, scan)
        for _ in range(max_scrolls):
            candidates += snapshot["candidates"]
            for row in snapshot["rows"]:
                if _valid_spark_day(row["count"]):
                    result[row["friend"]] = row["count"]
            moved = page.evaluate("""() => {
                const list = document.querySelector('[data-spark-scan-list]');
                if (!list) return false;
                const before = list.scrollTop;
                list.scrollTop += Math.max(80, list.clientHeight * 0.75);
                return list.scrollTop > before;
            }""")
            if not moved:
                break
            page.wait_for_timeout(250)
            snapshot = page.evaluate(_COLLECT_SPARK_ROWS, scan)
    finally:
        page.evaluate("""before => {
            for (const list of document.querySelectorAll('[data-spark-scan-list]')) {
                if (before !== null) list.scrollTop = before;
                delete list.dataset.sparkScanList;
            }
        }""", old_scroll)
    return result, candidates


def _valid_spark_day(value):
    return type(value) is int and 1 <= value <= 999


def _scrape_spark_days(page, expand_list=True):
    """从私信会话行的火花标记提取天数，并保留未加载好友的上次有效值。"""
    result, candidates = _collect_conversation_rows(page)
    if expand_list and not candidates:
        try:
            page.locator(_CONVERSATION_ROWS).filter(visible=True).first.wait_for(timeout=6000)
        except Exception:
            pass
        result, candidates = _collect_conversation_rows(page)
        if not candidates and _open_session_list(page):
            result, candidates = _collect_conversation_rows(page)

    if not result:
        log(f"⚠️ 未在会话列表中识别到火花标记（扫描到会话候选 {candidates} 行），保留现有缓存")
        return {}

    old_cache = {}
    if os.path.exists(DAYS_CACHE):
        try:
            with open(DAYS_CACHE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                old_cache = loaded
        except Exception:
            pass
    raw_old_days = old_cache.get("days", {})
    raw_prev_days = old_cache.get("prev_days", {})
    if not isinstance(raw_old_days, dict):
        raw_old_days = {}
    if not isinstance(raw_prev_days, dict):
        raw_prev_days = {}
    previous_days = {
        user: raw_prev_days[user]
        for user in TARGET_USERS
        if _valid_spark_day(raw_prev_days.get(user))
    }

    # 会话列表是虚拟滚动组件，偶发漏行不能清空已有好友数据。
    old_days = {}
    for user in TARGET_USERS:
        if _valid_spark_day(raw_old_days.get(user)):
            old_days[user] = raw_old_days[user]
        elif user in previous_days:
            old_days[user] = previous_days[user]
    merged_days = {
        user: value for user, value in raw_old_days.items() if _valid_spark_day(value)
    }
    merged_days.update(old_days)
    merged_days.update(result)

    cache_data = {
        "updated_at": datetime.now(CHINA_TZ).isoformat(),
        "days": merged_days,
    }
    if any(raw_old_days.get(user) != value for user, value in result.items()):
        cache_data["prev_days"] = raw_old_days
    elif previous_days:
        cache_data["prev_days"] = previous_days
    _atomic_json_write(DAYS_CACHE, cache_data)

    retained = [user for user in old_days if user not in result]
    log(f"🔥 火花天数: {', '.join(f'{k}={v}' for k, v in result.items())}")
    if retained:
        log(f"📌 会话未加载，保留上次有效天数: {', '.join(retained)}")
    try:
        _write_days_history(result)
    except Exception as ex:
        log(f"⚠️ 写入历史记录失败: {ex}")
    return result


def _scrape_avatars(page):
    """从聊天页面抓取头像：按会话行匹配，且一张头像只能归属一个好友。"""
    try:
        targets = list(TARGET_USERS)
        if not targets:
            return
        # 等待页面加载出会话列表（确保有头像可抓）
        try:
            page.wait_for_selector('img[src*="douyinpic"]', timeout=30000)
        except:
            pass
        time.sleep(2)

        data = page.evaluate("""(targetNames) => {
            const isAvatar = (img) => {
                const src = img.src || '';
                const r = img.getBoundingClientRect();
                return src && !src.startsWith('data:') && !src.includes('svg') &&
                    r.width >= 32 && r.height >= 32 && r.width <= 200 && r.height <= 200;
            };
            const rows = Array.from(document.querySelectorAll('[class*="conversationConversationItem"]'));
                const results = {};
                const usedSources = new Set();
                let matchedRows = 0;
                for (const row of rows) {
                    const text = (row.innerText || row.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text || text.length > 180) continue;
                    const name = targetNames.find((candidate) => {
                        if (!text.startsWith(candidate)) return false;
                        const next = text.charAt(candidate.length);
                        return !next || /[\\s🔥]/.test(next);
                    });
                    if (!name || results[name]) continue;
                    const images = Array.from(row.querySelectorAll('img')).filter(isAvatar);
                    if (images.length !== 1 || usedSources.has(images[0].src)) continue;
                    results[name] = images[0].src;
                    usedSources.add(images[0].src);
                    matchedRows += 1;
                }
                results['__debug'] = 'rows=' + rows.length + ' matched=' + matchedRows;
                return results;
        }""", targets)
        debug_info = data.pop('__debug', '')
        log(f"  📊 头像扫描: {debug_info}")
        if data and len(data) > 0:
            with open(AVATARS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            log(f"📸 已缓存 {len(data)} 个头像: {list(data.keys())}")
        else:
            log(f"⚠️ 未抓到头像（目标: {targets}）")
    except Exception as e:
        log(f"⚠️ 抓取头像失败: {e}")


def _check_cookie_expiry():
    """检查 Cookie 过期情况，必要时发邮件提醒（无配置则静默跳过）"""
    if not _EMAIL_ALERT_AVAILABLE:
        return
    try:
        config_file = os.path.join(SHARED_DATA_DIR, "email_config.json")
        if not os.path.exists(config_file):
            return
        # 实测登录状态
        login_status = get_cookie_valid_status()
        if login_status.get("valid") is False:
            log(f"⚠️ Cookie 实测无效（服务端拒绝），需要重新登录导出")
        else:
            log(f"✅ Cookie 实测有效")
        check_and_alert(config_file, COOKIE_FILE)
    except Exception as e:
        log(f"⚠️ Cookie 过期检查异常: {e}")


def _should_skip_spark_check(today):
    """检查今日是否已确认对方续了火花"""
    if not os.path.exists(CONFIRM_FILE):
        return False
    try:
        with open(CONFIRM_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
        return (
            st.get("date") == today and st.get("confirmed") is True
            and set(st.get("users", {})) == set(TARGET_USERS)
            and bool(TARGET_USERS)
            and all(value == "renewed" for value in st["users"].values())
        )
    except:
        return False


def _init_today_baseline(today):
    """每天首次刷新前保存当时天数作为基准，后续检查不再改写。"""
    if os.path.exists(CONFIRM_FILE):
        try:
            with open(CONFIRM_FILE, "r", encoding="utf-8") as f:
                st = json.load(f)
            if st.get("date") == today and st.get("baseline_version") == 2:
                baseline = st.get("prev_days", {})
                if isinstance(baseline, dict):
                    return baseline
        except:
            pass
    # Only yesterday's observations establish that a count increased today.
    baseline = {}
    yesterday = (datetime.fromisoformat(today) - timedelta(days=1)).date().isoformat()
    try:
        with open(DAYS_HISTORY, "r", encoding="utf-8") as f:
            history = json.load(f)
        if isinstance(history, list):
            for entry in reversed(history):
                if isinstance(entry, dict) and entry.get("date") == yesterday:
                    baseline = entry.get("days", {})
                    break
    except (ValueError, OSError):
        pass
    if not isinstance(baseline, dict):
        baseline = {}
    baseline = {user: value for user, value in baseline.items() if _valid_spark_day(value)}
    _atomic_json_write(CONFIRM_FILE, {
        "date": today,
        "baseline_version": 2,
        "confirmed": False,
        "prev_days": baseline,
        "latest_days": baseline,
        "users": {},
    })
    log(f"📋 今日火花基准: {dict(baseline)}")
    return baseline


def _confirm_spark_check(today, new_days):
    """逐位好友对比今日基准，全部已增长后才确认对方已续火花。"""
    prev_days = _init_today_baseline(today)
    states = {}
    try:
        with open(CONFIRM_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        observations = state.get("latest_days", {}) if state.get("users") else {}
    except (ValueError, OSError):
        observations = {}
    observations = {**(observations if isinstance(observations, dict) else {}), **new_days}
    for user in TARGET_USERS:
        old_v = prev_days.get(user)
        new_v = observations.get(user)
        if not _valid_spark_day(old_v):
            states[user] = "unknown"
        elif not _valid_spark_day(new_v):
            states[user] = "pending"
        elif new_v == old_v + 1:
            states[user] = "renewed"
        else:
            states[user] = "pending"
    confirmed = bool(states) and all(status == "renewed" for status in states.values())
    _atomic_json_write(CONFIRM_FILE, {
        "date": today,
        "baseline_version": 2,
        "confirmed": confirmed,
        "prev_days": prev_days,
        "latest_days": observations,
        "users": states,
    })
    if confirmed:
        log(f"✅ 已确认 {len(states)} 位好友的火花天数今日增长")
    else:
        pending = [user for user, status in states.items() if status != "renewed"]
        log(f"⏳ 对方续火花待确认: {', '.join(pending) or '暂无可比对好友'}")


def _update_spark_days(force=False):
    """单独打开浏览器抓取火花天数；force 时始终实测，且绝不发送消息。"""
    if not os.path.exists(COOKIE_FILE):
        log("⚠️ 未检测到 Cookie 文件，跳过火花天数更新")
        return False
    today = datetime.now(CHINA_TZ).strftime("%Y-%m-%d")
    if not force and _should_skip_spark_check(today):
        log(f"⏭️ 今日对方续火花已确认，跳过检查")
        return True

    log("🔥 正在更新火花天数...")
    # 必须在本次抓取前固定基准，不能使用抓取后缓存中的旧 prev_days。
    _init_today_baseline(today)
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        cookies = normalize_cookies(raw, ".douyin.com")

        _p = None
        try:
            _p = sync_playwright()
            p = _p.__enter__()
            launch_kwargs = {"headless": HEADLESS}
            if CHROMIUM_EXECUTABLE:
                launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
            )
            context.add_cookies(cookies)
            page = context.new_page()

            page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=120000)
            ready = _wait_until_page_ready(page, stop_for_login=True)
            _dismiss_trust_dialog(page)
            _raise_if_captcha(page)
            if _login_required(page):
                raise LoginExpiredException("抖音要求重新登录，请登录后再刷新火花天数")
            if not ready:
                log("⚠️ 聊天页加载超时，未读取火花天数")
                return False
            scraped = _scrape_spark_days(page)

            try:
                browser.close()
            except:
                pass
        finally:
            if _p is not None:
                try:
                    _p.__exit__(None, None, None)
                except:
                    pass

        if not scraped:
            log("⚠️ 火花天数未更新，跳过续火确认")
            return False

        _confirm_spark_check(today, scraped)
        return scraped
    except (LoginExpiredException, RiskVerificationRequired):
        raise
    except Exception as e:
        log(f"⚠️ 更新火花天数失败: {e}")
        return False


def _run_spark_session(force=False):
    """单次浏览器会话：先读天数 → 发消息 → 再读天数确认"""
    now = datetime.now(CHINA_TZ)
    msg_template = "[Auto]火花火花！{time}"
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE, "r", encoding="utf-8") as _f:
                _cfg = json.load(_f)
                _tmpl = _cfg.get("message_template", "")
                if _tmpl:
                    msg_template = _tmpl
        except Exception:
            pass
    msg = msg_template.replace("{time}", now.strftime("%Y-%m-%d %H:%M:%S"))

    with open(COOKIE_FILE, "r", encoding="utf-8") as f:
        raw = json.load(f)
    cookies = normalize_cookies(raw, ".douyin.com")
    log(f"加载了 {len(cookies)} 个 cookie")

    all_ok = False
    _p = None
    try:
        _p = sync_playwright()
        p = _p.__enter__()
        log("🚀 启动 Chromium 浏览器")
        t0 = time.time()
        launch_kwargs = {"headless": HEADLESS}
        if CHROMIUM_EXECUTABLE:
            launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
        )
        context.add_cookies(cookies)
        page = context.new_page()
        log(f"✅ 浏览器就绪 ({time.time()-t0:.1f}s)")

        log("🌐 正在打开 douyin.com/chat...")
        page.goto("https://www.douyin.com/chat", wait_until="domcontentloaded", timeout=120000)
        log(f"✅ 聊天页面加载完成 ({time.time()-t0:.1f}s)")
        time.sleep(5)
        _dismiss_trust_dialog(page)
        _raise_if_captcha(page)

        # === 登录过期检测 ===
        try:
            body_text = page.locator('body').first.inner_text()[:500]
            if '登录后' in body_text or '扫码登录' in body_text or '登录过期' in body_text:
                log("🔒 Cookie 已过期！检测到页面登录提示，请重新登录")
                _invalidate_login_cache()
                raise LoginExpiredException("Cookie 已过期")
        except LoginExpiredException:
            raise
        except Exception:
            pass

        # 等待页面稳定（多选择器兜底，5 秒超时）
        # 注意：[contenteditable] 是聊天输入框不是搜索框，不能放这里
        try:
            sel = page.locator('input[placeholder*="搜索"],input[class*="search"],input[aria-label*="搜索"]').first
            sel.wait_for(state="visible", timeout=5000)
            log(f"✅ 搜索框就绪 ({time.time()-t0:.1f}s)")
        except:
            log(f"⚠️ 搜索框等待超时，继续... ({time.time()-t0:.1f}s)")
            # 搜索框没出来 → 很可能登录过期，再查一次页面文本
            try:
                body_text = page.locator('body').first.inner_text()[:1000]
                if '登录' in body_text and ('后' in body_text or '扫码' in body_text):
                    log("🔒 Cookie 已过期！搜索框未出现且页面有登录提示")
                    _invalidate_login_cache()
                    raise LoginExpiredException("Cookie 已过期（搜索框未加载）")
            except LoginExpiredException:
                raise
            except Exception:
                pass
        time.sleep(3)
        _dismiss_trust_dialog(page)

        # === Step 1: 抓初始天数 + 确认 ===
        log("📸 抓取初始火花天数...")
        _init_today_baseline(now.strftime("%Y-%m-%d"))
        _scrape_avatars(page)
        _open_session_list(page)
        time.sleep(1)
        _scrape_spark_days(page, expand_list=False)
        # 读取刚写入的天数文件，做 _confirm_spark_check
        if os.path.exists(DAYS_CACHE):
            try:
                with open(DAYS_CACHE, "r", encoding="utf-8") as f:
                    new_days = json.load(f).get("days", {})
                if new_days:
                    today = now.strftime("%Y-%m-%d")
                    _confirm_spark_check(today, new_days)
            except Exception as e:
                log(f"⚠️ 初始天数确认异常: {e}")

        # === Step 2: 逐个发送（多级匹配：备注名 → 抖音号 → 头像）===
        all_ok = True
        friends = []
        for n in TARGET_USERS:
            match = next((f for f in TARGET_FRIENDS if f[FRIEND_NAME_KEY] == n), None)
            if match:
                friends.append(match)
            else:
                friends.append({FRIEND_NAME_KEY: n, FRIEND_ID_KEY: "", FRIEND_AVATAR_KEY: ""})
        total = len(friends)
        for idx, friend in enumerate(friends):
            name = friend[FRIEND_NAME_KEY]
            log(f"👤 [{idx+1}/{total}] 正在发送给「{name}」...")
            time.sleep(1)
            try:
                res = send_to_friend(page, friend, msg)
            except LoginExpiredException:
                raise
            except Exception as e:
                log(f"⚠️ [{idx+1}/{total}] 「{name}」发送异常: {e}")
                res = {"ok": False, "name": name, "douyin_id": ""}
            if res.get("ok"):
                final_name = res.get("name") or name
                log(f"✅ [{idx+1}/{total}] 「{final_name}」发送成功")
                ss_dir = os.path.join(SHARED_DATA_DIR, "screenshots")
                os.makedirs(ss_dir, exist_ok=True)
                today_str = now.strftime("%Y-%m-%d")
                safe = re.sub(r'[\\/:*?"<>|]', "_", final_name)
                try:
                    page.screenshot(path=os.path.join(ss_dir, f"{today_str}_{safe}.png"))
                    log(f"📸 火花截图已保存: {today_str}_{safe}.png")
                except Exception:
                    pass
            else:
                log(f"❌ [{idx+1}/{total}] 「{name}」发送失败（已尝试备注名/抖音号/头像）")
                all_ok = False

        # === Step 3: 再抓天数（更新后的）===
        try:
            _scrape_spark_days(page)
        except Exception as e:
            log(f"⚠️ 抓取火花天数失败: {e}")

        # 关闭浏览器
        try:
            browser.close()
        except Exception as e:
            log(f"⚠️ 关闭浏览器异常: {e}")

        return all_ok
    finally:
        if _p is not None:
            try:
                _p.__exit__(None, None, None)
            except:
                pass
    return all_ok


def main(force=False, lock_held=False):
    global RISK_VERIFICATION_REQUIRED
    RISK_VERIFICATION_REQUIRED = False
    # === 快速检查：没有 Cookie 文件就跳过（不开浏览器） ===
    if not os.path.exists(COOKIE_FILE):
        log("⚠️ 未检测到 Cookie 文件，请先登录后再试")
        return False

    # === 并发互斥锁 ===
    if not lock_held and not _acquire_lock():
        log("⚠️ 已有另一个火花会话正在运行（锁文件被占用），跳过本次执行")
        return False

    try:
        t_start = time.time()
        now = datetime.now(CHINA_TZ)
        log(f"脚本启动，当前时间: {now.strftime('%Y-%m-%d %H:%M:%S')}")
        if force:
            log("⚡ 强制发送模式（跳过时间窗口）")

        today = now.strftime("%Y-%m-%d")

        # === Cookie 过期检查（每次执行都跑）===
        _check_cookie_expiry()

        # === 已发送则跳过 ===
        if not force and already_sent_today():
            log("⏭️ 今天已经发送过，跳过")
            return False

        # === 检查时间窗口 ===
        window = in_time_window()
        at_window = window is not None or force

        if not at_window:
            log("⏭️ 不在允许的时间窗口内，跳过")
            return False

        # === 单次浏览器会话：抓天数 → 发送 → 再抓天数 ===
        log(f"🕐 在 {'force' if force else window} 状态，开始火花会话")
        success = False
        try:
            success = _run_spark_session_parallel(force=force)
        except LoginExpiredException:
            log("🔒 Cookie 已过期，请重新登录后再试")
        except RiskVerificationRequired:
            RISK_VERIFICATION_REQUIRED = True
            log("⚠️ 检测到验证码中转页，等待人工验证")
        except Exception as e:
            log(f"❌ 火花会话异常: {e}")

        elapsed = time.time() - t_start
        if success:
            if not lock_held:
                mark_sent()
            log(f"🎉 全部发送成功，耗时 {elapsed:.0f}s，状态已记录")
        else:
            log(f"❌ 部分发送失败，耗时 {elapsed:.0f}s，状态未记录")
        return success
    finally:
        if not lock_held:
            _release_lock()


if __name__ == "__main__":
    force = "--force" in sys.argv
    if "--refresh-days" in sys.argv:
        _update_spark_days()
    else:
        main(force=force)
