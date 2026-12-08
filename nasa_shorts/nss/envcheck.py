"""Phase 1: PC スペック・開発環境の確認（Windows / macOS / Linux）。

確認項目: OS, CPU, メモリ, GPU, 空き容量, Python, FFmpeg, 日本語フォント, VOICEVOX, Ollama, Python ライブラリ
結果から、ローカル LLM のモデルサイズと書き出し設定のおすすめを出す。
"""
from __future__ import annotations

import importlib
import os
import platform
import shutil
import subprocess
import sys

import requests


def _cmd(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return ""


def memory_gb() -> float | None:
    try:
        if platform.system() == "Windows":
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEM()
            m.dwLength = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
        if platform.system() == "Darwin":
            return int(_cmd(["sysctl", "-n", "hw.memsize"])) / 1024 ** 3
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal"):
                    return int(line.split()[1]) / 1024 ** 2
    except Exception:
        return None
    return None


def cpu_name() -> str:
    if platform.system() == "Windows":
        out = _cmd(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        return out or platform.processor()
    if platform.system() == "Darwin":
        return _cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
    try:
        for line in open("/proc/cpuinfo"):
            if "model name" in line:
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor()


def gpus() -> list[str]:
    out = []
    smi = _cmd(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
    if smi:
        out += [f"NVIDIA {l.strip()}" for l in smi.splitlines()]
    if platform.system() == "Windows":
        g = _cmd(["powershell", "-NoProfile", "-Command",
                  "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join ';'"])
        for n in g.split(";"):
            if n and not any(n in o for o in out):
                out.append(n)
    return out


def ffmpeg_info() -> dict:
    path = shutil.which("ffmpeg")
    if not path:
        return {"ok": False}
    v = _cmd(["ffmpeg", "-version"]).splitlines()[0] if path else ""
    enc = _cmd(["ffmpeg", "-hide_banner", "-encoders"])
    return {"ok": True, "version": v, "libx264": "libx264" in enc, "nvenc": "h264_nvenc" in enc,
            "qsv": "h264_qsv" in enc, "amf": "h264_amf" in enc}


def run() -> dict:
    from . import config, graphics
    st = config.load_settings()
    rep = {"items": [], "ok": True, "recommend": []}

    def add(name, ok, detail, required=True):
        rep["items"].append({"name": name, "ok": ok, "detail": detail, "required": required})
        if required and not ok:
            rep["ok"] = False

    add("OS", True, f"{platform.system()} {platform.release()} ({platform.machine()})", False)
    cores = os.cpu_count() or 0
    add("CPU", cores >= 4, f"{cpu_name()} / 論理コア {cores}", False)
    mem = memory_gb()
    add("メモリ", (mem or 0) >= 8, f"{mem:.1f} GB" if mem else "取得不可", False)
    g = gpus()
    add("GPU", True, ", ".join(g) if g else "検出なし（CPU で処理します）", False)
    free = shutil.disk_usage(config.DATA_DIR if config.DATA_DIR.exists() else config.ROOT).free / 1e9
    add("空き容量", free >= 20, f"{free:.0f} GB（20GB 以上推奨）")
    add("Python", sys.version_info >= (3, 10), sys.version.split()[0])
    ff = ffmpeg_info()
    add("FFmpeg", ff["ok"] and ff.get("libx264", False), ff.get("version", "見つかりません（winget install Gyan.FFmpeg）"))
    try:
        graphics.font(40)
        add("日本語フォント", True, "OK")
    except Exception as e:
        add("日本語フォント", False, str(e))
    for mod in ["cv2", "numpy", "PIL", "scipy", "requests", "flask", "googleapiclient", "google_auth_oauthlib"]:
        try:
            importlib.import_module(mod)
            add(f"ライブラリ {mod}", True, "OK")
        except Exception:
            add(f"ライブラリ {mod}", False, "未インストール（pip install -r requirements.txt）")
    try:
        s = requests.Session(); s.trust_env = False
        v = s.get(st["voice"]["engine_url"] + "/version", timeout=4).json()
        add("VOICEVOX ENGINE", True, f"起動中 v{v}")
    except Exception:
        add("VOICEVOX ENGINE", False, "未起動（VOICEVOX を起動してください）")
    try:
        s = requests.Session(); s.trust_env = False
        tags = s.get(st["llm"]["url"] + "/api/tags", timeout=4).json()
        names = [m["name"] for m in tags.get("models", [])]
        add("Ollama（任意）", True, "起動中: " + (", ".join(names) or "モデルなし"), False)
    except Exception:
        add("Ollama（任意）", False, "未起動（ローカルLLMを使わない場合は不要）", False)

    # おすすめ
    has_nv = any("NVIDIA" in x for x in g)
    if mem and mem >= 32 and has_nv:
        rep["recommend"].append("ローカル LLM: qwen2.5:14b（ただし事実確認のため承認制を維持）")
    elif mem and mem >= 16:
        rep["recommend"].append("ローカル LLM: qwen2.5:7b（既定はオフ。テンプレート方式で十分な品質）")
    else:
        rep["recommend"].append("ローカル LLM は使わず、テンプレート方式で運用（メモリ16GB未満）")
    if cores >= 8:
        rep["recommend"].append("書き出し: preset=medium（1本あたり数分）")
    else:
        rep["recommend"].append("書き出し: preset=veryfast を推奨（設定 → 動画 → preset）")
    if ff.get("nvenc") and has_nv:
        rep["recommend"].append("NVENC が使えます（将来の高速化候補。現在は品質優先で libx264 を使用）")
    return rep


def print_report(rep: dict) -> None:
    for it in rep["items"]:
        mark = "OK " if it["ok"] else ("NG " if it["required"] else "-- ")
        print(f"[{mark}] {it['name']}: {it['detail']}")
    print("\nおすすめ:")
    for r in rep["recommend"]:
        print("  ・" + r)
    print("\n結果:", "必要な環境がそろっています" if rep["ok"] else "NG の項目を解決してください")
