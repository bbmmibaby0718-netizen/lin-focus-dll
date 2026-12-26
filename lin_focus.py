import ctypes
import json
import logging
import os
import re
import struct
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import unicodedata

# LIN-R（優先集火終極版）— Windows 10/11 64-bit
# 跳=F1 Alt+右鍵 / 清=F2 Shift+右鍵 / 攻=F3 左→300ms→右
# 集=F4 純記憶體讀夥伴清單，依優先順序鎖定存活敵人連點兩下

APP_NAME = "LIN-R"


def set_window_icon(window):
    """設定視窗左上角圖示為 R LOGO（LIN-R.ico）。

    打包成 EXE 時圖示檔需以 --add-data "LIN-R.ico;." 一併打包，
    執行時會解壓到 sys._MEIPASS；直接跑 .py 時則找同目錄下的圖示檔。
    找不到圖示檔時靜默跳過，不影響程式運作。
    """
    try:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        icon_path = os.path.join(base, "LIN-R.ico")
        if os.path.exists(icon_path):
            window.iconbitmap(icon_path)
    except Exception:
        pass
CLICK_DELAY_MS = 300
QUEUE_INTERVAL_MS = 10
AUTO_SCAN_INTERVAL_MS = 90        # 自動巡檢間隔（鎖定視窗開著時；靠▶標記精準切換，不靠高頻巡檢）
AUTO_IDLE_INTERVAL_MS = 120        # 鎖定視窗未開時的降頻檢查間隔（幾乎零消耗）
RESCAN_DELAY_S = 0.03              # 點擊成功後盡快重掃接下一個的最小間隔
STICKY_TARGET_S = 1.0              # 黏住上次目標的時間，避免多個 ID 來回切換
STICKY_SWITCH_RANK_GAP = 5         # 最高順位比黏住目標高這麼多名以上才允許提前切換
STICKY_SWITCH_AFTER_S = 0.6        # 提前切換前至少黏住的時間
SAME_TARGET_COOLDOWN_S = 0.35       # 同一目標重複點擊冷卻，避免連續雙擊翻轉選取狀態
FIND_WINDOW_THROTTLE_S = 0.15       # 找不到鎖定視窗時，全視窗列舉最多每 0.15 秒一次
MAX_TARGETS = 60
ROW_HEIGHT = 16                   # 夥伴清單每列高度預設（px，可在優先清單視窗校準存 settings.json）
FIRST_ROW_Y = 44                  # 夥伴清單第一列中心距 client 頂端預設（px，可校準）
CLICK_X_OFFSET = 50               # 點擊 x 距 client 左邊（px）



DEFAULTS = {
    "alt": 0x70,       # F1
    "shift": 0x71,     # F2
    "sequence": 0x72,  # F3
    "focus": 0x73,     # F4 優先集火
}

LABELS = {
    "alt": "跳", "shift": "清", "sequence": "攻", "focus": "集",
}
MODIFIERS = {0x10, 0x11, 0x12}

# 預設敵人 ID 清單（可在優先清單視窗右側面板新增/刪除，存於 settings.json 的 preset_targets）
DEFAULT_PRESET_TARGETS = [
    "(2.安) 金闕",
    "(2.安) Dark不閉",
    "(2.安) 悠然若雪",
    "(2.安) 清泉",
    "(2.安) 墨堤",
    "(2.安) AIBY",
    "(2.安) 馬布瑞",
    "(2.安) 醉里挑燈看劍",
    "(2.安) 烏蘭巴托香蕉",
    "(2.安) 翊靈",
    "(2.安) 鳳凰星痕",
    "(2.安) 傲骨斬紅塵",
    "(2.安) 親愛的不要走",
    "(2.安) 煮雪青燈",
    "(6.殷) 阿路加",
    "(2.安) 一舞亂諸天",
    "(2.安) 統一AV又漏乳",
    "(2.安) 露染蘿衣",
    "(2.安) 月隱流螢",
    "(2.安) ALI艾莉塔TA",
    "(2.安) 飛捷",
    "(2.安) 熙熙攘攘",
    "(2.安) 馬普勒的厄運",
    "(6.殷) 鐵口直斷",
    "(2.安) 神霄",
    "(2.安) 天醫",
    "(2.安) 不講WOULD",
    "(2.安) 高斯茵娜",
    "(2.安) 上清",
    "(2.安) 沖霄",
    "(2.安) 雁過寒關",
    "(2.安) 月落繁星滿天",
    "(2.安) 一劍開天門",
    "(2.安) CINDY不來",
    "(2.安) 烏蘭巴托如來",
    "(2.安) 仙風道骨",
    "(2.安) AL1艾莉塔TA",
    "(2.安) 文質彬彬",
    "(2.安) 親愛的小妹妹",
    "(2.安) 南來北往",
    "(2.安) 世外高人",
    "(2.安) JUDY不去",
    "(2.安) 烤大便",
    "(2.安) 親愛的趕緊來",
    "(2.安) 烏蘭巴托菩提",
    "(2.安) 亭亭玉立",
    "(2.安) 冥火照紅塵",
    "胤洛劍齊",
    "箭出無悔",
    "渡塵劫",
]

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "lin_focus")
os.makedirs(APP_DIR, exist_ok=True)
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
logging.basicConfig(
    filename=os.path.join(APP_DIR, "error.log"),
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s %(message)s"
)


def _log_uncaught(exc_type, exc_value, exc_tb):
    """全域未捕捉例外寫 error.log（主執行緒與背景執行緒共用）。"""
    try:
        logging.error("uncaught exception",
                      exc_info=(exc_type, exc_value, exc_tb))
    except Exception:
        pass


sys.excepthook = _log_uncaught
threading.excepthook = lambda args: _log_uncaught(
    args.exc_type, args.exc_value, args.exc_traceback)

# Windows 常數
WH_KEYBOARD_LL, HC_ACTION, LLKHF_INJECTED = 13, 0, 0x10
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
WM_KEYUP, WM_SYSKEYUP = 0x0101, 0x0105
VK_SHIFT, VK_MENU, KEYEVENTF_KEYUP = 0x10, 0x12, 0x0002
MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}

user32 = kernel32 = gdi32 = None


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint), ("scanCode", ctypes.c_uint),
        ("flags", ctypes.c_uint), ("time", ctypes.c_uint),
        ("dwExtraInfo", ctypes.c_size_t)
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long), ("top", ctypes.c_long),
        ("right", ctypes.c_long), ("bottom", ctypes.c_long)
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    # 64 位元版：BaseAddress/AllocationBase 為指標，RegionSize 為 SIZE_T
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_uint),
        ("PartitionId", ctypes.c_ushort),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_uint),
        ("Protect", ctypes.c_uint),
        ("Type", ctypes.c_uint),
    ]


HOOKPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p)
ENUMPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_bool, ctypes.c_void_p, ctypes.c_size_t)


def init_windows_api():
    global user32, kernel32, gdi32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    user32.UnhookWindowsHookEx.restype = ctypes.c_bool
    user32.mouse_event.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t]
    user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint, ctypes.c_size_t]
    user32.EnumWindows.argtypes = [ENUMPROC, ctypes.c_size_t]
    user32.EnumChildWindows.argtypes = [ctypes.c_void_p, ENUMPROC, ctypes.c_size_t]
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.SendMessageTimeoutW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = ctypes.c_bool
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = ctypes.c_bool
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = ctypes.c_bool
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetParent.restype = ctypes.c_void_p
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.GetDC.restype = ctypes.c_void_p
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.ReleaseDC.restype = ctypes.c_int
    gdi32.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.GetPixel.restype = ctypes.c_uint
    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_bool, ctypes.c_uint]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.VirtualQueryEx.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
    kernel32.VirtualQueryEx.restype = ctypes.c_size_t
    kernel32.ReadProcessMemory.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    kernel32.ReadProcessMemory.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool


# ---------- 設定 ----------
settings = dict(DEFAULTS)
priority_targets = []         # 優先敵人 ID 清單（最多 60 個）
preset_targets = list(DEFAULT_PRESET_TARGETS)  # 預設敵人 ID 清單（右側面板點兩下加入優先清單）
auto_loop_mode = False        # 預設 False（單次按鍵觸發，最省資源）
fallback_first_alive = False  # 找不到名單時是否改點第 1 個亮色活人
always_top_priority = False   # True：有更高順位立刻切換；False：高5名才切換
first_row_y = FIRST_ROW_Y         # 清單第一列中心 Y（client 座標，可校準）
row_height = ROW_HEIGHT           # 清單列高（可校準）
vk_to_action = {}

# 集火診斷：保留最近 20 次，視窗未開時存全域，開窗顯示。
# 背景執行緒只把最新 snapshot 放進 pending，絕不直接碰 tkinter
# （跨執行緒呼叫 root.after / widget 會讓 Tcl 崩潰閃退）；
# 主執行緒 process_queue 每輪取走 pending 再更新診斷區。
_focus_diag_history = []
_focus_diag_lock = threading.Lock()
_focus_diag_pending = None


def _record_focus_diag(text):
    """記錄一次集火診斷（最近 20 次）；任何執行緒可呼叫，永不拋例外。"""
    global _focus_diag_pending
    try:
        stamp = time.strftime("%H:%M:%S")
        entry = f"[{stamp}] {text}"
        with _focus_diag_lock:
            _focus_diag_history.append(entry)
            del _focus_diag_history[:-20]
            _focus_diag_pending = "\n\n".join(reversed(_focus_diag_history))
        return entry
    except Exception:
        try:
            logging.exception("_record_focus_diag")
        except Exception:
            pass
        return ""


def _take_pending_focus_diag():
    """主執行緒取走待顯示的診斷 snapshot（沒有回傳 None）。"""
    global _focus_diag_pending
    with _focus_diag_lock:
        snapshot = _focus_diag_pending
        _focus_diag_pending = None
    return snapshot


def _focus_diag_snapshot():
    with _focus_diag_lock:
        if not _focus_diag_history:
            return "（尚無集火診斷：按集火熱鍵後這裡會顯示卡在哪一步）"
        return "\n\n".join(reversed(_focus_diag_history))


def rebuild_vk_map():
    vk_to_action.clear()
    vk_to_action.update({vk: name for name, vk in settings.items()})


def load_settings():
    global priority_targets, preset_targets, auto_loop_mode, fallback_first_alive
    global always_top_priority, first_row_y, row_height
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            raise ValueError("settings.json 不是物件")
        used = set()
        for key, default in DEFAULTS.items():
            try:
                vk = int(saved.get(key, default))
            except (TypeError, ValueError):
                vk = default
            if not 1 <= vk <= 0xFF or vk in MODIFIERS or vk in used:
                vk = default
            settings[key] = vk
            used.add(vk)
        raw_targets = saved.get("priority_targets", [])
        if isinstance(raw_targets, list):
            priority_targets = [str(t).strip() for t in raw_targets if str(t).strip()][:MAX_TARGETS]
        # preset_targets：settings 沒有這個鍵時用內建 47 個預設；
        # 若使用者已存過（包含刪光後的空清單），照存的內容為準，不自動補回
        if "preset_targets" in saved and isinstance(saved["preset_targets"], list):
            preset_targets = [str(t).strip() for t in saved["preset_targets"] if str(t).strip()]
            # 新版新增的預設 ID 一次性合併進既有清單（之後刪除不會再補回）
            try:
                preset_version = int(saved.get("preset_version", 1))
            except (TypeError, ValueError):
                preset_version = 1
            if preset_version < 2:
                existing = {normalize_id(t) for t in preset_targets}
                for name in ("胤洛劍齊", "箭出無悔", "渡塵劫"):
                    if normalize_id(name) not in existing:
                        preset_targets.append(name)
        auto_loop_mode = bool(saved.get("auto_loop_mode", False))
        fallback_first_alive = bool(saved.get("fallback_first_alive", False))
        always_top_priority = bool(saved.get("always_top_priority", False))
        try:
            first_row_y = max(0, min(80, int(saved.get("first_row_y", FIRST_ROW_Y))))
        except (TypeError, ValueError):
            first_row_y = FIRST_ROW_Y
        if first_row_y <= 20:  # 舊預設18點在標題空白區，自動升級
            first_row_y = FIRST_ROW_Y
        try:
            row_height = max(8, min(40, int(saved.get("row_height", ROW_HEIGHT))))
        except (TypeError, ValueError):
            row_height = ROW_HEIGHT
    except FileNotFoundError:
        pass
    except Exception:
        logging.exception("load_settings")
    rebuild_vk_map()


def save_settings():
    try:
        data = dict(settings)
        data["priority_targets"] = priority_targets[:MAX_TARGETS]
        data["preset_targets"] = preset_targets
        data["preset_version"] = 2
        data["auto_loop_mode"] = auto_loop_mode
        data["fallback_first_alive"] = fallback_first_alive
        data["always_top_priority"] = always_top_priority
        data["first_row_y"] = first_row_y
        data["row_height"] = row_height
        tmp_file = SETTINGS_FILE + ".tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(tmp_file, SETTINGS_FILE)
    except Exception:
        logging.exception("save_settings")
    rebuild_vk_map()


# ---------- 按鍵名稱 ----------
SPECIAL_KEYS = {
    0x08: "BackSpace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift",
    0x11: "Ctrl", 0x12: "Alt", 0x1B: "Esc", 0x20: "Space",
    0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home",
    0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓",
    0x2D: "Insert", 0x2E: "Delete", 0xC0: "~"
}


def key_name(vk):
    if vk in SPECIAL_KEYS:
        return SPECIAL_KEYS[vk]
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    return f"VK {vk}"


# ---------- 滑鼠 / 鍵盤動作 ----------
def click(button):
    down, up = MOUSE[button]
    user32.mouse_event(down, 0, 0, 0, 0)
    user32.mouse_event(up, 0, 0, 0, 0)


def double_click_at(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.015)  # 停留 15ms，讓遊戲/夥伴同步滑鼠座標
    click("left")
    time.sleep(0.035)  # 雙擊間隔 35ms，符合 Windows 雙擊判定
    click("left")
    time.sleep(0.010)  # 點擊後停留 10ms，避免太快移動吞掉第二下


def physical_double_click_restore(x, y):
    """實體雙擊清單列，點完滑鼠停在清單列上不復位。

    PostMessage 背景雙擊夥伴自繪清單不吃（點了沒反應），
    改實體點擊。使用者實測滑鼠復位會讓夥伴清單視窗消失，
    之後一直視窗不存在，因此不記錄原位、不歸位。
    """
    # 玩家正按住左鍵（拖曳/跑位）時最多禮讓 0.2 秒，避免打斷操作。
    # GetAsyncKeyState 回傳 signed short，按住時為負值，& 0x8000 判斷正確；
    # 查詢出錯就跳過禮讓直接點擊，不讓集火因此失敗。
    try:
        wait_start = time.monotonic()
        while (user32.GetAsyncKeyState(0x01) & 0x8000) and \
                (time.monotonic() - wait_start < 0.2):
            time.sleep(0.01)
    except Exception:
        logging.exception("GetAsyncKeyState")
    double_click_at(x, y)


def set_key(vk, down):
    user32.keybd_event(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0)


