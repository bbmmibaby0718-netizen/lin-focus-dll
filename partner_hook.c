#include <windows.h>
#include <wchar.h>

#define MAX_ROWS 32
#define SHM_MAGIC 0x4C494E52

#pragma pack(push, 1)
typedef struct {
    int y;
    unsigned int color;
    unsigned int tick;
    wchar_t text[64];
} RowSlot;

typedef struct {
    unsigned int magic;
    unsigned int pid;
    unsigned int update_seq;
    RowSlot rows[MAX_ROWS];
} SharedList;
#pragma pack(pop)

static HANDLE g_hMap = NULL;
static SharedList* g_shm = NULL;
static CRITICAL_SECTION g_cs;

typedef struct {
    void* target;
    void* detour;
    BYTE saved[5];
} InlineHook;

static InlineHook hkExtTextOutW = {0};
static InlineHook hkExtTextOutA = {0};
static InlineHook hkTextOutW = {0};
static InlineHook hkTextOutA = {0};

static void EnableHook(InlineHook* hk) {
    if (!hk->target) return;
    DWORD oldProt;
    VirtualProtect(hk->target, 5, PAGE_EXECUTE_READWRITE, &oldProt);
    BYTE jmp[5];
    jmp[0] = 0xE9;
    DWORD rel = (DWORD)hk->detour - (DWORD)hk->target - 5;
    memcpy(&jmp[1], &rel, 4);
    memcpy(hk->target, jmp, 5);
    VirtualProtect(hk->target, 5, oldProt, &oldProt);
}

static void DisableHook(InlineHook* hk) {
    if (!hk->target) return;
    DWORD oldProt;
    VirtualProtect(hk->target, 5, PAGE_EXECUTE_READWRITE, &oldProt);
    memcpy(hk->target, hk->saved, 5);
    VirtualProtect(hk->target, 5, oldProt, &oldProt);
}

static void InitHook(InlineHook* hk, HMODULE mod, const char* name, void* detour) {
    hk->target = (void*)GetProcAddress(mod, name);
    hk->detour = detour;
    if (hk->target) {
        memcpy(hk->saved, hk->target, 5);
        EnableHook(hk);
    }
}

static BOOL IsTargetWindow(HDC hdc) {
    HWND hwnd = WindowFromDC(hdc);
    if (!hwnd) return FALSE;
    wchar_t cls[32] = {0};
    if (GetClassNameW(hwnd, cls, 31) > 0) {
        return wcscmp(cls, L"TQuickMenuForm") == 0;
    }
    return FALSE;
}

static void RecordWideText(int y, unsigned int color, LPCWSTR str, int count) {
    if (!g_shm || !str || count <= 0 || count >= 63) return;
    if (y < 15 || y > 400) return;

    EnterCriticalSection(&g_cs);
    DWORD now = GetTickCount();
    int target_idx = -1, empty_idx = -1;

    for (int i = 0; i < MAX_ROWS; i++) {
        if (g_shm->rows[i].text[0] != 0 && (now - g_shm->rows[i].tick) > 600) {
            g_shm->rows[i].text[0] = 0;
        }
        if (g_shm->rows[i].text[0] != 0 && abs(g_shm->rows[i].y - y) <= 4) {
            target_idx = i;
            break;
        }
        if (empty_idx == -1 && g_shm->rows[i].text[0] == 0) {
            empty_idx = i;
        }
    }

    int slot = (target_idx != -1) ? target_idx : empty_idx;
    if (slot != -1) {
        g_shm->rows[slot].y = y;
        g_shm->rows[slot].color = color;
        g_shm->rows[slot].tick = now;
        wcsncpy(g_shm->rows[slot].text, str, count);
        g_shm->rows[slot].text[count] = L'\0';
        g_shm->update_seq++;
    }
    LeaveCriticalSection(&g_cs);
}

static void RecordAnsiText(int y, unsigned int color, LPCSTR str, int count) {
    if (!str || count <= 0 || count >= 120) return;
    wchar_t wbuf[64] = {0};
    int wlen = MultiByteToWideChar(950, 0, str, count, wbuf, 63);
    if (wlen > 0) RecordWideText(y, color, wbuf, wlen);
}

