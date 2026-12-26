import ctypes
import mmap
import os
import re
import shutil
import struct
import sys

SHM_MAGIC = 0x4C494E52
MAX_ROWS = 32
ROW_STRUCT = struct.Struct("<iII128s")
SHM_SIZE = 12 + MAX_ROWS * ROW_STRUCT.size

_injected_pids = set()

def _extract_dll_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    src = os.path.join(base, "partner_hook.dll")
    if not os.path.exists(src):
        return None
    app_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "lin_focus")
    os.makedirs(app_dir, exist_ok=True)
    dst = os.path.join(app_dir, "partner_hook.dll")
    try:
        if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copy2(src, dst)
        return dst
    except Exception:
        return src

def _get_wow64_loadlibraryw(h_process):
    psapi = ctypes.WinDLL("psapi")
    psapi.EnumProcessModulesEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint), ctypes.c_uint]
    psapi.EnumProcessModulesEx.restype = ctypes.c_bool
    psapi.GetModuleBaseNameW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
    psapi.GetModuleBaseNameW.restype = ctypes.c_uint

    h_mods = (ctypes.c_void_p * 512)()
    cb_needed = ctypes.c_uint(0)
    if not psapi.EnumProcessModulesEx(h_process, h_mods, ctypes.sizeof(h_mods), ctypes.byref(cb_needed), 0x01):
        return None
    count = cb_needed.value // ctypes.sizeof(ctypes.c_void_p)
    base_name = ctypes.create_unicode_buffer(260)
    k32_base = None
    for i in range(count):
        if psapi.GetModuleBaseNameW(h_process, h_mods[i], base_name, 260):
            if base_name.value.lower() == "kernel32.dll":
                k32_base = h_mods[i]
                break
    if not k32_base:
        return None

    with open(r"C:\Windows\SysWOW64\kernel32.dll", "rb") as f:
        pe = f.read()
    e_lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
    export_rva = struct.unpack_from("<I", pe, e_lfanew + 0x78)[0]
    num_sections = struct.unpack_from("<H", pe, e_lfanew + 0x06)[0]
    opt_size = struct.unpack_from("<H", pe, e_lfanew + 0x14)[0]
    sec_off = e_lfanew + 0x18 + opt_size

    def rva_to_off(rva):
        for s in range(num_sections):
            off = sec_off + s * 40
            v_addr, v_size, raw_ptr = struct.unpack_from("<III", pe, off + 12)
            if v_addr <= rva < v_addr + max(v_size, 1):
                return raw_ptr + (rva - v_addr)
        return None

    exp_off = rva_to_off(export_rva)
    _, _, _, _, _, num_names, addr_funcs_rva, addr_names_rva, addr_ords_rva = struct.unpack_from("<IIIIIIIII", pe, exp_off)
    funcs_off = rva_to_off(addr_funcs_rva)
    names_off = rva_to_off(addr_names_rva)
    ords_off = rva_to_off(addr_ords_rva)

    for i in range(num_names):
        name_rva = struct.unpack_from("<I", pe, names_off + i * 4)[0]
        name_off = rva_to_off(name_rva)
        end = pe.find(b"\x00", name_off)
        if pe[name_off:end] == b"LoadLibraryW":
            ord_idx = struct.unpack_from("<H", pe, ords_off + i * 2)[0]
            func_rva = struct.unpack_from("<I", pe, funcs_off + ord_idx * 4)[0]
            return k32_base + func_rva
    return None

def ensure_hook_injected(pid):
    if not pid or pid in _injected_pids:
        return True
    if read_hooked_rows(pid) is not None:
        _injected_pids.add(pid)
        return True

    dll_path = _extract_dll_path()
    if not dll_path:
        return False

    k32 = ctypes.windll.kernel32
    k32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_bool, ctypes.c_uint]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_uint]
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.CreateRemoteThread.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
    k32.CreateRemoteThread.restype = ctypes.c_void_p

    h_proc = k32.OpenProcess(0x001F0FFF, False, pid)
    if not h_proc:
        return False
    try:
        load_lib_addr = _get_wow64_loadlibraryw(h_proc)
        if not load_lib_addr:
            return False
        raw_path = (dll_path + "\x00").encode("utf-16-le")
        remote_mem = k32.VirtualAllocEx(h_proc, None, len(raw_path), 0x3000, 0x04)
        if not remote_mem:
            return False
        written = ctypes.c_size_t(0)
        if not k32.WriteProcessMemory(h_proc, remote_mem, raw_path, len(raw_path), ctypes.byref(written)):
            return False
        h_thread = k32.CreateRemoteThread(h_proc, None, 0, load_lib_addr, remote_mem, 0, None)
        if not h_thread:
            return False
        k32.WaitForSingleObject(h_thread, 2000)
        k32.CloseHandle(h_thread)
        _injected_pids.add(pid)
        return True
    finally:
        k32.CloseHandle(h_proc)

def read_hooked_rows(pid):
    shm_name = f"Local\\LINR_PartnerList_{pid}"
    try:
        mm = mmap.mmap(-1, SHM_SIZE, tagname=shm_name, access=mmap.ACCESS_READ)
    except Exception:
        return None
    try:
        raw = mm.read(SHM_SIZE)
    finally:
        mm.close()

    magic, shm_pid, _seq = struct.unpack_from("<III", raw, 0)
    if magic != SHM_MAGIC or shm_pid != pid:
        return None

    now_tick = ctypes.windll.kernel32.GetTickCount()
    raw_items = []
    for i in range(MAX_ROWS):
        y, color, tick, text_bytes = ROW_STRUCT.unpack_from(raw, 12 + i * ROW_STRUCT.size)
        if (now_tick - tick) & 0xFFFFFFFF > 600:
            continue
        text = text_bytes.decode("utf-16-le", errors="ignore").split("\x00", 1)[0].strip()
        if not text:
            continue
        raw_items.append((y, color, text))

    raw_items.sort(key=lambda item: item[0])
    result = []
    for idx, (y, color, text) in enumerate(raw_items):
        is_targeted = text[:1] in ("▶", "▷", "►", "△", "▲")
        clean = text.lstrip("▶▷►△▲!！*・•- ").strip()
        m = re.fullmatch(r"((?:\([^()]{1,8}\)\s*)?[^\s()\x00-\x1f]{2,24})(?:\s*\((\d{1,3})步\))?", clean)
        if not m:
            continue
        name = m.group(1).strip()
        steps = int(m.group(2)) if m.group(2) is not None else None

        r = color & 0xFF
        g = (color >> 8) & 0xFF
        b = (color >> 16) & 0xFF
        hi, lo = max(r, g, b), min(r, g, b)
        if steps is None:
            state = "不在畫面"
        elif (hi - lo) <= 30 and 60 <= hi <= 185:
            state = "死亡"
        else:
            state = "存活"

        result.append({
            "index": idx,
            "y": y,
            "click_y": y + 7,
            "color": color,
            "name": name,
            "steps": steps,
            "is_targeted": is_targeted,
            "state": state,
        })
    return result