def alt_right_click():
    set_key(VK_MENU, True)
    try:
        time.sleep(0.03)   # 等遊戲註冊修飾鍵，太快會叫不出清單
        click("right")
        time.sleep(0.03)   # 點擊後稍等再放開，確保遊戲收到組合
    finally:
        set_key(VK_MENU, False)


def shift_right_click():
    set_key(VK_SHIFT, True)
    try:
        time.sleep(0.03)   # 等遊戲註冊修飾鍵，太快會叫不出清單
        click("right")
        time.sleep(0.03)   # 點擊後稍等再放開，確保遊戲收到組合
    finally:
        set_key(VK_SHIFT, False)


# ---------- 鎖定清單定位 ----------
def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


_list_hwnd_cache = None
_last_enum_time = 0.0  # 上次全視窗列舉時間（節流用）


def find_list_window(force=False):
    """找鎖定清單視窗。快取有效就直接用；找不到時全列舉有節流，
    鎖定視窗沒開時幾乎不消耗資源。"""
    global _list_hwnd_cache, _last_enum_time
    hwnd = _list_hwnd_cache
    # 快取有效直接用，不要求前景程序相同：診斷視窗在前景時
    # 舊邏輯每輪全視窗列舉，是觸發間隔秒級的主因之一
    if hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd) \
            and _class_name(hwnd) == "TQuickMenuForm":
        return hwnd
    now = time.monotonic()
    if not force and now - _last_enum_time < FIND_WINDOW_THROTTLE_S:
        return None
    _last_enum_time = now
    found = []
    tops = []

    def collect_top(h, _l):
        tops.append(h)
        if user32.IsWindowVisible(h) and _class_name(h) == "TQuickMenuForm":
            found.append(h)
        return True

    def collect_child(h, _l):
        if user32.IsWindowVisible(h) and _class_name(h) == "TQuickMenuForm":
            found.append(h)
        return True

    user32.EnumWindows(ENUMPROC(collect_top), 0)
    for top in tops:
        user32.EnumChildWindows(top, ENUMPROC(collect_child), 0)
    if not found:
        _list_hwnd_cache = None
        return None
    fg = user32.GetForegroundWindow()
    fg_pid = ctypes.c_uint(0)
    user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
    chosen = found[0]
    for h in found:
        pid = ctypes.c_uint(0)
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == fg_pid.value:
            chosen = h
            break
    _list_hwnd_cache = chosen
    return chosen