typedef BOOL (WINAPI *PFN_ExtTextOutW)(HDC, int, int, UINT, const RECT*, LPCWSTR, UINT, const INT*);
typedef BOOL (WINAPI *PFN_ExtTextOutA)(HDC, int, int, UINT, const RECT*, LPCSTR, UINT, const INT*);
typedef BOOL (WINAPI *PFN_TextOutW)(HDC, int, int, LPCWSTR, int);
typedef BOOL (WINAPI *PFN_TextOutA)(HDC, int, int, LPCSTR, int);

static BOOL WINAPI DetourExtTextOutW(HDC hdc, int x, int y, UINT opt, const RECT* rc, LPCWSTR str, UINT c, const INT* dx) {
    if (str && c > 0 && !(opt & ETO_GLYPH_INDEX) && IsTargetWindow(hdc))
        RecordWideText(y, GetTextColor(hdc), str, (int)c);
    EnterCriticalSection(&g_cs);
    DisableHook(&hkExtTextOutW);
    BOOL r = ((PFN_ExtTextOutW)hkExtTextOutW.target)(hdc, x, y, opt, rc, str, c, dx);
    EnableHook(&hkExtTextOutW);
    LeaveCriticalSection(&g_cs);
    return r;
}

static BOOL WINAPI DetourExtTextOutA(HDC hdc, int x, int y, UINT opt, const RECT* rc, LPCSTR str, UINT c, const INT* dx) {
    if (str && c > 0 && !(opt & ETO_GLYPH_INDEX) && IsTargetWindow(hdc))
        RecordAnsiText(y, GetTextColor(hdc), str, (int)c);
    EnterCriticalSection(&g_cs);
    DisableHook(&hkExtTextOutA);
    BOOL r = ((PFN_ExtTextOutA)hkExtTextOutA.target)(hdc, x, y, opt, rc, str, c, dx);
    EnableHook(&hkExtTextOutA);
    LeaveCriticalSection(&g_cs);
    return r;
}

static BOOL WINAPI DetourTextOutW(HDC hdc, int x, int y, LPCWSTR str, int c) {
    if (str && c > 0 && IsTargetWindow(hdc))
        RecordWideText(y, GetTextColor(hdc), str, c);
    EnterCriticalSection(&g_cs);
    DisableHook(&hkTextOutW);
    BOOL r = ((PFN_TextOutW)hkTextOutW.target)(hdc, x, y, str, c);
    EnableHook(&hkTextOutW);
    LeaveCriticalSection(&g_cs);
    return r;
}

static BOOL WINAPI DetourTextOutA(HDC hdc, int x, int y, LPCSTR str, int c) {
    if (str && c > 0 && IsTargetWindow(hdc))
        RecordAnsiText(y, GetTextColor(hdc), str, c);
    EnterCriticalSection(&g_cs);
    DisableHook(&hkTextOutA);
    BOOL r = ((PFN_TextOutA)hkTextOutA.target)(hdc, x, y, str, c);
    EnableHook(&hkTextOutA);
    LeaveCriticalSection(&g_cs);
    return r;
}

BOOL APIENTRY DllMain(HMODULE hModule, DWORD reason, LPVOID reserved) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hModule);
        InitializeCriticalSection(&g_cs);
        wchar_t shmName[64];
        wsprintfW(shmName, L"Local\\LINR_PartnerList_%u", GetCurrentProcessId());
        g_hMap = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(SharedList), shmName);
        if (g_hMap) {
            g_shm = (SharedList*)MapViewOfFile(g_hMap, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(SharedList));
            if (g_shm) {
                ZeroMemory(g_shm, sizeof(SharedList));
                g_shm->magic = SHM_MAGIC;
                g_shm->pid = GetCurrentProcessId();
            }
        }
        HMODULE hGdi = GetModuleHandleW(L"gdi32.dll");
        if (hGdi) {
            InitHook(&hkExtTextOutW, hGdi, "ExtTextOutW", DetourExtTextOutW);
            InitHook(&hkExtTextOutA, hGdi, "ExtTextOutA", DetourExtTextOutA);
            InitHook(&hkTextOutW, hGdi, "TextOutW", DetourTextOutW);
            InitHook(&hkTextOutA, hGdi, "TextOutA", DetourTextOutA);
        }
    } else if (reason == DLL_PROCESS_DETACH) {
        DisableHook(&hkExtTextOutW);
        DisableHook(&hkExtTextOutA);
        DisableHook(&hkTextOutW);
        DisableHook(&hkTextOutA);
        if (g_shm) UnmapViewOfFile(g_shm);
        if (g_hMap) CloseHandle(g_hMap);
        DeleteCriticalSection(&g_cs);
    }
    return TRUE;
}