def _window_text(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _window_rect(hwnd):
    rect = RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    return (0, 0, 0, 0)


def _client_rect_screen(hwnd):
    """client 區換算螢幕座標 (left, top, w, h)，排除視窗邊框/標題列偏移。

    程序已 SetProcessDpiAwareness(2)，座標為實體像素，與 SetCursorPos 一致。
    失敗時退回 GetWindowRect。
    """
    rect = RECT()
    pt = POINT(0, 0)
    if user32.GetClientRect(hwnd, ctypes.byref(rect)) and \
            user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w > 20 and h > 20:
            return (pt.x, pt.y, w, h)
    return _window_rect(hwnd)


def dump_window_texts(hwnd):
    """診斷：列舉夥伴視窗所有子控制項，試讀文字，判斷子控制項是否有文字。

    回傳 (lines, found_text)：lines 為顯示用文字行，
    found_text 表示讀到含中文或步數的文字（可直接讀取）。
    """
    LB_GETCOUNT, LB_GETTEXT, LB_GETITEMRECT = 0x018B, 0x0189, 0x0198
    SMTO_ABORTIFHUNG = 0x0002
    lines = []
    found_text = False

    def note(text):
        nonlocal found_text
        if text and (re.search(r"[\u4e00-\u9fff]", text) or "步" in text):
            found_text = True

    main_text = _window_text(hwnd)
    note(main_text)
    x, y, w, h = _window_rect(hwnd)
    lines.append(f"[{_class_name(hwnd)}] {main_text!r} @ ({x},{y},{w},{h})")

    children = []

    def collect(child, _l):
        children.append(child)
        return True

    user32.EnumChildWindows(hwnd, ENUMPROC(collect), 0)
    if not children:
        lines.append("（無子控制項）")

    for child in children:
        cls = _class_name(child)
        text = _window_text(child)
        note(text)
        x, y, w, h = _window_rect(child)
        vis = "可見" if user32.IsWindowVisible(child) else "隱藏"
        lines.append(f"[{cls}] {text!r} @ ({x},{y},{w},{h}) {vis}")
        if "listbox" in cls.lower():
            result = ctypes.c_size_t(0)
            ok = user32.SendMessageTimeoutW(
                child, LB_GETCOUNT, 0, None, SMTO_ABORTIFHUNG, 200,
                ctypes.byref(result))
            count = int(result.value) if ok else 0
            for i in range(min(count, 50)):
                buf = ctypes.create_unicode_buffer(512)
                ok = user32.SendMessageTimeoutW(
                    child, LB_GETTEXT, i, ctypes.cast(buf, ctypes.c_void_p),
                    SMTO_ABORTIFHUNG, 200, ctypes.byref(result))
                row_text = buf.value if ok else ""
                note(row_text)
                rect = RECT()
                ok = user32.SendMessageTimeoutW(
                    child, LB_GETITEMRECT, i, ctypes.cast(ctypes.byref(rect), ctypes.c_void_p),
                    SMTO_ABORTIFHUNG, 200, ctypes.byref(result))
                coord = f" @ ({rect.left},{rect.top})" if ok else ""
                lines.append(f"  列{i}: {row_text!r}{coord}")
    return lines, found_text


# 即時清單字串格式：「名字 (N步)」或「(2.安) 名字 (N步)」，UTF-16LE


_PARTNER_STEP_BYTES_RE = re.compile(
    rb"\(\x00(?: \x00)?(?:\d\x00){1,3}(?: \x00)?e\x6b\)\x00")


def _scan_chunk_rows(data, base_addr):
    """bytes 層級快速找「(N步)」UTF-16LE，再往前解碼名字。

    回傳 [(名字, 步數, 名字位址)]。比整塊解碼+regex 快得多，
    適合反覆掃描收集。
    """
    rows = []
    for m in _PARTNER_STEP_BYTES_RE.finditer(data):
        # 步數：括號後 1-3 個 ASCII 數字（UTF-16LE 每字 2 bytes）
        digits = b"".join(re.findall(rb"\d", m.group()))
        try:
            steps = int(digits.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            continue
        # 往前取最多 64 bytes 解碼名字（名字最長約 24 字 + 前綴）
        start = max(0, m.start() - 64)
        # 對齊 UTF-16 邊界：以括號位置為準往前偶數 bytes
        if (m.start() - start) % 2:
            start += 1
        prefix = data[start:m.start()].decode("utf-16-le", errors="ignore")
        nm = re.search(
            r"((?:\([^()]{1,8}\)\s*)?[^\s()\x00-\x1f]{2,24})\s*$", prefix)
        if not nm:
            continue
        name = nm.group(1).strip()
        if "%" in name or not re.search(r"[一-鿿A-Za-z0-9]", name):
            continue
        name_addr = base_addr + start + nm.start(1) * 2
        rows.append((name, steps, name_addr))
    return rows


def _valid_row_name(name):
    """清單列名字合法性：排除模板 %s、系統字串與亂碼。"""
    if not name or "%" in name or len(name) > 24:
        return False
    core = re.sub(r"^\([^()]{1,8}\)\s*", "", name)
    if len(core) < 2:
        return False
    if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9_(). ]+", name):
        return False
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", core):
        return False
    if core.isdigit():
        return False
    return True


def _is_death_gray(color):
    """死亡暗灰字色值（寬鬆判定，涵蓋各種灰階）。

    純記憶體顏色值（GDI COLORREF 0x00BBGGRR），非截圖/OCR。
    最高 byte 須為 0，避免把指標/其他資料誤判成灰色。
    RGB 色差 <=25（近灰色）且最亮通道在 60~185 之間即判死亡：
    涵蓋 0x808080、0x666666、0x777777、0x999999、0xA0A0A0 等，
    活人亮白字最暗通道 >=200，不會誤殺。
    """
    if color is None or (color >> 24) != 0:
        return False
    r = color & 0xFF
    g = (color >> 8) & 0xFF
    b = (color >> 16) & 0xFF
    hi = max(r, g, b)
    lo = min(r, g, b)
    return (hi - lo) <= 25 and 60 <= hi <= 185


def _classify_draw_color(color):
    """繪圖顏色 int32（0x00BBGGRR）-> 狀態；未知回傳 None。

    存活亮白字最暗通道 >=200（含淡藍白）；死亡暗灰字色差 <=25
    且亮度 60~185；不在畫面暗青綠 G/B 明顯高於 R。
    """
    if color is None or (color >> 24) != 0:
        return None
    r = color & 0xFF
    g = (color >> 8) & 0xFF
    b = (color >> 16) & 0xFF
    hi = max(r, g, b)
    lo = min(r, g, b)
    if lo >= 200:
        return "存活"
    if (hi - lo) <= 25 and 60 <= hi <= 185:
        return "死亡"
    # 暗青綠：G/B 明顯高於 R（如 RGB(65,129,131)）
    if g > 80 and b > 80 and g - r > 25 and b - r > 25:
        return "不在畫面"
    return None


def _parse_draw_buffer(data, name_off=128):
    """解析繪圖緩衝區一列：名字在 name_off，前方顏色約 -80。

    data 為名字前128+後128 bytes。回傳 dict 或 None：
    {name, steps(None=無步數), color, colors:[(偏移,值)], state,
    is_targeted(名字前有▶鎖定標記)}
    帶步數與無步數列都接受合法名字。
    死亡判定只看前方 -80 與 -68 兩槽：任一槽為死亡灰
    （色差<=25、亮度60~185）即該次採樣判死亡，兩槽皆無
    灰且有步數判存活。不再掃 -96~-56 整段，避免其他槽位
    殘留色值誤判；名字/顏色寫入非原子的撕裂讀取，交由
    收集層 alive_hits/death_hits 比例投票決定最終狀態。
    colors 只記錄 -80/-68 兩槽的已知色值供診斷校準。
    """
    if len(data) <= name_off:
        return None
    # UTF-16LE 字串：讀到 0x0000 為止
    units = []
    for off in range(name_off, len(data) - 1, 2):
        unit = data[off] | (data[off + 1] << 8)
        if unit == 0:
            break
        units.append(unit)
        if len(units) > 40:
            return None
    if not units:
        return None
    try:
        text = bytes().join(u.to_bytes(2, "little")
                            for u in units).decode("utf-16-le").strip()
    except (UnicodeDecodeError, ValueError):
        return None
    # ▶ 鎖定標記：夥伴在目前鎖定攻擊的目標列名前加三角形，
    # 清洗名字前先保留為 is_targeted（死亡灰字列也會帶▶）
    is_targeted = text[:1] in ("▶", "▷", "►", "△", "▲")
    text = text.lstrip("▶▷►△▲!！*・•- ").strip()
    # 快取緩衝區起點可能落在中文段，英數前段（Dark不閉的Dark、
    # ALI艾莉塔TA的ALI）在起點之前被切掉；實機回收失敗，
    # 推測英數段與中文之間隔著▶/空白/控制字元或殘留分隔符。
    # 名字以中文開頭時往前掃：先跳過至多 4 個分隔字元
    # （▶▷►△▲、空白、控制字元、標點），再回收英數段
    # （含全形英數，須含字母、長度>=2）；英數段前是什麼
    # 不再限制（上一列殘留中文接在分隔符前也回收）。
    # 掃到中文/其他字元即停，避免誤接上一列名字。
    if text and "\u4e00" <= text[0] <= "\u9fff":
        pre = []
        skipped = 0
        for off in range(name_off - 2, max(name_off - 42, -1), -2):
            unit = data[off] | (data[off + 1] << 8)
            ch = chr(unit)
            half = unicodedata.normalize("NFKC", ch)
            if len(half) == 1 and half.isascii() and half.isalnum():
                pre.append(half)
                continue
            if pre:
                if ch in "▶▷►△▲":
                    is_targeted = True
                break
            if unit < 0x20 or ch in "▶▷►△▲ \t　!！*・•-()（）[]":
                if ch in "▶▷►△▲":
                    is_targeted = True
                skipped += 1
                if skipped > 4:
                    break
                continue
            break
        if len(pre) >= 2 and any(c.isalpha() for c in pre):
            text = "".join(reversed(pre)) + text
    m = re.fullmatch(
        r"((?:\([^()]{1,8}\)\s*)?[^\s()\x00-\x1f]{2,24})"
        r"(?:\s*\((\d{1,3})步\))?", text)
    if not m:
        return None
    name = m.group(1).strip()
    steps = int(m.group(2)) if m.group(2) is not None else None
    if steps is not None and steps > 99:
        return None
    if not _valid_row_name(name):
        return None
    # 前方顏色只看 -80 / -68 兩槽（實測死亡灰出現在這兩處；
    # -48 等處是常駐色盤白，掃整段會被殘留色值誤判）
    colors = []
    death_gray = None
    for rel_off in (-80, -68):
        off = name_off + rel_off
        if off < 0 or off + 4 > len(data):
            continue
        val = struct.unpack_from("<I", data, off)[0]
        if _classify_draw_color(val) is not None:
            colors.append((rel_off, val))
        if death_gray is None and _is_death_gray(val):
            death_gray = val
    color = colors[0][1] if colors else None
    if steps is None:
        state = "不在畫面"
    elif death_gray is not None:
        state = "死亡"
        color = death_gray
    else:
        # 有步數一定在畫面內；-80/-68 兩槽皆無死亡灰即存活
        state = "存活"
    return {"name": name, "steps": steps, "color": color,
            "colors": colors, "state": state,
            "is_targeted": is_targeted}


_draw_buffer_cache = None  # {"pid", "candidates", "misses"} 同 PID 沿用，連續 3 輪解析 0 重定位


def _transition_rounds(names):
    """轉換序列切輪：名字在當輪重複出現即一輪結束、新輪開始。

    回傳 (已完成輪次 list, 進行中輪次)。例 A B C A B C ->
    ([[A,B,C],[A,B,C]], [C])；漏抓一人的輪次人數/順序會不同。
    """
    rounds, cur = [], []
    for name in names:
        if name in cur:
            rounds.append(cur)
            cur = [name]
        else:
            cur.append(name)
    return rounds, cur



def _restore_row_order(first_seen, transitions):
    """由轉換序列還原清單由上到下順序。

    transitions: [(monotonic時間, 名字)]，名字變化時記錄一筆。
    夥伴逐列重畫，轉換邊 A->B 表示 B 在 A 的下一列；整份清單
    重畫形成循環。起點取入邊最少者；同分時取轉換間隔最大處
    之後的列（兩輪重畫之間的停頓通常最長，該列即第一列）。
    資料不足以成環時退回首次出現順序補齊，保證不漏列。
    """
    names = list(first_seen)
    if len(names) <= 1 or not transitions:
        return names
    name_set = set(names)
    succ_counts = {n: {} for n in names}
    in_counts = {n: 0 for n in names}
    gap_before = {n: 0.0 for n in names}
    all_gaps = []
    prev_t, prev_name = transitions[0]
    for t, name in transitions[1:]:
        if name not in name_set or prev_name not in name_set:
            prev_t, prev_name = t, name
            continue
        if name != prev_name:
            succ_counts[prev_name][name] = \
                succ_counts[prev_name].get(name, 0) + 1
            in_counts[name] += 1
            gap_before[name] = max(gap_before[name], t - prev_t)
            all_gaps.append(t - prev_t)
        prev_t, prev_name = t, name
    successor = {}
    for src, dsts in succ_counts.items():
        if dsts:
            successor[src] = max(dsts.items(), key=lambda kv: kv[1])[0]
    if not successor:
        return names
    # 起點判定：兩輪重畫間停頓明顯較長時，停頓後第一列即清單
    # 第一列（優先於入邊數，收集截斷會讓入邊差一）；無明顯停頓
    # 時取入邊最少者，同分取間隔最大、首次出現較早。
    start = None
    if all_gaps:
        sorted_gaps = sorted(all_gaps)
        median_gap = sorted_gaps[len(sorted_gaps) // 2]
        max_gap_name = max(names, key=lambda n: gap_before[n])
        # 停頓最大處之後為第一列（門檻放寬，短收集也適用）
        if gap_before[max_gap_name] >= max(0.012, median_gap * 2.5):
            start = max_gap_name
    if start is None and transitions:
        # 無明顯停頓：收集開始時緩衝區多半停在上一輪最後一列
        # （兩輪重畫間停頓期間緩衝區不變），故第一列推斷為
        # 起始列的後繼；起始列停留被收集起點截斷，間隔不可靠，
        # 不能用首次出現順序當清單順序（會旋轉錯位）。
        initial = transitions[0][1]
        if initial in successor and len(successor) >= len(names) - 1:
            start = successor[initial]
    if start is None:
        start = min(
            names,
            key=lambda n: (in_counts[n], -gap_before[n], names.index(n)))
    order = []
    cur = start
    while cur is not None and cur not in order:
        order.append(cur)
        cur = successor.get(cur)
    # 未被後繼鏈涵蓋的列依首次出現順序補在後面，不漏列
    for name in names:
        if name not in order:
            order.append(name)
    return order


def _transitions_complete(first_seen, transitions):
    """轉換序列是否抓到完整一輪且無漏邊/錯邊。

    條件：有一輪涵蓋全部名字；每人的後繼唯一、每人的前任
    唯一（漏一幀或接錯邊會出現一對多）。單人視為完整。
    """
    names = list(first_seen)
    if len(names) <= 1:
        return True
    name_set = set(names)
    rounds, _cur = _transition_rounds(
        [name for _t, name in transitions if name in name_set])
    if not any(len(r) == len(names) and set(r) == name_set
               for r in rounds):
        return False
    succ, pred = {}, {}
    seq = [name for _t, name in transitions if name in name_set]
    for prev_name, name in zip(seq, seq[1:]):
        if prev_name == name:
            continue
        if succ.setdefault(prev_name, name) != name:
            return False
        if pred.setdefault(name, prev_name) != prev_name:
            return False
    return len(succ) == len(names) and len(pred) == len(names)


def _fixed_rule_order(collected, first_seen):
    """固定規則排序校準：有步數在前（步數近到遠），無步數在後。

    同步數/同組依首次出現順序。轉換序列不完整（漏邊）時用，
    避免有向圖接錯邊算出錯誤列號。
    """
    seen_idx = {name: i for i, name in enumerate(first_seen)}

    def key(name):
        steps = collected[name].get("steps")
        return (steps is None,
                steps if steps is not None else 0,
                seen_idx.get(name, 0))

    return sorted(first_seen, key=key)


def _locate_draw_buffers(handle, max_candidates=4):
    """簡單定位：低位址優先掃 UTF-16LE「名字 (N步)」，找到候選就用。"""
    locate_deadline = time.monotonic() + 2.0
    MEM_COMMIT = 0x1000
    PAGE_GUARD = 0x0100
    READABLE = (0x02, 0x04, 0x08, 0x20, 0x40, 0x80)
    CHUNK = 4 * 1024 * 1024
    OVERLAP = 256
    buf = ctypes.create_string_buffer(CHUNK)
    bytes_read = ctypes.c_size_t(0)

    def scan_range(lo, hi, found):
        addr = lo
        mbi = MEMORY_BASIC_INFORMATION()
        while addr < hi and len(found) < 16 \
                and time.monotonic() < locate_deadline:
            ret = kernel32.VirtualQueryEx(
                handle, ctypes.c_void_p(addr), ctypes.byref(mbi),
                ctypes.sizeof(mbi))
            if not ret:
                break
            base = mbi.BaseAddress or addr
            size = int(mbi.RegionSize)
            next_addr = base + size
            if next_addr <= addr:
                break
            addr = next_addr
            if size == 0 or mbi.State != MEM_COMMIT:
                continue
            if mbi.Protect & PAGE_GUARD:
                continue
            if (mbi.Protect & 0xFF) not in READABLE:
                continue
            start = max(base, lo)
            end = min(base + size, hi)
            if end <= start:
                continue
            offset = 0
            span = end - start
            while offset < span and len(found) < 16 \
                    and time.monotonic() < locate_deadline:
                read_len = min(CHUNK, span - offset)
                ok = kernel32.ReadProcessMemory(
                    handle, ctypes.c_void_p(start + offset), buf,
                    read_len, ctypes.byref(bytes_read))
                got = int(bytes_read.value) if ok else 0
                if got > 0:
                    for name, _steps, name_addr in _scan_chunk_rows(
                            buf.raw[:got], start + offset):
                        if not _valid_row_name(name):
                            continue
                        if any(abs(name_addr - c) < 0x1000
                               for c in found):
                            continue
                        found.append(name_addr)
                        if len(found) >= 16:
                            break
                if read_len <= OVERLAP:
                    break
                offset += read_len - OVERLAP

    found = []
    scan_range(0x100000, 0x4000000, found)   # 低位址優先
    if not found:
        scan_range(0, 0x100000, found)
    if not found:
        scan_range(0x4000000, 0x80000000, found)
    found.sort()
    return found[:max_candidates]


def _vote_state(steps, alive_hits, death_hits, tail_deaths=0):
    """狀態投票：尾部連續死亡>=5判死亡（剛被打死時不被
    死前白字票數拖累）；死亡比例>55%且death_hits>=3判死亡；
    存活比例>=75%且alive_hits>=5判存活；中間地帶判未知
    （不點，寧可不點也不點死人）。無步數一律不在畫面。"""
    if steps is None:
        return "不在畫面"
    if tail_deaths >= 5:
        return "死亡"
    total = alive_hits + death_hits
    if total <= 0:
        return "未知"
    if death_hits >= 3 and death_hits / total > 0.55:
        return "死亡"
    if alive_hits >= 5 and alive_hits / total >= 0.75:
        return "存活"
    return "未知"


def collect_partner_rows(duration=0.08, expected_count=None, hwnd=None):
    """純記憶體快讀夥伴清單列（B 極簡版）。

    收集固定 duration 秒（集火 0.08 秒），集齊上輪像素人數
    提早結束。緩衝區簡單掃描定位、低位址優先，找到候選就用；
    同 PID 沿用快取，連續 3 輪解析 0 才重定位。
    回傳 (rows, meta)。
    """
    global _draw_buffer_cache
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    READ_SIZE = 256
    NAME_OFF = 128
    meta = {"pid": 0, "win_info": "", "candidates": [], "polls": 0,
            "total_reads": 0, "parsed": 0, "transitions": [],
            "error": None, "hwnd": None, "rect": None,
            "collect_seconds": 0.0, "order_method": "無",
            "expected_count": expected_count}
    hwnd = hwnd or find_list_window(force=True)
    if not hwnd:
        meta["error"] = "未偵測到夥伴鎖定視窗（請先叫出清單）。"
        return [], meta
    meta["hwnd"] = hwnd
    wx, wy, ww, wh = _client_rect_screen(hwnd)
    meta["rect"] = (wx, wy, ww, wh)
    meta["win_info"] = f"TQuickMenuForm client座標=({wx},{wy}) 寬={ww} 高={wh}"
    pid = ctypes.c_uint(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        meta["error"] = "取得程序 PID 失敗。"
        return [], meta
    meta["pid"] = pid.value
    dll_status = "未啟用"
    try:
        import dll_bridge
        if not dll_bridge.ensure_hook_injected(pid.value):
            dll_status = "DLL注入失敗"
        else:
            hooked = dll_bridge.read_hooked_rows(pid.value)
            if hooked:
                meta["candidates"] = [0xD1100000]
                meta["polls"] = 1
                meta["total_reads"] = 1
                meta["parsed"] = len(hooked)
                meta["order_method"] = "DLL畫字直讀（精準Y）"
                meta["transitions"] = [r["name"] for r in hooked]
                return hooked, meta
            dll_status = "DLL已注入(0列)"
    except Exception as e:
        dll_status = f"DLL異常:{e}"
    _record_focus_diag(f"DLL狀態={dll_status}")

    handle = kernel32.OpenProcess(

        PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid.value)
    if not handle:
        err = ctypes.get_last_error()
        hint = "，請以系統管理員身分執行 LIN-R 再試" if err == 5 else ""
        meta["error"] = f"OpenProcess 失敗（錯誤碼 {err}，權限不足{hint}）。"
        return [], meta
    per_cand = {}
    read_buf = ctypes.create_string_buffer(READ_SIZE)
    bytes_read = ctypes.c_size_t(0)

    union_names = set()

    def best_count():
        # 多候選合併去重後的人數（單一緩衝區只收 1 人時，
        # 其他候選補齊才算集齊）
        return len(union_names)

    def poll(candidates, seconds, stop_on_first_parse=False):
        parsed_before = meta["parsed"]
        deadline = time.monotonic() + seconds
        while True:
            meta["polls"] += 1
            for cand in candidates:
                slot = per_cand.setdefault(cand, {
                    "collected": {}, "order": [], "transitions": [],
                    "parsed": 0, "last_name": None})
                ok = kernel32.ReadProcessMemory(
                    handle, ctypes.c_void_p(cand - NAME_OFF), read_buf,
                    READ_SIZE, ctypes.byref(bytes_read))
                meta["total_reads"] += 1
                got = int(bytes_read.value) if ok else 0
                if got <= NAME_OFF:
                    continue
                row = _parse_draw_buffer(read_buf.raw[:got], NAME_OFF)
                if not row:
                    continue
                slot["parsed"] += 1
                meta["parsed"] += 1
                name = row["name"]
                now = time.monotonic()
                if name != slot["last_name"]:
                    slot["transitions"].append((now, name))
                    slot["last_name"] = name
                if name not in slot["collected"]:
                    slot["order"].append(name)
                union_names.add(name)
                prev = slot["collected"].get(name)
                is_alive = row["state"] == "存活"
                is_death = row["state"] == "死亡"
                alive_hits = (prev.get("alive_hits", 0) if prev else 0) \
                    + (1 if is_alive else 0)
                death_hits = (prev.get("death_hits", 0) if prev else 0) \
                    + (1 if is_death else 0)
                if is_death:
                    tail_deaths = (prev.get("tail_deaths", 0)
                                   if prev else 0) + 1
                elif is_alive:
                    tail_deaths = 0
                else:
                    tail_deaths = prev.get("tail_deaths", 0) if prev else 0
                row["alive_hits"] = alive_hits
                row["death_hits"] = death_hits
                row["tail_deaths"] = tail_deaths
                if row.get("is_targeted"):
                    row["targeted_time"] = now
                elif prev and prev.get("is_targeted"):
                    row["is_targeted"] = True
                    row["targeted_time"] = prev.get("targeted_time", 0.0)
                row["state"] = _vote_state(
                    row["steps"], alive_hits, death_hits, tail_deaths)
                slot["collected"][name] = row
            if stop_on_first_parse \
                    and meta["parsed"] > parsed_before:
                return
            if expected_count and expected_count >= 2 \
                    and best_count() >= expected_count:
                return
            if meta["polls"] % 256 == 0:
                time.sleep(0)
            if time.monotonic() >= deadline:
                return

    try:
        start = time.monotonic()
        candidates = []
        if _draw_buffer_cache and _draw_buffer_cache.get("pid") == pid.value:
            candidates = list(_draw_buffer_cache.get("candidates") or [])
        if candidates:
            parsed_before = meta["parsed"]
            poll(candidates, duration)
            if meta["parsed"] > parsed_before:
                _draw_buffer_cache["misses"] = 0
            else:
                _draw_buffer_cache["misses"] = _draw_buffer_cache.get("misses", 0) + 1
                if _draw_buffer_cache["misses"] >= 3:
                    _draw_buffer_cache = None
                    candidates = []
        if not candidates:
            candidates = _locate_draw_buffers(handle)
            if not candidates:
                meta["error"] = "找不到繪圖緩衝區，請先開夥伴清單（清單裡要有人且帶步數）再試。"
                return [], meta
            _draw_buffer_cache = {"pid": pid.value,
                                  "candidates": list(candidates),
                                  "misses": 0}
            poll(candidates, duration)
        meta["candidates"] = candidates
        meta["collect_seconds"] = round(time.monotonic() - start, 3)
    finally:
        kernel32.CloseHandle(handle)
    if not per_cand:
        return [], meta
    # 多候選合併去重：同名取取樣較多者，▶標記任一候選
    # 有就保留；首次出現順序依各候選轉換時間合併排序
    merged = {}
    first_time = {}
    all_transitions = []
    for slot in per_cand.values():
        all_transitions.extend(slot["transitions"])
        for t, name in slot["transitions"]:
            if name not in first_time or t < first_time[name]:
                first_time[name] = t
        for name, row in slot["collected"].items():
            prev = merged.get(name)
            if prev is None or (row.get("alive_hits", 0)
                                + row.get("death_hits", 0)
                                > prev.get("alive_hits", 0)
                                + prev.get("death_hits", 0)):
                merged[name] = row
            if row.get("is_targeted") and not merged[name].get("is_targeted"):
                merged[name] = dict(merged[name])
                merged[name]["is_targeted"] = True
                merged[name]["targeted_time"] = row.get("targeted_time", 0.0)
    if not merged:
        return [], meta
    all_transitions.sort(key=lambda tn: tn[0])
    best = {"collected": merged,
            "order": sorted(merged, key=lambda n: first_time.get(n, 0.0)),
            "transitions": all_transitions}
    if _transitions_complete(best["order"], best["transitions"]):
        order = _restore_row_order(best["order"], best["transitions"])
        meta["order_method"] = "轉換序列還原"
    else:
        order = _fixed_rule_order(best["collected"], best["order"])
        meta["order_method"] = "固定規則（步數近到遠）"
    rows = []
    for idx, name in enumerate(order):
        row = dict(best["collected"][name])
        row["index"] = idx
        rows.append(row)
    targeted_rows = [r for r in rows if r.get("is_targeted")]
    if len(targeted_rows) > 1:
        latest = max(targeted_rows,
                     key=lambda r: r.get("targeted_time", 0.0))
        for r in targeted_rows:
            if r is not latest:
                r["is_targeted"] = False
    meta["transitions"] = [name for _t, name in best["transitions"]]
    return rows, meta

def watch_partner_draw_buffer():
    """診斷：盯讀繪圖緩衝區收集 3 秒（唯讀），顯示順序與轉換序列。

    回傳 (pid, elapsed, analysis, error)，analysis 含 candidates/
    polls/total_reads/parsed/rows/transitions/win_info。
    """
    start_time = time.monotonic()
    rows, meta = collect_partner_rows(duration=3.0)
    elapsed = time.monotonic() - start_time
    if meta["error"] and not rows:
        return meta["pid"], elapsed, None, meta["error"]
    analysis = {
        "win_info": meta["win_info"],
        "candidates": meta["candidates"],
        "polls": meta["polls"],
        "total_reads": meta["total_reads"],
        "parsed": meta["parsed"],
        "rows": rows,
        "transitions": meta["transitions"],
        "order_method": meta.get("order_method"),
    }
    return meta["pid"], elapsed, analysis, None


def normalize_id(text):
    """正規化後精準比對：剝除括號前綴（如 (2.安) 伺服器前綴）、
    全形轉半形、統一小寫、去空白。記憶體讀到的名字精準，
    不做字典校正/模糊/形近字猜測，正規化後相等才算同一人。
    """
    norm = unicodedata.normalize("NFKC", text).lower()
    norm = re.sub(r"[\(\[][^\(\)\[\]]*[\)\]]", "", norm)  # 括號內全部不要（伺服器前綴、步數等）
    norm = re.sub(r"\s+", "", norm)
    return norm


def _priority_rank_for_name(name, rank_by_norm):
    """優先順位配對：精準配對優先；配不到時唯一容錯配對。

    夥伴清單可能截斷名字前/中/後段（如 Dark不閉只顯示不閉、
    ALI艾莉塔TA只顯示艾莉塔），或收集名多帶殘留字元。
    收集名 normalize 後長度>=2，且收集名是優先名子字串、
    或優先名是收集名子字串，且優先清單只有一個符合，
    才算配對；多個符合（如烏蘭巴托香蕉/菩提/如來共用
    前段，收集「烏蘭巴托」）不配，避免誤打路人。
    回傳 (rank 或 None, 是否容錯配對)。
    """
    norm = normalize_id(name)
    if norm in rank_by_norm:
        return rank_by_norm[norm], False
    if len(norm) < 2:
        return None, False
    candidates = [rank for priority_norm, rank in rank_by_norm.items()
                  if len(priority_norm) >= 2
                  and (norm in priority_norm or priority_norm in norm)]
    if len(candidates) == 1:
        return candidates[0], True
    return None, False


def _dedupe_key(name):
    """去重鍵：normalize 後為空字串（特殊格式 ID）時改用原名小寫，避免被吞掉。"""
    return normalize_id(name) or name.strip().lower()


_last_clicked_pid = None   # 上次點擊的目標 ID，巡檢黏住目標用
_last_click_time = 0.0     # 上次點擊時間（time.monotonic）


def _is_overlay_pixel(r, g, b):
    """紅框校準 overlay 的紅線/黃色列號/青色虛線像素，像素
    掃列時排除，避免 overlay 蓋在清單上造成誤判。"""
    return ((r > 200 and g < 80 and b < 80)          # 紅 #ff0000
            or (r > 200 and g > 200 and b < 80)      # 黃 #ffff00
            or (r < 80 and g > 200 and b > 200))     # 青 #00e5ff


def _classify_text_pixel(r, g, b):
    """單一文字像素對固定顏色表分類；非文字色回傳 None。

    存活淡藍白 RGB(148,222,255)/亮白 hi>=200；死亡暗灰
    約 RGB(128,128,128)：色差<=30 且 90<=hi<=185（下限
    90 避開底色深灰約 65，空列不誤判死亡）；不在畫面
    暗青綠約 RGB(65,129,131)：G/B 比 R 高 25 以上且
    hi<200。
    """
    hi = max(r, g, b)
    lo = min(r, g, b)
    if hi >= 200:
        return "存活"
    if hi - lo <= 30 and 90 <= hi <= 185:
        return "死亡"
    if g - r > 25 and b - r > 25 and hi < 200:
        return "不在畫面"
    return None


def _classify_triangle_pixel(r, g, b):
    """▶ 三角形像素對顏色表分類；非三角形色回傳 None。

    紅▶攻擊中約 RGB(255,0,0)：R>180 且 G<80、B<80；
    白▶鎖定中 RGB(255,255,255)：R/G/B 皆 >200。
    """
    if r > 180 and g < 80 and b < 80:
        return "攻擊中"
    if r > 200 and g > 200 and b > 200:
        return "鎖定中"
    return None


def _row_pixel_counts(hdc, client_y, x_start, x_end, height, classify,
                      exclude_overlay=True):
    """掃一列 x 範圍像素，依 classify 累計各類像素數與代表色。

    回傳 {類別: [像素數, 代表 RGB, 出現列數 set]}；代表色取
    該類最亮像素。overlay 像素排除（紅框校準時不誤判）。
    """
    counts = {}
    half = min(4, max(2, row_height // 2 - 1))
    # x 每 3px、y 每 2px 取樣：GetPixel 逐點是每輪秒級
    # 延遲主因（14 列全掃上萬點），取樣變稀判定門檻不變
    for dy in range(-half, half + 1, 2):
        y = client_y + dy
        if y < 0 or y >= height:
            continue
        for x in range(x_start, x_end, 3):
            color = gdi32.GetPixel(hdc, x, y)
            if color == 0xFFFFFFFF:  # CLR_INVALID
                continue
            r = color & 0xFF
            g = (color >> 8) & 0xFF
            b = (color >> 16) & 0xFF
            if exclude_overlay and _is_overlay_pixel(r, g, b):
                continue
            kind = classify(r, g, b)
            if kind is None:
                continue
            slot = counts.setdefault(kind, [0, None, set()])
            slot[0] += 1
            slot[2].add(y)
            if slot[1] is None or max(r, g, b) > max(slot[1]):
                slot[1] = (r, g, b)
    return counts


def _pixel_row_state(hdc, client_y, width, height):
    """掃一列文字像素判定狀態（純像素顏色，非 OCR）。

    文字區 x 由 37 起（避開左側標記與鎖定 ▶）至
    右緣。存活像素>=3 判存活；否則死亡/不在畫面取像素
    數多者（抗鋸齒邊緣雜色較少）；都不足 3 像素判空列
    （底色深灰約 65 不入表）。
    回傳 (狀態, 代表 RGB 或 None)，狀態為
    存活/死亡/不在畫面/空列。
    """
    counts = _row_pixel_counts(
        hdc, client_y, 37, max(38, width - 4), height,
        _classify_text_pixel)
    alive = counts.get("存活")
    if alive and alive[0] >= 3:
        return "存活", alive[1]
    best = None
    for state in ("死亡", "不在畫面"):
        slot = counts.get(state)
        if slot and slot[0] >= 3 and \
                (best is None or slot[0] > counts[best][0]):
            best = state
    if best is not None:
        return best, counts[best][1]
    return "空列", None


def _pixel_triangle_state(hdc, client_y, width, height):
    """掃一列名字旁鎖定 ▶ 窄區（x 25~40）。

    清單最左邊大三角形是夥伴標記ID（顏色可選，含紅/白），
    x<25 完全不讀，避免隊友標記紅/白誤判攻擊中/鎖定中；
    只看名字左側小三角形：紅▶=攻擊中、白▶=鎖定中，
    須 >=3 像素且跨 >=2 列（排除紅框 overlay 單列紅線），
    兩色都有取像素多者。同一趟掃描另記錄右區非底色像素
    主要色與 x 範圍供診斷確認鎖定 ▶ 實際位置。
    回傳 (狀態或 None, 代表 RGB 或 None, 診斷字串)，
    診斷格式「RGB(r, g, b)(x=min-max) ...」主要色至多
    4 色（取樣 x/y 每 2px，x 範圍為取樣值），無則「無」。
    """
    counts = {}
    colors = {}
    half = min(4, max(2, row_height // 2 - 1))
    for dy in range(-half, half + 1, 2):
        y = client_y + dy
        if y < 0 or y >= height:
            continue
        for x in range(25, min(41, width), 2):
            color = gdi32.GetPixel(hdc, x, y)
            if color == 0xFFFFFFFF:  # CLR_INVALID
                continue
            r = color & 0xFF
            g = (color >> 8) & 0xFF
            b = (color >> 16) & 0xFF
            kind = _classify_triangle_pixel(r, g, b)
            if kind is not None:
                slot = counts.setdefault(kind, [0, None, set()])
                slot[0] += 1
                slot[2].add(y)
                if slot[1] is None or max(r, g, b) > max(slot[1]):
                    slot[1] = (r, g, b)
            # 診斷顏色：排除底色深灰（色差小、亮度約 65）
            # 與紅框 overlay 黃/青（紅與紅▶同色無法排除，
            # 校準時診斷會多一條橫貫 x 的紅色）
            hi = max(r, g, b)
            if hi - min(r, g, b) <= 20 and 30 <= hi <= 95:
                continue
            if (r > 200 and g > 200 and b < 80) or \
                    (r < 80 and g > 200 and b > 200):
                continue
            slot = colors.setdefault((r, g, b), [0, x, x])
            slot[0] += 1
            slot[1] = min(slot[1], x)
            slot[2] = max(slot[2], x)
    major = sorted(
        ((rgb, slot) for rgb, slot in colors.items() if slot[0] >= 2),
        key=lambda item: -item[1][0])[:4]
    diag = " ".join(
        f"RGB{rgb}(x={slot[1]}-{slot[2]})" for rgb, slot in major
    ) or "無"
    best = None
    for state in ("攻擊中", "鎖定中"):
        slot = counts.get(state)
        if slot and slot[0] >= 3 and len(slot[2]) >= 2 and \
                (best is None or slot[0] > counts[best][0]):
            best = state
    if best is None:
        return None, None, diag
    return best, counts[best][1], diag

_last_pixel_count = None  # 上輪像素非空列數，收集集齊提早結束用


def _set_last_pixel_count(pixel_rows):
    global _last_pixel_count
    if pixel_rows:
        _last_pixel_count = sum(
            1 for p in pixel_rows if p["state"] != "空列") or None


def _scan_pixel_rows(hwnd, width, height):
    """像素掃描清單每一列：first_row_y 起、row_height 間隔、
    至視窗高，逐列分類文字狀態與 ▶ 三角形顏色。

    回傳 [{index, client_y, state, rgb, triangle, triangle_rgb,
    triangle_diag}]（state 為存活/死亡/不在畫面/空列，
    triangle 為攻擊中/鎖定中/None，triangle_diag 為名字旁
    鎖定 ▶ 窄區非底色主要色與 x 範圍診斷字串）；
    DC 取得失敗或例外回傳 []，
    呼叫端對齊失敗不點。
    """
    if not hwnd or gdi32 is None or row_height <= 0:
        return []
    hdc = None
    try:
        hdc = user32.GetDC(hwnd)
        if not hdc:
            return []
        rows = []
        index = 0
        empty_streak = 0
        while True:
            client_y = first_row_y + index * row_height
            if client_y >= height:
                break
            state, rgb = _pixel_row_state(hdc, client_y, width, height)
            # 清單列連續排列：連續 2 空列後面不會再有人，
            # 提早停，不掃滿 14 列（GetPixel 是延遲主因）
            empty_streak = empty_streak + 1 if state == "空列" else 0
            triangle, triangle_rgb, triangle_diag = \
                (None, None, None) if state == "空列" \
                else _pixel_triangle_state(hdc, client_y, width, height)
            rows.append({"index": index, "client_y": client_y,
                         "state": state, "rgb": rgb,
                         "triangle": triangle,
                         "triangle_rgb": triangle_rgb,
                         "triangle_diag": triangle_diag})
            index += 1
            if empty_streak >= 2:
                break
        return rows
    except Exception:
        logging.exception("_scan_pixel_rows")
        return []
    finally:
        if hdc:
            try:
                user32.ReleaseDC(hwnd, hdc)
            except Exception:
                logging.exception("ReleaseDC")


def _align_collected_rows(collected_rows, pixel_rows):
    """記憶體收集列依狀態、▶標記與順序對齊到畫面實際列號。

    收集可能漏列（漏最上面暗青綠列、或漏最後一列），收集
    列號不能直接當畫面列號。對齊順序：狀態+▶標記一致的
    唯一對齊（▶錨定，僅在收集列確有 is_targeted 時啟用，
    避免記憶體漏抓▶時把無標記者硬錨到非▶列）> 純狀態
    唯一對齊 > 頭部/尾端推測（診斷標明）> 寬鬆對齊
    （不在畫面可對空列，清單剛重繪離屏列未畫出時）。
    完全對不上回傳 (None, 原因)，呼叫端不點。
    回傳 (實際列號 list 或 None, 說明)。
    """
    n, m = len(collected_rows), len(pixel_rows)
    collected_states = [r["memory_state"] for r in collected_rows]
    pixel_states = [p["state"] for p in pixel_rows]
    any_targeted = any(r.get("is_targeted") for r in collected_rows)

    def solve(matches):
        ways = [[0] * (m + 1) for _ in range(n + 1)]
        ways[0] = [1] * (m + 1)
        for i in range(1, n + 1):
            for j in range(1, m + 1):
                total = ways[i][j - 1]
                if matches(collected_rows[i - 1], pixel_rows[j - 1]):
                    total += ways[i - 1][j - 1]
                ways[i][j] = min(2, total)
        if ways[n][m] != 1:
            return None, ways[n][m]
        mapping = [None] * n
        i, j = n, m
        while i > 0:
            if ways[i][j - 1] == 1 and not (
                    matches(collected_rows[i - 1], pixel_rows[j - 1])
                    and ways[i - 1][j - 1] == 1):
                j -= 1
            else:
                mapping[i - 1] = j - 1
                i -= 1
                j -= 1
        return mapping, 1

    def exact_state(c_row, p_row):
        if p_row["state"] in ("空列", "未知"):
            return False
        state = c_row["memory_state"]
        return state == "未知" or state == p_row["state"]

    def exact_with_target(c_row, p_row):
        return (exact_state(c_row, p_row)
                and bool(c_row.get("is_targeted"))
                == bool(p_row.get("triangle")))

    if any_targeted:
        mapping, _ = solve(exact_with_target)
        if mapping is not None:
            return mapping, "唯一對齊（含▶標記錨定）"

    mapping, ways_count = solve(exact_state)
    if mapping is not None:
        return mapping, "唯一對齊"

    def head_align(matches):
        mapping = [None] * n
        j = 0
        for i in range(n):
            while j < m and not matches(collected_rows[i], pixel_rows[j]):
                j += 1
            if j >= m:
                return None
            mapping[i] = j
            j += 1
        return mapping

    def tail_align(matches):
        mapping = [None] * n
        j = m - 1
        for i in range(n - 1, -1, -1):
            while j >= 0 and not matches(collected_rows[i], pixel_rows[j]):
                j -= 1
            if j < 0:
                return None
            mapping[i] = j
            j -= 1
        return mapping

    # 單人收集、收集名無▶而首個非空像素列有▶，代表▶
    # 那列是別人，推測在後面存活列。收集名帶▶時上方
    # exact_with_target 已錨定▶列，不走這裡。
    if n == 1 and not any_targeted:
        nonempty = [i for i, p in enumerate(pixel_rows)
                    if p["state"] != "空列"]
        if len(nonempty) >= 2 and pixel_rows[nonempty[0]]["triangle"]:
            row = collected_rows[0]
            for j in nonempty[1:]:
                pixel = pixel_rows[j]
                if not exact_state(row, pixel):
                    continue
                if row.get("steps") is not None \
                        and pixel["state"] != "存活":
                    continue
                if row.get("steps") is None \
                        and pixel["state"] != "不在畫面":
                    continue
                return [j], (f"▶位置推測對齊（收集名無▶、"
                             f"列{nonempty[0] + 1}有▶是別人，"
                             f"推測在列{j + 1}）")

    if ways_count > 1:
        mapping = (head_align(exact_with_target) if any_targeted
                   else None) or head_align(exact_state)
        if mapping is not None:
            return mapping, "頭部對齊推測（漏收假設在收集列之後）"
        mapping = (tail_align(exact_with_target) if any_targeted
                   else None) or tail_align(exact_state)
        if mapping is not None:
            return mapping, "尾端對齊推測（漏收假設在收集列之前）"

    def relaxed(c_row, p_row):
        if c_row["memory_state"] == "不在畫面":
            return p_row["state"] in ("不在畫面", "死亡", "空列")
        return p_row["state"] not in ("空列", "未知")

    mapping, ways_count = solve(relaxed)
    if mapping is not None:
        return mapping, "唯一對齊（寬鬆模式：允許離屏對空列）"
    mapping = head_align(relaxed) or tail_align(relaxed)
    if mapping is not None:
        return mapping, "推測對齊（寬鬆模式：允許離屏對空列）"
    # B 極簡：對齊不罷工。依收集順序對到非空像素列，
    # 漏收下一輪補；像素全空才回傳 None 交呼叫端不點擊
    nonempty = [i for i, p in enumerate(pixel_rows)
                if p["state"] != "空列"]
    if nonempty:
        mapping = [nonempty[min(i, len(nonempty) - 1)]
                   for i in range(n)]
        return mapping, "順序對齊推測（漏收下一輪補）"
    return None, (f"收集 {n} 列狀態 {collected_states} 與像素列 "
                  f"{pixel_states} 對不上")


def _apply_pixel_state(entry):
    """像素判定與記憶體投票衝突時以像素為準（畫面實際顏色）：
    像素判存活才可點、判死亡/不在畫面跳過；像素未知或
    未驗證退回記憶體投票的 alive。rank 依最終 alive 重算。
    """
    pixel_state = entry.get("pixel_state")
    if pixel_state in ("存活", "死亡", "不在畫面"):
        entry["alive"] = pixel_state == "存活"
    entry["rank"] = entry.get("rank_all") if entry["alive"] else None


def _choose_and_click(rows, manual, diag=None):
    """依優先順序從 rows 選存活目標點擊（含黏住/冷卻/保底）。

    rows 每列需含 pid/alive/rank/cx/cy（螢幕座標，實體點擊用；
    由 client 座標換算，first_row_y/row_height 校準欄位保留）
    與 hwnd/client_x/client_y（背景點擊備用，目前不用）。
    manual=True（手動 F4）
    不套黏住與冷卻，立刻點最高順位；自動巡檢套用黏住上次
    目標與同一目標冷卻。▶三角形顏色優先於黏住/冷卻：
    紅▶攻擊中且存活、在優先清單時不重複雙擊（防取消
    攻擊），除非最高順位比▶順位高 >= STICKY_SWITCH_RANK_GAP
    名才切換（勾「最高優先立刻切換」時高 1 名就切換）；
    白▶鎖定中（僅選取未攻擊）補雙擊開始攻擊；
    ▶目標死亡/不在畫面時繞過黏住與冷卻，立即切換下一
    順位存活目標。
    回傳 True 表示已點擊或已鎖定不需重點。
    """
    global _last_clicked_pid, _last_click_time
    matched = [r for r in rows if r["alive"] and r["rank"] is not None]
    if diag is not None:
        diag["matched"] = [(r["rank"] + 1, r["pid"]) for r in
                           sorted(matched, key=lambda r: r["rank"])]
    # ▶列以像素三角形顏色為準（紅攻擊中/白鎖定中），
    # 掃不到三角形時退回記憶體 is_targeted 標記
    targeted = next((r for r in rows if r.get("triangle_state")), None) \
        or next((r for r in rows if r.get("is_targeted")), None)
    # ▶目標已死亡/不在畫面（alive=False）：立即切換，繞過黏住/冷卻
    targeted_dead = targeted is not None and not targeted["alive"]
    if matched:
        matched.sort(key=lambda r: r["rank"])
        best = matched[0]
        # ▶存活目標且在優先清單、最高順位未高出切換門檻：
        # 紅▶攻擊中不重複雙擊；白▶鎖定中補雙擊開始攻擊。
        # 勾最高優先時門檻=1名，且繞過黏住/冷卻立刻切換。
        switch_gap = 1 if always_top_priority else STICKY_SWITCH_RANK_GAP
        force_click = False
        click_reason = "已實體雙擊清單列（滑鼠停在列上不復位）"
        if (targeted is not None and targeted["alive"]
                and targeted.get("rank") is not None
                and best["rank"] <= targeted["rank"] - switch_gap):
            chosen = best
            force_click = True
            click_reason = f"更高順位{best['pid']}，雙擊切換離開紅▶{targeted['pid']}"
        elif (targeted is not None and targeted["alive"]
                and targeted.get("rank") is not None
                and best["rank"] > targeted["rank"] - switch_gap):
            if targeted.get("triangle_state") == "鎖定中":
                chosen = targeted
                force_click = True
                click_reason = "白▶鎖定中未攻擊，補雙擊開始攻擊"
            else:
                _last_clicked_pid = targeted["pid"]
                if diag is not None:
                    gap = targeted["rank"] - best["rank"]
                    diag.update(
                        chosen=targeted["pid"], clicked=False,
                        reason=(f"紅▶攻擊中且已是最高順位，不重複雙擊"
                                f"（最高優先立刻切換模式）"
                                if always_top_priority else
                                f"紅▶攻擊中存活目標，不重複雙擊"
                                f"（最高順位{best['pid']}僅高{gap}名，"
                                f"未達{STICKY_SWITCH_RANK_GAP}名切換門檻）"))
                return True
        else:
            chosen = best
        now = time.monotonic()
        elapsed = now - _last_click_time
        if not manual and not targeted_dead and not force_click \
                and _last_clicked_pid:
            last_norm = normalize_id(_last_clicked_pid)
            sticky = next(
                (r for r in matched if normalize_id(r["pid"]) == last_norm),
                None,
            )
            if sticky is not None and elapsed < STICKY_TARGET_S:
                # 例外：最高優先模式有更高順位立刻切換；否則最高順位
                # 明顯更高且已黏住一段時間，才允許提前切換
                if not (
                    (always_top_priority and best["rank"] < sticky["rank"])
                    or (best["rank"] <= sticky["rank"] - STICKY_SWITCH_RANK_GAP
                        and elapsed > STICKY_SWITCH_AFTER_S)
                ):
                    chosen = sticky
            # 同一目標冷卻：剛點過就先不重點，視為已鎖定等下一輪
            if (
                normalize_id(chosen["pid"]) == last_norm
                and elapsed < SAME_TARGET_COOLDOWN_S
            ):
                if diag is not None:
                    diag.update(chosen=chosen["pid"], clicked=False,
                                reason=f"同一目標冷卻中（{elapsed:.2f}s < "
                                       f"{SAME_TARGET_COOLDOWN_S}s），本次不重點")
                return True
        if diag is not None:
            diag.update(chosen=chosen["pid"], clicked=True,
                        click_xy=(chosen["cx"], chosen["cy"]),
                        reason=click_reason)
        physical_double_click_restore(chosen["cx"], chosen["cy"])
        _last_clicked_pid = chosen["pid"]
        _last_click_time = time.monotonic()
        return True
    if fallback_first_alive:
        alives = [r for r in rows if r["alive"] and r["pid"]
                  and r.get("actual_index") is not None]
        if alives and alives[0].get("triangle_state") == "攻擊中":
            if diag is not None:
                diag.update(chosen=alives[0]["pid"], clicked=False,
                            reason="紅▶攻擊中存活目標，不重複雙擊")
            return True
        if alives:
            if diag is not None:
                diag.update(chosen=alives[0]["pid"], clicked=True,
                            click_xy=(alives[0]["cx"], alives[0]["cy"]),
                            reason="無優先配對，保底點第一個存活列")
            physical_double_click_restore(alives[0]["cx"], alives[0]["cy"])
            _last_clicked_pid = alives[0]["pid"]
            _last_click_time = time.monotonic()
            return True
    if diag is not None and "reason" not in diag:
        diag.update(chosen=None, clicked=False,
                    reason="無配對：收集清單中沒有優先清單的存活目標"
                           + ("，且保底無存活列" if fallback_first_alive
                              else "，且保底未勾選"))
    return False


def scan_and_focus_best_target(manual=False, source=None):
    """執行一次集火（B 極簡版）。

    記憶體收集固定 0.08 秒，像素掃列定生死/列號/紅白▶；
    抓到優先存活直接雙擊，漏收照常點。
    """
    source = source or ("手動熱鍵" if manual else "自動巡檢")
    diag = {"matched": [], "chosen": None, "clicked": False}
    lines = [f"集火觸發：{source}（manual={manual}）"
             f"熱鍵設定 集={key_name(settings.get('focus', 0))}"
             f"(VK 0x{settings.get('focus', 0):02X}) "
             f"優先清單 {len(priority_targets)} 人 保底={fallback_first_alive} "
             f"巡檢模式={auto_loop_mode} 切換模式="
             f"{'最高優先立刻切換' if always_top_priority else f'高{STICKY_SWITCH_RANK_GAP}名才切換'}"]

    started = time.monotonic()

    def finish(result, reason=None):
        if reason:
            lines.append(f"結果：{reason}")
        lines.append(f"本輪耗時：{time.monotonic() - started:.3f}秒")
        _record_focus_diag("\n".join(lines))
        return result

    if not priority_targets and not fallback_first_alive:
        return finish(False, "未點擊：優先清單是空的且保底未勾選"
                             "（請在「優」加入 ID 並按儲存設定）")
    try:
        # 自動開清單：夥伴視窗不存在先 Shift+右鍵叫出，等 80ms
        if not find_list_window():
            shift_right_click()
            time.sleep(0.08)
            reopened = find_list_window(force=True)
            lines.append(
                f"自動開清單：Shift+右鍵叫出，"
                f"{'成功' if reopened else '仍不存在'}")
            if not reopened:
                return finish(False, "未點擊：自動叫出清單後夥伴鎖定"
                                     "視窗仍不存在")
        # 像素掃列每輪只做一次（收集後對齊用）；收集目標
        # 用上輪像素人數快取，集齊提早結束。舊版收集前後
        # 各掃一次 14 列，GetPixel 上萬點是 2 秒間隔主因
        pre_hwnd = find_list_window()
        collected, meta = collect_partner_rows(
            duration=0.08, expected_count=_last_pixel_count,
            hwnd=pre_hwnd)
        hwnd = meta.get("hwnd")
        lines.append(
            f"夥伴視窗 hwnd={hwnd!r} 矩形(client)={meta.get('rect')} "
            f"PID={meta.get('pid')} 緩衝區="
            f"{[hex(c) for c in meta.get('candidates') or []]} "
            f"輪詢={meta.get('polls')} 解析={meta.get('parsed')} "
             f"收集={meta.get('collect_seconds')}秒 "
             f"像素人數={meta.get('expected_count')} "
             f"排序={meta.get('order_method')}")
        if meta.get("error"):
            return finish(False, f"未點擊：{meta['error']}")
        if not hwnd or not meta.get("rect"):
            return finish(False, "未點擊：夥伴鎖定視窗不存在或矩形讀不到"
                                 "（請先叫出清單）")
        if not collected:
            return finish(False, "未點擊：收集到 0 人"
                                 "（清單未開/裡面沒人帶步數/緩衝區定位失敗）")
        left, top, width, height = meta["rect"]
        rank_by_norm = {}
        for idx, target in enumerate(priority_targets):
            norm = normalize_id(target)
            if norm and norm not in rank_by_norm:
                rank_by_norm[norm] = idx
        rows = []
        for row in collected:
            # 記憶體投票只有判存活才可點；未知（比例中間地帶）
            # 不點，寧可不點也不點死人。rank_all 不看狀態，
            # 供像素掃列翻案（記憶體判死亡/未知但畫面亮白）。
            # client_y 先用收集列號暫定，像素對齊後改實際列號。
            alive = (row["steps"] is not None
                     and row["state"] == "存活")
            client_y = first_row_y + row["index"] * row_height
            rank_all, tolerant_match = _priority_rank_for_name(
                row["name"], rank_by_norm)
            rows.append({
                "pid": row["name"], "alive": alive,
                "tolerant_match": tolerant_match,
                # rank 先依記憶體狀態填，對齊失敗診斷也顯示順位；
                # 對齊後 _apply_pixel_state 依像素狀態重算
                "rank": rank_all if alive else None,
                "rank_all": rank_all,
                "index": row["index"], "actual_index": None,
                "steps": row["steps"],
                "memory_state": row["state"],
                "alive_hits": row.get("alive_hits", 0),
                "death_hits": row.get("death_hits", 0),
                "pixel_state": "未驗證", "pixel_rgb": None,
                "triangle_state": None, "triangle_rgb": None,
                "triangle_diag": None,
                "is_targeted": bool(row.get("is_targeted")),
                "hwnd": hwnd, "client_x": CLICK_X_OFFSET,
                "client_y": client_y,
                "cx": left + CLICK_X_OFFSET, "cy": top + client_y,
            })
        # 像素掃列對齊（純像素顏色，非 OCR）：掃清單每一列
        # 文字顏色與▶三角形顏色，收集列依狀態順序對齊到
        # 實際列號（漏收上面幾列也不點錯列）；對齊失敗不點。
        lines.append(f"收集到 {len(collected)} 人：")
        pixel_rows = _scan_pixel_rows(hwnd, width, height)
        _set_last_pixel_count(pixel_rows)
        if not pixel_rows or all(p["state"] == "空列" for p in pixel_rows):
            # 像素掃不到就用收集順序列號照常點（B 極簡不罷工）
            pixel_rows = [{"index": i, "client_y": first_row_y + i * row_height,
                           "state": "存活", "rgb": None, "triangle": None,
                           "triangle_rgb": None, "triangle_diag": None}
                          for i in range(len(rows))]
        lines.append("像素列：" + " ".join(
            f"{p['index'] + 1}{p['state']}"
            + (f"▶{p['triangle']}" if p["triangle"] else "")
            for p in pixel_rows) or "像素列：掃描失敗")
        mapping, align_note = _align_collected_rows(rows, pixel_rows)
        lines.append(f"列對齊：{align_note}"
                     + (f" 收集列->實際列 "
                        f"{[m + 1 for m in mapping]}"
                        if mapping is not None else ""))
        if mapping is not None:
            for entry, actual in zip(rows, mapping):
                pixel = pixel_rows[actual]
                entry["actual_index"] = actual
                entry["client_y"] = pixel["client_y"]
                entry["cy"] = top + pixel["client_y"]
                entry["pixel_state"] = pixel["state"]
                entry["pixel_rgb"] = pixel["rgb"]
                entry["triangle_state"] = pixel["triangle"]
                entry["triangle_rgb"] = pixel["triangle_rgb"]
                entry["triangle_diag"] = pixel.get("triangle_diag")
                if pixel["triangle"]:
                    entry["is_targeted"] = True
                _apply_pixel_state(entry)
        for entry in rows:
            step = (f"{entry['steps']}步"
                    if entry["steps"] is not None else "無步數")
            pixel_rgb = entry.get("pixel_rgb")
            pixel_text = entry["pixel_state"] + (
                f" RGB{pixel_rgb}" if pixel_rgb else "")
            triangle_text = (
                f" ▶{entry['triangle_state']}"
                f" RGB{entry['triangle_rgb']}"
                if entry["triangle_state"] else "")
            triangle_text += \
                f" 三角:{entry.get('triangle_diag') or '無'}"
            actual = entry["actual_index"]
            lines.append(
                f"  列{actual + 1 if actual is not None else '?'}"
                f"(收集{entry['index'] + 1}): "
                f"{'▶' if entry['is_targeted'] else ''}{entry['pid']} ({step}) "
                f"[{entry['memory_state']}] 取樣存活{entry['alive_hits']}"
                f"/死亡{entry['death_hits']} 像素={pixel_text}"
                f"{triangle_text} 優先順位="
                f"{entry['rank_all'] + 1 if entry['rank_all'] is not None else '無'}"
                f"{'（容錯配對）' if entry.get('tolerant_match') else ''} "
                f"點擊Y(client)={entry['client_y']}")
        lines.append(f"轉換序列：{' -> '.join(meta.get('transitions') or [])}")
        if mapping is None:
            # 對齊失敗用收集順序照常點（B 極簡不罷工）
            for entry in rows:
                entry["actual_index"] = entry["index"]
        result = _choose_and_click(rows, manual, diag=diag)
        lines.append(f"優先配對（順位,名字）：{diag.get('matched')}")
        lines.append(f"選擇目標：{diag.get('chosen')} "
                     f"點擊座標(螢幕)：{diag.get('click_xy')} "
                     f"是否點擊：{diag.get('clicked')}")
        return finish(result, diag.get("reason") or
                      ("已點擊" if result else "未點擊：無配對"))
    except Exception as exc:
        logging.exception("scan_and_focus_best_target")
        return finish(False, f"未點擊：例外 {type(exc).__name__}: {exc}"
                             "（詳見 error.log）")

def center_window(window, width, height, y_ratio=0.5):
    """把視窗置中顯示並確保不超出螢幕範圍。"""
    screen_w = window.winfo_screenwidth()
    screen_h = window.winfo_screenheight()
    width = min(width, screen_w)
    height = min(height, screen_h)
    x = max(0, (screen_w - width) // 2)
    y = max(0, min(int(screen_h * y_ratio) - height // 2, screen_h - height))
    window.geometry(f"{width}x{height}+{x}+{y}")


# ---------- 優先敵人清單設定視窗（含診斷 + 預設敵人ID面板）----------
LIST_WIN_W = 430          # 左側設定區寬度（加寬避免高解析度/大字體時右邊被切掉）
LIST_WIN_H = 704          # 視窗高度（含底部三個勾選框）
PRESET_PANEL_W = 260      # 右側預設敵人ID面板寬度


class TargetListWindow(tk.Toplevel):
    def __init__(self, master):
        super().__init__(master)
        # 備份開啟視窗前的狀態：若未按儲存就按 X 關閉，
        # _on_cancel 會還原，避免未儲存的改動生效。
        self._backup_state = (
            list(priority_targets), auto_loop_mode, fallback_first_alive,
            always_top_priority, first_row_y, row_height,
        )
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        set_window_icon(self)
        self.title("優先集火清單設定（最多 60 人）")
        center_window(self, LIST_WIN_W, LIST_WIN_H)
        self.resizable(True, True)
        self.minsize(LIST_WIN_W, 600)
        self.attributes("-topmost", True)
        self.configure(bg="#202028")
        self.preset_open = False
        self._overlay = None        # 紅框校準 overlay 視窗
        self._overlay_after = None  # overlay 跟隨排程 id
        self._overlay_key = None    # 上次繪製的 (矩形, 首列Y, 列高)

        # 左側設定區：寬度固定，高度跟隨視窗（右側面板展開時不被擠壓）
        left = tk.Frame(self, bg="#202028", width=LIST_WIN_W)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        left.pack_propagate(False)
        self.left_frame = left

        # ===== 固定底部區（先 pack side=BOTTOM，永遠可見，不被診斷區擠掉）=====
        bottom = tk.Frame(left, bg="#202028")
        bottom.pack(side=tk.BOTTOM, fill=tk.X)

        opt_frame = tk.Frame(bottom, bg="#202028")
        opt_frame.pack(fill=tk.X, padx=14, pady=(4, 2))

        self.loop_var = tk.BooleanVar(value=auto_loop_mode)
        tk.Checkbutton(
            opt_frame, text="集火熱鍵改為【開關持續巡檢】（不勾則按一下點一次）",
            variable=self.loop_var, bg="#202028", fg="#7ee0a3",
            selectcolor="#2b2b36", activebackground="#202028",
            activeforeground="#7ee0a3", font=("Microsoft JhengHei", 8),
            wraplength=LIST_WIN_W - 56, justify="left"
        ).pack(anchor="w", fill=tk.X)

        self.fallback_var = tk.BooleanVar(value=fallback_first_alive)
        tk.Checkbutton(
            opt_frame, text="名單都沒配對到時，改點清單第 1 個亮色活人（保底）",
            variable=self.fallback_var, bg="#202028", fg="#facc15",
            selectcolor="#2b2b36", activebackground="#202028",
            activeforeground="#facc15", font=("Microsoft JhengHei", 8),
            wraplength=LIST_WIN_W - 56, justify="left"
        ).pack(anchor="w", fill=tk.X)

        self.always_top_var = tk.BooleanVar(value=always_top_priority)
        tk.Checkbutton(
            opt_frame, text="最高優先立刻切換（不勾：高5名才切換）",
            variable=self.always_top_var, bg="#202028", fg="#f472b6",
            selectcolor="#2b2b36", activebackground="#202028",
            activeforeground="#f472b6", font=("Microsoft JhengHei", 8),
            wraplength=LIST_WIN_W - 56, justify="left"
        ).pack(anchor="w", fill=tk.X)

        calib_row = tk.Frame(opt_frame, bg="#202028")
        calib_row.pack(fill=tk.X, pady=(4, 0))
        tk.Label(calib_row, text="首列Y：", bg="#202028", fg="#9a9aa8",
                 font=("Microsoft JhengHei", 8)).pack(side=tk.LEFT)
        self.first_row_var = tk.StringVar(value=str(first_row_y))
        tk.Entry(calib_row, textvariable=self.first_row_var, width=4,
                 bg="#2b2b36", fg="#e8e8ec", insertbackground="#ffffff",
                 relief="flat", justify="center").pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(calib_row, text="列高：", bg="#202028", fg="#9a9aa8",
                 font=("Microsoft JhengHei", 8)).pack(side=tk.LEFT)
        self.row_height_var = tk.StringVar(value=str(row_height))
        tk.Entry(calib_row, textvariable=self.row_height_var, width=4,
                 bg="#2b2b36", fg="#e8e8ec", insertbackground="#ffffff",
                 relief="flat", justify="center").pack(side=tk.LEFT)
        tk.Label(calib_row, text="（點列偏移時微調）", bg="#202028", fg="#6b6b78",
                 font=("Microsoft JhengHei", 8)).pack(side=tk.LEFT, padx=(6, 0))

        # 診斷按鈕一列（讀夥伴文字 / 掃夥伴記憶體）
        btn_frame2 = tk.Frame(bottom, bg="#202028")
        btn_frame2.pack(fill=tk.X, padx=14, pady=(0, 4))
        tk.Button(btn_frame2, text="讀夥伴文字", command=self._dump_partner_text,
                  bg="#a78bfa", fg="#111116", relief="flat", padx=6, pady=4,
                  font=("Microsoft JhengHei", 8, "bold")
                  ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        self.scan_mem_btn = tk.Button(
            btn_frame2, text="掃夥伴記憶體", command=self._scan_partner_memory,
            bg="#f472b6", fg="#111116", relief="flat", padx=6, pady=4,
            font=("Microsoft JhengHei", 8, "bold"))
        self.scan_mem_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        self.overlay_btn = tk.Button(
            btn_frame2, text="紅框校準", command=self._toggle_overlay,
            bg="#ef4444", fg="#ffffff", relief="flat", padx=6, pady=4,
            font=("Microsoft JhengHei", 8, "bold"))
        self.overlay_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)

        save_row = tk.Frame(bottom, bg="#202028")
        save_row.pack(fill=tk.X, padx=14, pady=(0, 10))
        self.preset_btn = tk.Button(
            save_row, text="預設敵人ID ▶", command=self._toggle_preset_panel,
            bg="#3b3354", fg="#f472b6", relief="flat", padx=10, pady=6,
            font=("Microsoft JhengHei", 9, "bold"),
            activebackground="#4c416b", activeforeground="#f472b6")
        self.preset_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        tk.Button(
            save_row, text="儲存設定", command=self._save,
            bg="#4ade80", fg="#111116", relief="flat", padx=10, pady=6,
            font=("Microsoft JhengHei", 10, "bold")
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # ===== 上方內容區（清單 + 診斷，高度不足時先縮診斷區）=====
        tk.Label(
            left,
            text="輸入敵人 ID（一行一個，第 1 行 = 第 1 順位，最多 60 人）",
            bg="#202028", fg="#e8e8ec", font=("Microsoft JhengHei", 9, "bold"),
            wraplength=LIST_WIN_W - 28, justify="center"
        ).pack(fill=tk.X, padx=14, pady=(10, 4))

        self.text = tk.Text(
            left, width=36, height=11, bg="#2b2b36", fg="#ffffff",
            insertbackground="#ffffff", font=("Microsoft JhengHei", 10),
            relief="flat", padx=8, pady=6
        )
        self.text.pack(fill=tk.BOTH, expand=True, padx=14, pady=4)
        self.text.insert("1.0", "\n".join(priority_targets))

        tk.Label(
            left, text="集火診斷（最近 20 次）／掃描結果（可複製）：",
            bg="#202028", fg="#9a9aa8", font=("Microsoft JhengHei", 8),
            wraplength=LIST_WIN_W - 28, justify="left"
        ).pack(anchor="w", fill=tk.X, padx=14, pady=(4, 2))

        diag_wrap = tk.Frame(left, bg="#202028")
        diag_wrap.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 8))
        diag_scroll = tk.Scrollbar(diag_wrap, orient=tk.VERTICAL)
        diag_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.diag_box = tk.Text(
            diag_wrap, width=38, height=4, bg="#181820", fg="#cbd5e1",
            font=("Consolas", 8), relief="flat", padx=6, pady=4,
            wrap="none", yscrollcommand=diag_scroll.set
        )
        self.diag_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        diag_scroll.config(command=self.diag_box.yview)
        self.diag_box.bind("<Key>", self._diag_readonly_key)
        self._write_diag(_focus_diag_snapshot())

        self._build_preset_panel()

    # ----- 右側預設敵人ID面板 -----
    def _build_preset_panel(self):
        panel = tk.Frame(self, bg="#181820", width=PRESET_PANEL_W, height=LIST_WIN_H)
        panel.pack_propagate(False)
        self.preset_panel = panel

        tk.Label(
            panel, text="預設敵人ID（點兩下加入優先清單）",
            bg="#181820", fg="#f472b6", font=("Microsoft JhengHei", 9, "bold"),
            wraplength=PRESET_PANEL_W - 20, justify="left"
        ).pack(fill=tk.X, pady=(10, 4), padx=10, anchor="w")

        list_wrap = tk.Frame(panel, bg="#181820")
        list_wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)

        scrollbar = tk.Scrollbar(list_wrap, orient=tk.VERTICAL)
        self.preset_listbox = tk.Listbox(
            list_wrap, bg="#2b2b36", fg="#ffffff",
            selectbackground="#3b3354", selectforeground="#ffffff",
            font=("Microsoft JhengHei", 10), relief="flat",
            highlightthickness=0, activestyle="none",
            yscrollcommand=scrollbar.set
        )
        scrollbar.config(command=self.preset_listbox.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.preset_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        for name in preset_targets:
            self.preset_listbox.insert(tk.END, name)
        self.preset_listbox.bind("<Double-Button-1>", self._on_preset_double_click)

        tk.Label(
            panel, text="新增預設 ID：",
            bg="#181820", fg="#9a9aa8", font=("Microsoft JhengHei", 8)
        ).pack(padx=10, pady=(6, 2), anchor="w")

        self.preset_entry = tk.Entry(
            panel, bg="#2b2b36", fg="#ffffff", insertbackground="#ffffff",
            font=("Microsoft JhengHei", 10), relief="flat"
        )
        self.preset_entry.pack(fill=tk.X, padx=10, pady=2, ipady=3)
        self.preset_entry.bind("<Return>", lambda _e: self._add_preset())

        preset_btn_row = tk.Frame(panel, bg="#181820")
        preset_btn_row.pack(fill=tk.X, padx=10, pady=(4, 10))

        tk.Button(
            preset_btn_row, text="新增", command=self._add_preset,
            bg="#4ade80", fg="#111116", relief="flat", padx=10, pady=4,
            font=("Microsoft JhengHei", 8, "bold")
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            preset_btn_row, text="刪除選取", command=self._delete_preset,
            bg="#333340", fg="#f87171", relief="flat", padx=10, pady=4,
            font=("Microsoft JhengHei", 8, "bold")
        ).pack(side=tk.LEFT)

    def _toggle_preset_panel(self):
        # 保留使用者目前的視窗高度與位置，只增減右側面板寬度
        self.update_idletasks()
        cur_w = max(self.winfo_width(), LIST_WIN_W)
        cur_h = max(self.winfo_height(), LIST_WIN_H)
        x, y = self.winfo_x(), self.winfo_y()
        if self.preset_open:
            self.preset_panel.pack_forget()
            new_w = max(cur_w - PRESET_PANEL_W, LIST_WIN_W)
            self.preset_btn.config(text="預設敵人ID ▶")
            self.preset_open = False
        else:
            self.preset_panel.pack(side=tk.LEFT, fill=tk.Y)
            new_w = cur_w + PRESET_PANEL_W
            self.preset_btn.config(text="預設敵人ID ◀ 收起")
            self.preset_open = True
        # 確保展開後不超出螢幕右邊/下邊
        x = max(0, min(x, self.winfo_screenwidth() - new_w))
        y = max(0, min(y, self.winfo_screenheight() - cur_h))
        self.geometry(f"{new_w}x{cur_h}+{x}+{y}")

    def _on_preset_double_click(self, _event):
        sel = self.preset_listbox.curselection()
        if not sel:
            return
        name = preset_targets[sel[0]]
        current = [line.strip() for line in self.text.get("1.0", tk.END).splitlines() if line.strip()]
        if _dedupe_key(name) in {_dedupe_key(line) for line in current}:
            self._write_diag(f"「{name}」已在優先清單中，不重複加入。")
            return
        if len(current) >= MAX_TARGETS:
            self._write_diag(f"優先清單已滿 {MAX_TARGETS} 人，無法再加入「{name}」。")
            return
        content = self.text.get("1.0", tk.END)
        if content.strip() and not content.endswith("\n"):
            self.text.insert(tk.END, "\n")
        self.text.insert(tk.END, name + "\n")
        self.text.see(tk.END)
        self._write_diag(f"已加入優先清單（第 {len(current) + 1} 順位）：{name}\n記得按「儲存設定」才會生效。")

    def _add_preset(self):
        name = self.preset_entry.get().strip()
        if not name:
            return
        if _dedupe_key(name) in {_dedupe_key(p) for p in preset_targets}:
            self._write_diag(f"預設清單已有「{name}」，不重複新增。")
            return
        preset_targets.append(name)
        self.preset_listbox.insert(tk.END, name)
        self.preset_listbox.see(tk.END)
        self.preset_entry.delete(0, tk.END)
        save_settings()
        self._write_diag(f"已新增預設 ID：{name}")

    def _delete_preset(self):
        sel = self.preset_listbox.curselection()
        if not sel:
            self._write_diag("請先在右邊框框選取要刪除的預設 ID。")
            return
        idx = sel[0]
        name = preset_targets.pop(idx)
        self.preset_listbox.delete(idx)
        save_settings()
        self._write_diag(f"已刪除預設 ID：{name}")

    def _apply_inputs_to_memory(self):
        global priority_targets, auto_loop_mode, fallback_first_alive
        global always_top_priority, first_row_y, row_height
        lines = self.text.get("1.0", tk.END).splitlines()
        cleaned = []
        seen = set()
        for line in lines:
            name = line.strip()
            if name and _dedupe_key(name) not in seen:
                cleaned.append(name)
                seen.add(_dedupe_key(name))
            if len(cleaned) >= MAX_TARGETS:
                break
        priority_targets = cleaned
        auto_loop_mode = bool(self.loop_var.get())
        fallback_first_alive = bool(self.fallback_var.get())
        always_top_priority = bool(self.always_top_var.get())
        try:
            first_row_y = max(0, min(80, int(self.first_row_var.get())))
        except (ValueError, AttributeError):
            first_row_y = FIRST_ROW_Y
        try:
            row_height = max(8, min(40, int(self.row_height_var.get())))
        except (ValueError, AttributeError):
            row_height = ROW_HEIGHT

    def _diag_readonly_key(self, event):
        if event.state & 0x4 and event.keysym.lower() in ("c", "a"):
            return None  # Ctrl+C 複製 / Ctrl+A 全選
        return "break"

    def _write_diag(self, msg):
        self.diag_box.delete("1.0", tk.END)
        self.diag_box.insert("1.0", msg)
        self.diag_box.see("1.0")

    # ----- 紅框校準 overlay（開發用：截圖對照點擊座標）-----
    def _toggle_overlay(self):
        if self._overlay is not None:
            self._close_overlay()
            return
        transparent = "#010203"  # 幾乎不會出現在清單上的顏色，作透明色
        overlay = tk.Toplevel(self)
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        try:
            overlay.attributes("-transparentcolor", transparent)
        except tk.TclError:
            pass  # 非 Windows 時退化為不透明小窗，仍可校準
        overlay.configure(bg=transparent)
        canvas = tk.Canvas(overlay, bg=transparent, highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)
        overlay.withdraw()  # 找到夥伴清單前先不顯示
        self._overlay = overlay
        self._overlay_canvas = canvas
        self._overlay_key = None
        # 滑鼠穿透：WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        try:
            overlay.update_idletasks()
            hwnd = overlay.winfo_id()
            parent = user32.GetParent(hwnd)
            target = parent if parent else hwnd
            GWL_EXSTYLE = -20
            style = user32.GetWindowLongPtrW(target, GWL_EXSTYLE)
            user32.SetWindowLongPtrW(
                target, GWL_EXSTYLE,
                style | 0x00080000 | 0x00000020 | 0x08000000)
        except Exception:
            logging.exception("overlay click-through")
        try:
            self.overlay_btn.config(text="關閉紅框", bg="#7f1d1d")
        except tk.TclError:
            pass
        self._overlay_tick()

    def _close_overlay(self):
        if self._overlay_after is not None:
            try:
                self.after_cancel(self._overlay_after)
            except (tk.TclError, ValueError):
                pass
            self._overlay_after = None
        if self._overlay is not None:
            try:
                self._overlay.destroy()
            except tk.TclError:
                pass
            self._overlay = None
        self._overlay_key = None
        try:
            self.overlay_btn.config(text="紅框校準", bg="#ef4444")
        except (tk.TclError, AttributeError):
            pass

    def _overlay_calib(self):
        """讀校準欄位即時預覽（未儲存也生效於紅框），解析失敗用全域值。"""
        try:
            first = max(0, min(80, int(self.first_row_var.get())))
        except (ValueError, tk.TclError):
            first = first_row_y
        try:
            height = max(8, min(40, int(self.row_height_var.get())))
        except (ValueError, tk.TclError):
            height = row_height
        return first, height

    def _overlay_tick(self):
        """每 100ms 跟隨夥伴清單位置重畫紅框（矩形/校準沒變不重畫）。"""
        self._overlay_after = None
        overlay = self._overlay
        if overlay is None:
            return
        try:
            if not self.winfo_exists() or not overlay.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            hwnd = find_list_window()
            if not hwnd:
                overlay.withdraw()
                self._overlay_key = None
            else:
                left, top, width, height = _client_rect_screen(hwnd)
                first, row_h = self._overlay_calib()
                key = (left, top, width, height, first, row_h)
                if key != self._overlay_key:
                    self._overlay_key = key
                    overlay.geometry(f"{width}x{height}+{left}+{top}")
                    overlay.deiconify()
                    overlay.lift()
                    canvas = self._overlay_canvas
                    canvas.delete("all")
                    # 視窗範圍紅框
                    canvas.create_rectangle(
                        1, 1, width - 2, height - 2,
                        outline="#ff0000", width=2)
                    # 點擊 x 直線
                    canvas.create_line(
                        CLICK_X_OFFSET, 0, CLICK_X_OFFSET, height,
                        fill="#00e5ff", dash=(4, 3))
                    # 每列點擊 Y 橫線 + 列號 + 點擊點
                    for i in range(MAX_TARGETS):
                        y = first + i * row_h
                        if y >= height - 2:
                            break
                        canvas.create_line(
                            0, y, width, y, fill="#ff0000", width=1)
                        canvas.create_text(
                            3, y, text=str(i + 1), anchor="w",
                            fill="#ffff00", font=("Arial", 8, "bold"))
                        canvas.create_oval(
                            CLICK_X_OFFSET - 3, y - 3,
                            CLICK_X_OFFSET + 3, y + 3,
                            outline="#00e5ff", width=2)
        except tk.TclError:
            return
        except Exception:
            logging.exception("_overlay_tick")
        self._overlay_after = self.after(100, self._overlay_tick)

    def _dump_partner_text(self):
        hwnd = find_list_window(force=True)
        if not hwnd:
            self._write_diag("未偵測到夥伴鎖定視窗（請先叫出清單再按「讀夥伴文字」）。")
            return
        lines, found_text = dump_window_texts(hwnd)
        head = "可直接讀取！" if found_text else "讀不到文字，是自繪視窗（集火走記憶體收集）"
        self._write_diag(head + "\n" + "\n".join(lines))

    def _scan_partner_memory(self):
        self._scan_result = None
        self.scan_mem_btn.config(state="disabled")
        self._write_diag(
            "盯讀夥伴繪圖緩衝區收集中（唯讀，約 3 秒），"
            "請保持夥伴清單開啟...")

        def worker():
            try:
                pid, elapsed, analysis, error = \
                    watch_partner_draw_buffer()
            except Exception:
                logging.exception("watch_partner_draw_buffer")
                pid, elapsed, analysis, error = \
                    0, 0.0, None, "掃描發生例外，詳見 error.log。"
            if error:
                msg = error
            elif analysis:
                lines = [
                    f"程序 PID {pid}，耗時 {elapsed:.2f} 秒，"
                    f"候選緩衝區 {len(analysis['candidates'])} 個"
                    f"（{', '.join(hex(c) for c in analysis['candidates'])}），"
                    f"輪詢 {analysis['polls']} 次"
                    f"（讀取 {analysis['total_reads']} 次，"
                    f"成功解析 {analysis['parsed']} 次），"
                    f"收集到 {len(analysis['rows'])} 人，"
                    f"排序={analysis.get('order_method')}，"
                    f"{analysis['win_info']}"]
                if not analysis["rows"]:
                    lines.append(
                        "（未收集到任何列，請確認清單開啟且裡面有人）")
                for idx, row in enumerate(analysis["rows"], 1):
                    step_str = (f"({row['steps']}步)"
                                if row["steps"] is not None
                                else "(無步數)")
                    color_str = (f"0x{row['color']:06X}"
                                 if row["color"] is not None else "無")
                    all_colors = " ".join(
                        f"{off:+d}:0x{val:06X}"
                        for off, val in row["colors"])
                    lines.append(
                        f"{idx}. {'▶' if row.get('is_targeted') else ''}"
                        f"{row['name']} {step_str} "
                        f"[{row['state']} 顏色 {color_str} "
                        f"取樣存活{row.get('alive_hits', 0)}"
                        f"/死亡{row.get('death_hits', 0)}]"
                        + (f" 前方顏色 {all_colors}" if all_colors
                           else ""))
                transitions = analysis.get("transitions") or []
                if transitions:
                    shown = transitions[:60]
                    lines.append(
                        "轉換序列（還原順序依據）："
                        + " → ".join(shown)
                        + (f" …（共 {len(transitions)} 次）"
                           if len(transitions) > len(shown) else ""))
                msg = "\n".join(lines)
            else:
                msg = f"程序 PID {pid}，耗時 {elapsed:.2f} 秒，無分析結果"

            self._scan_result = msg

        threading.Thread(target=worker, daemon=True).start()
        self._scan_poll()

    def _scan_poll(self):
        # 主執行緒輪詢背景掃描結果，避免 worker 跨執行緒碰 tkinter
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if getattr(self, "_scan_result", None) is None:
            self.after(100, self._scan_poll)
            return
        msg = self._scan_result
        self._scan_result = None
        try:
            self.scan_mem_btn.config(state="normal")
            self._write_diag(msg)
        except tk.TclError:
            pass

    def _on_cancel(self):
        # 按 X 關閉且未儲存：還原開啟視窗前的狀態
        global priority_targets, auto_loop_mode, fallback_first_alive
        global always_top_priority, first_row_y, row_height
        (priority_targets, auto_loop_mode, fallback_first_alive,
         always_top_priority, first_row_y, row_height) = self._backup_state
        self._close_overlay()
        self.destroy()

    def _save(self):
        self._apply_inputs_to_memory()
        save_settings()
        self._close_overlay()
        self.destroy()  # 直接 destroy 不走 WM_DELETE_WINDOW，不會觸發還原


# ---------- 主程式 UI ----------
UI_W, UI_H = 330, 40
COLORS = {
    "bg": "#202028", "border": "#3a3a46", "pill": "#333340",
    "pill_hover": "#404050", "text": "#e8e8ec", "muted": "#9a9aa8",
    "ok": "#4ade80", "wait": "#facc15", "error": "#f87171", "auto": "#38bdf8"
}
ACCENTS = {
    "alt": "#6cb2f5", "shift": "#7ee0a3", "sequence": "#f5a66c", "focus": "#f472b6",
}


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    points = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r,
        x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
        x1, y1 + r, x1, y1
    ]
    return canvas.create_polygon(points, smooth=True, **kw)


class App:
    def __init__(self, root):
        self.root = root
        self.capture_target = None
        self.pressed = set()
        self.pending = 0
        self.sequence_running = False
        self.focus_pending = False
        self.focus_busy = False
        self._last_patrol_diag = (None, 0.0)  # 巡檢診斷節流，避免洗掉手動紀錄
        self.action_queue = []   # Hook 排入的滑鼠動作（alt/shift），由主佇列執行
        self._rescan_due = 0.0   # 點擊成功後盡快重掃的時間點
        self.auto_focus_active = False  # 啟動巡檢關閉，只能集熱鍵開啟
        self.after_id = None
        self._tick_after_id = None   # 巡檢計時器 id，確保永遠只有一條鏈
        self.hook_handle = None
        self.closing = False
        self.pills = {}
        self._drag = (0, 0)
        self.list_win = None

        # 高解析度螢幕（寬 >= 2200，如 2560x1600）主視窗放大 1.4 倍，
        # 不然 330x40 的小條在 100% 縮放下太小、太難找
        self.scale = 1.4 if root.winfo_screenwidth() >= 2200 else 1.0
        self.ui_w = round(UI_W * self.scale)
        self.ui_h = round(UI_H * self.scale)
        font_size = max(9, round(9 * self.scale))
        self.font = ("Microsoft JhengHei", font_size)
        self.font_bold = ("Microsoft JhengHei", font_size, "bold")

        set_window_icon(root)
        root.title(APP_NAME)
        # 置中偏上顯示，確保不跑到畫面外
        center_window(root, self.ui_w, self.ui_h, y_ratio=0.18)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        root.overrideredirect(True)
        self.canvas = tk.Canvas(
            root, width=self.ui_w, height=self.ui_h,
            bg=COLORS["bg"], highlightthickness=0
        )
        self.canvas.pack()
        self._draw_ui()
        root.bind_all("<KeyPress>", self.capture_key)
        root.protocol("WM_DELETE_WINDOW", self.close)


    def _draw_ui(self):
        c = self.canvas
        s = self.scale

        def X(v):
            return round(v * s)

        rounded_rect(
            c, 1, 1, self.ui_w - 1, self.ui_h - 1, X(10),
            fill=COLORS["bg"], outline=COLORS["border"], tags="drag"
        )
        # 單行：跳 / 清 / 攻 / 集 / 優
        for i, key in enumerate(("alt", "shift", "sequence", "focus")):
            x = 8 + i * 62
            c.create_text(
                X(x + 8), X(20), text=LABELS[key], fill=ACCENTS[key],
                font=self.font_bold, tags="drag"
            )
            pill = rounded_rect(
                c, X(x + 18), X(9), X(x + 56), X(31), X(8),
                fill=COLORS["pill"], outline="", tags=f"pill_{key}"
            )
            text = c.create_text(
                X(x + 37), X(20), text=key_name(settings[key]),
                fill=COLORS["text"], font=self.font_bold, tags=f"pill_{key}"
            )
            self.pills[key] = (pill, text)

        # 「集」右手邊：「優」按鈕（開優先清單設定）
        list_pill = rounded_rect(
            c, X(258), X(9), X(286), X(31), X(8),
            fill="#3b3354", outline="", tags="btn_list"
        )
        c.create_text(
            X(272), X(20), text="優", fill="#f472b6",
            font=self.font_bold, tags="btn_list"
        )
        c.tag_bind("btn_list", "<Button-1>", lambda _e: self.open_target_list())
        c.tag_bind("btn_list", "<Enter>", lambda _e: c.itemconfig(list_pill, fill="#4c416b"))
        c.tag_bind("btn_list", "<Leave>", lambda _e: c.itemconfig(list_pill, fill="#3b3354"))

        for key in LABELS:
            c.tag_bind(f"pill_{key}", "<Button-1>", lambda _e, k=key: self.start_capture(k))
            c.tag_bind(f"pill_{key}", "<Enter>", lambda _e, k=key: self._hover(k, True))
            c.tag_bind(f"pill_{key}", "<Leave>", lambda _e, k=key: self._hover(k, False))

        self.status_dot = c.create_oval(
            X(294), X(16), X(302), X(24), fill=COLORS["ok"], outline=""
        )
        c.create_text(X(316), X(20), text="×", fill=COLORS["muted"], font=self.font, tags="close")
        c.tag_bind("close", "<Button-1>", lambda _e: self.close())
        c.tag_bind("close", "<Enter>", lambda _e: c.itemconfig("close", fill=COLORS["error"]))
        c.tag_bind("close", "<Leave>", lambda _e: c.itemconfig("close", fill=COLORS["muted"]))

        c.tag_bind("drag", "<Button-1>", self._drag_start)
        c.tag_bind("drag", "<B1-Motion>", self._drag_move)

    def _on_focus_diag(self, snapshot):
        # 只由主執行緒 process_queue 呼叫（背景執行緒只寫 pending，
        # 不跨執行緒碰 tkinter，避免 Tcl 崩潰閃退）
        win = self.list_win
        if win is not None:
            try:
                if win.winfo_exists():
                    win._write_diag(snapshot)
            except tk.TclError:
                pass

    def open_target_list(self):
        # 視窗還在就叫回來（包含被最小化或被遊戲蓋住的情況），
        # 已關閉或狀態異常就重新建立，避免點「優」沒反應。
        if self.list_win is not None:
            try:
                if self.list_win.winfo_exists():
                    self.list_win.deiconify()
                    self.list_win.lift()
                    self.list_win.focus_force()
                    return
            except tk.TclError:
                pass
            self.list_win = None
        self.list_win = TargetListWindow(self.root)
        self.list_win.bind(
            "<Destroy>",
            lambda e: setattr(self, "list_win", None)
            if e.widget is self.list_win else None,
        )

    def _drag_start(self, event):
        self._drag = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event):
        self.root.geometry(f"+{event.x_root - self._drag[0]}+{event.y_root - self._drag[1]}")

    def _hover(self, key, entering):
        if self.capture_target == key:
            return
        pill, _ = self.pills[key]
        self.canvas.itemconfig(pill, fill=COLORS["pill_hover"] if entering else COLORS["pill"])

    def _update_status_dot(self):
        if self.capture_target:
            color = COLORS["wait"]
        elif self.auto_focus_active:
            color = COLORS["auto"]
        else:
            color = COLORS["ok"]
        self.canvas.itemconfig(self.status_dot, fill=color)

    def _refresh_pills(self):
        for key, (pill, text) in self.pills.items():
            capturing = self.capture_target == key
            self.canvas.itemconfig(
                pill, fill=COLORS["pill"],
                outline=ACCENTS[key] if capturing else "",
                width=2 if capturing else 1
            )
            self.canvas.itemconfig(
                text, text="請按" if capturing else key_name(settings[key]),
                fill=ACCENTS[key] if capturing else COLORS["text"]
            )
        self._update_status_dot()

    # ----- 改鍵 -----
    def start_capture(self, target):
        self.capture_target = target
        self._refresh_pills()
        self.root.focus_force()

    def capture_key(self, event):
        if self.capture_target is None:
            return
        key = event.keycode
        if key in MODIFIERS:
            return "break"
        if key == 0x1B:
            self.capture_target = None
            self._refresh_pills()
            return "break"
        if key in vk_to_action and vk_to_action[key] != self.capture_target:
            _pill, text = self.pills[self.capture_target]
            self.canvas.itemconfig(text, text="已用", fill=COLORS["error"])
            self.canvas.itemconfig(self.status_dot, fill=COLORS["error"])
            self.root.after(800, self._refresh_pills)
            return "break"
        # 小鍵盤數字 VK 0x60-0x69 對應主鍵盤 0x30-0x39，
        # 統一存主鍵盤碼，之後按主鍵盤或小鍵盤數字都能觸發
        if 0x60 <= key <= 0x69:
            key -= 0x30
        if key in vk_to_action and vk_to_action[key] != self.capture_target:
            _pill, text = self.pills[self.capture_target]
            self.canvas.itemconfig(text, text="已用", fill=COLORS["error"])
            self.canvas.itemconfig(self.status_dot, fill=COLORS["error"])
            self.root.after(800, self._refresh_pills)
            return "break"
        settings[self.capture_target] = key
        save_settings()  # save_settings 內 rebuild_vk_map，熱鍵立即生效
        self.capture_target = None
        self._refresh_pills()
        return "break"

    # ----- 背景執行集火掃描（防重入 + 僅在視窗存在時執行）-----
    def _trigger_focus_worker(self, source=None):
        """回傳 'started' / 'busy' / 'nowindow'，供自動巡檢決定間隔。"""
        if source and source.startswith("自動") \
                and not self.auto_focus_active:
            return "nowindow"  # 沒按集熱鍵開啟巡檢，不自動攻擊
        manual = not self.auto_focus_active
        source = source or ("手動熱鍵" if manual else "自動巡檢")
        if self.closing:
            _record_focus_diag(f"集火觸發：{source}\n結果：未點擊：程式關閉中")
            return "nowindow"
        def diag_skip(reason, text):
            # 手動觸發必記；巡檢每 90ms 一輪，相同原因 5 秒內只記一次，
            # 避免洗掉最近 20 次的手動診斷
            if manual:
                _record_focus_diag(text)
                return
            last_reason, last_time = self._last_patrol_diag
            now = time.monotonic()
            if reason != last_reason or now - last_time >= 5.0:
                self._last_patrol_diag = (reason, now)
                _record_focus_diag(text)

        if self.focus_busy:
            diag_skip("busy",
                      f"集火觸發：{source}\n結果：未點擊：上一輪集火還在執行"
                      "（focus_busy=True），本次跳過")
            return "busy"
        if not manual and find_list_window() is None:
            diag_skip("nowindow",
                      f"集火觸發：{source} 熱鍵 集={key_name(settings.get('focus', 0))}"
                      f"(VK 0x{settings.get('focus', 0):02X})\n"
                      "結果：未點擊：夥伴鎖定視窗不存在（請先叫出清單）")
            return "nowindow"
        self.focus_busy = True

        def worker():
            clicked = False
            try:
                clicked = scan_and_focus_best_target(
                    manual=manual, source=source)
            except Exception:
                logging.exception("focus worker")
                _record_focus_diag(
                    f"集火觸發：{source}\n結果：未點擊：背景執行緒例外"
                    "（詳見 error.log）")
            finally:
                self.focus_busy = False
                if clicked and self.auto_focus_active and not self.closing:
                    self._rescan_due = time.monotonic() + RESCAN_DELAY_S

        try:
            threading.Thread(target=worker, daemon=True).start()
        except Exception:
            # 執行緒啟動失敗必須解除 busy，否則之後永遠卡住不觸發
            self.focus_busy = False
            logging.exception("focus worker start")
            _record_focus_diag(
                f"集火觸發：{source}\n結果：未點擊：背景執行緒啟動失敗"
                "（已解除 focus_busy）")
            return "busy"
        return "started"

    # ----- 主佇列排程 -----
    def process_queue(self):
        if self.closing:
            return
        try:
            self._process_queue_once()
        except Exception:
            # 佇列處理出錯不能讓排程鏈斷掉，否則熱鍵 pending 永遠不執行
            logging.exception("process_queue")
        finally:
            if not self.closing:
                self.root.after(QUEUE_INTERVAL_MS, self.process_queue)

    def _process_queue_once(self):
        if self.auto_focus_active and not auto_loop_mode:
            self.auto_focus_active = False
            self._rescan_due = 0.0
            if self._tick_after_id is not None:
                try:
                    self.root.after_cancel(self._tick_after_id)
                except tk.TclError:
                    pass
                self._tick_after_id = None
            self._update_status_dot()
        # 主執行緒更新集火診斷區（背景執行緒只寫 pending）
        snapshot = _take_pending_focus_diag()
        if snapshot is not None:
            self._on_focus_diag(snapshot)
        while self.action_queue:
            act = self.action_queue.pop(0)
            try:
                if act == "alt":
                    alt_right_click()
                elif act == "shift":
                    # 按一下 F2 = 自動執行一次 Shift+右鍵（函式內 finally 放開）
                    shift_right_click()
            except Exception:
                logging.exception("action_queue")

        if self._rescan_due and time.monotonic() >= self._rescan_due:
            self._rescan_due = 0.0
            if self.auto_focus_active and auto_loop_mode:
                self._trigger_focus_worker(source="自動巡檢(重掃)")

        if self.pending and not self.sequence_running:
            self.pending -= 1
            self.sequence_running = True
            self._sequence_step(0)

        if self.focus_pending:
            self.focus_pending = False
            _record_focus_diag(
                f"集火熱鍵收到：集={key_name(settings.get('focus', 0))}"
                f"(VK 0x{settings.get('focus', 0):02X})，主佇列執行中")
            if auto_loop_mode:
                self.auto_focus_active = not self.auto_focus_active
                _record_focus_diag(
                    f"集火熱鍵收到：集={key_name(settings.get('focus', 0))}"
                    f"(VK 0x{settings.get('focus', 0):02X}) 巡檢模式切換為"
                    f"{'開啟' if self.auto_focus_active else '關閉'}")
                self._update_status_dot()
                if self.auto_focus_active:
                    self._auto_focus_tick()
                else:
                    self._rescan_due = 0.0
                    if self._tick_after_id is not None:
                        try:
                            self.root.after_cancel(self._tick_after_id)
                        except tk.TclError:
                            pass
                        self._tick_after_id = None
            else:
                self._trigger_focus_worker(source="手動熱鍵")

    def _auto_focus_tick(self):
        # 先取消舊排程：快速開關 F4 時不會疊加多條巡檢計時器鏈
        if self._tick_after_id is not None:
            try:
                self.root.after_cancel(self._tick_after_id)
            except tk.TclError:
                pass
            self._tick_after_id = None
        if self.closing or not self.auto_focus_active or not auto_loop_mode:
            self.auto_focus_active = False
            self._update_status_dot()
            return
        state = self._trigger_focus_worker(source="自動巡檢")
        interval = AUTO_IDLE_INTERVAL_MS if state == "nowindow" else AUTO_SCAN_INTERVAL_MS
        self._tick_after_id = self.root.after(interval, self._auto_focus_tick)

    def _sequence_step(self, step):
        if self.closing:
            return
        try:
            click("left" if step == 0 else "right")
        except Exception:
            logging.exception("sequence")
            self.sequence_running = False
            return
        if step < 1:
            self.after_id = self.root.after(CLICK_DELAY_MS, self._sequence_step, step + 1)
        else:
            self.after_id = None
            self.sequence_running = False

    # ----- 全域鍵盤鉤子 -----
    def keyboard_proc(self, n_code, w_param, l_param):
        try:
            if n_code == HC_ACTION and not self.closing:
                data = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = int(data.vkCode)
                # 小鍵盤數字等同主鍵盤數字熱鍵（集=4 時兩邊都能觸發）
                lookup_vk = vk - 0x30 if 0x60 <= vk <= 0x69 else vk
                action = vk_to_action.get(lookup_vk)
                if w_param in (WM_KEYUP, WM_SYSKEYUP):
                    # 永遠清除 pressed，不受改鍵狀態限制，
                    # 避免按住熱鍵改鍵後放開、pressed 殘留導致下次按鍵沒反應
                    self.pressed.discard(vk)
                    if action and not data.flags & LLKHF_INJECTED \
                            and self.capture_target is None:
                        return 1
                    # 改鍵中放開熱鍵：不觸發動作、不吞鍵，讓改鍵邏輯收到
                elif w_param in (WM_KEYDOWN, WM_SYSKEYDOWN) \
                        and self.capture_target is None:
                    if action and not data.flags & LLKHF_INJECTED:
                        if vk not in self.pressed:
                            self.pressed.add(vk)
                            if action == "alt":
                                self.action_queue.append("alt")
                            elif action == "shift":
                                self.action_queue.append("shift")
                            elif action == "focus":
                                # Hook 回呼只設旗標就回傳，不做診斷/IO，
                                # 避免逾時被 Windows 移除 Hook 或拖慢輸入
                                self.focus_pending = True
                            else:
                                self.pending += 1
                        return 1
        except Exception:
            logging.exception("keyboard_proc")
        return user32.CallNextHookEx(self.hook_handle, n_code, w_param, l_param)

    def close(self):
        self.closing = True
        self.auto_focus_active = False
        try:
            if self.after_id is not None:
                self.root.after_cancel(self.after_id)
            if self._tick_after_id is not None:
                self.root.after_cancel(self._tick_after_id)
                self._tick_after_id = None
            set_key(VK_SHIFT, False)
            set_key(VK_MENU, False)
            for down, up in MOUSE.values():
                user32.mouse_event(up, 0, 0, 0, 0)
            if self.hook_handle:
                user32.UnhookWindowsHookEx(self.hook_handle)
        except Exception:
            logging.exception("close")
        self.root.destroy()


def check_admin():
    """只檢查是否管理員身分，不自動提權、不重啟程序。

    天堂/夥伴多以管理員權限執行，UIPI 可能擋掉非管理員程序的
    SetCursorPos/mouse_event（滑鼠不動、點擊無效）；非管理員時
    只在診斷區與 error.log 提示右鍵以系統管理員身分執行，
    避免自動提權重啟造成閃退/雙開。
    """
    try:
        shell32 = ctypes.windll.shell32
        shell32.IsUserAnAdmin.argtypes = []
        shell32.IsUserAnAdmin.restype = ctypes.c_bool
        if not shell32.IsUserAnAdmin():
            msg = ("目前非管理員身分：若滑鼠不動/點擊無效，"
                   "請關閉後右鍵以系統管理員身分執行 LIN-R")
            logging.error(msg)
            _record_focus_diag(msg)
    except Exception:
        logging.exception("check_admin")


def main():
    check_admin()
    init_windows_api()
    load_settings()
    root = tk.Tk()
    # tkinter 回呼例外寫 error.log + 診斷，不讓程式閃退
    root.report_callback_exception = lambda *args: (
        _log_uncaught(*args),
        _record_focus_diag(f"介面例外：{args[0].__name__}: {args[1]}"
                           "（詳見 error.log）"))
    app = App(root)
    app.hook_callback = HOOKPROC(app.keyboard_proc)
    try:
        app.hook_handle = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, app.hook_callback, kernel32.GetModuleHandleW(None), 0
        )
        if not app.hook_handle:
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception:
        logging.exception("SetWindowsHookExW")
        messagebox.showerror(APP_NAME, "鍵盤監控啟動失敗，請查看 error.log")
        root.destroy()
        raise SystemExit(1)
    root.after(QUEUE_INTERVAL_MS, app.process_queue)
    root.mainloop()


if __name__ == "__main__":
    main()
