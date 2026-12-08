"""VOICEVOX によるナレーション生成。

- VOICEVOX ENGINE の HTTP API（/audio_query, /synthesis, /speakers, /speaker_info）を使用
- 音声ライブラリごとの利用規約はエンジンの /speaker_info から取得して保存し、
  「商用・非商用で利用可能」と明記された音声だけを使う（企業利用で事前確認が必要な音声は警告）
- 各文のモーラ長から字幕のタイミングを正確に計算する
"""
from __future__ import annotations

import io
import json
import re
import wave
from pathlib import Path

import numpy as np
import requests

from . import db, log

L = log.get("tts")

# 英語・専門用語の読み（VOICEVOX が誤読しやすいもの）。管理画面から追加可能（kv: reading_dict）
DEFAULT_READINGS = {
    "NASA": "ナサ", "JAXA": "ジャクサ", "ESA": "イーサ", "ISS": "アイエスエス", "SDO": "エスディーオー",
    "X線": "エックスせん", "CG": "シージー", "km": "キロメートル", "℃": "ど",
    "大赤斑": "だいせきはん", "事象の地平線": "じしょうのちへいせん", "核融合": "かくゆうごう",
    "天の川銀河": "あまのがわぎんが", "超大質量": "ちょうだいしつりょう", "公転": "こうてん", "自転": "じてん",
    "間欠泉": "かんけつせん", "エンケラドス": "エンケラドス", "1日": "いちにち", "1年": "いちねん",
    "1周": "いっしゅう", "1回転": "いっかいてん", "ボイジャー2号": "ボイジャーにごう",
    "%": "パーセント", "数十億倍": "すうじゅうおくばい", "数十万倍": "すうじゅうまんばい",
    "何百年": "なんびゃくねん", "地表": "ちひょう", "1500万度": "せんごひゃくまんど",
}


class VoiceError(RuntimeError):
    pass


# 読み（カタカナ）に含まれてはいけない語。含まれたら合成をやり直さず、エラーにして台本を差し替える
# （万国=マンコク のような正しい語は除外）
NG_READINGS = [r"マンコ(?![クウ])", r"チンコ(?![ウク])", r"セックス"]


def check_reading(query: dict) -> str | None:
    kana = "".join(m["text"] for ap in query["accent_phrases"] for m in ap["moras"])
    for ng in NG_READINGS:
        if re.search(ng, kana):
            return ng
    return None


def _readings() -> dict:
    d = dict(DEFAULT_READINGS)
    d.update(db.kv_get("reading_dict", {}) or {})
    return d


def to_speech_text(text: str) -> str:
    """字幕用の表記を、読み上げ用の表記に変換する。"""
    t = text
    rd = _readings()
    for k in sorted(rd, key=len, reverse=True):
        if k[:1].isdigit():  # 「11日」の中の「1日」などを誤変換しない
            t = re.sub(r"(?<![\d.])" + re.escape(k), rd[k], t)
        else:
            t = t.replace(k, rd[k])
    t = re.sub(r"(\d+(?:\.\d+)?)°", r"\1ど", t)
    # 「万個」は不適切な語に聞こえるため読み上げでは「個」を落とす（字幕はそのまま）
    t = re.sub(r"万個", "万", t)
    t = t.replace("…", "、").replace("？", "？").replace("「", "").replace("」", "")
    return t


class Voicevox:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.s = requests.Session()
        self.s.trust_env = False  # ローカル接続はプロキシを通さない

    def alive(self) -> str | None:
        try:
            return self.s.get(f"{self.url}/version", timeout=5).json()
        except Exception:
            return None

    def speakers(self) -> list[dict]:
        return self.s.get(f"{self.url}/speakers", timeout=20).json()

    def policy(self, speaker_uuid: str) -> str:
        r = self.s.get(f"{self.url}/speaker_info", params={"speaker_uuid": speaker_uuid, "resource_format": "url"},
                       timeout=30)
        r.raise_for_status()
        return r.json().get("policy", "")

    def engine_terms(self) -> str:
        try:
            return self.s.get(f"{self.url}/engine_manifest", timeout=20).json().get("terms_of_service", "")
        except Exception:
            return ""

    def resolve(self, speaker_name: str, style_name: str) -> dict:
        for sp in self.speakers():
            if sp["name"] == speaker_name:
                for st in sp["styles"]:
                    if st["name"] == style_name:
                        return {"id": st["id"], "uuid": sp["speaker_uuid"], "name": sp["name"], "style": st["name"]}
                st = sp["styles"][0]
                return {"id": st["id"], "uuid": sp["speaker_uuid"], "name": sp["name"], "style": st["name"]}
        raise VoiceError(f"音声「{speaker_name}」がエンジンにありません")

    def check_license(self, voice: dict) -> dict:
        """規約を取得し、商用利用可否を判定して保存する。"""
        policy = self.policy(voice["uuid"])
        # 「商用・非商用で利用可能」と明記された音声のみ可。
        # 「企業が携わる場合は事前確認」等の条件は個人運用では満たすが、管理画面に注意として表示する。
        commercial = "商用・非商用で利用可能" in policy or "商用・非商用問わず" in policy
        needs_check = "事前確認" in policy
        credit = f"VOICEVOX:{voice['name']}"
        m = re.search(r"「(VOICEVOX:[^」]+)」", policy)
        if m:
            credit = m.group(1)
        info = {"voice": voice["name"], "commercial_ok": commercial,
                "needs_prior_check": needs_check, "credit": credit, "policy": policy}
        lic = db.kv_get("voice_licenses", {}) or {}
        lic[voice["name"]] = info
        db.kv_set("voice_licenses", lic)
        return info

    def synth(self, text: str, speaker_id: int, speed: float, pitch: float, intonation: float, volume: float,
              pre: float = 0.05, post: float = 0.1) -> tuple[bytes, dict]:
        q = self.s.post(f"{self.url}/audio_query", params={"text": text, "speaker": speaker_id}, timeout=60)
        q.raise_for_status()
        query = q.json()
        query.update({"speedScale": speed, "pitchScale": pitch, "intonationScale": intonation,
                      "volumeScale": volume, "prePhonemeLength": pre, "postPhonemeLength": post,
                      "outputSamplingRate": 48000, "outputStereo": False})
        r = self.s.post(f"{self.url}/synthesis", params={"speaker": speaker_id}, data=json.dumps(query),
                        headers={"Content-Type": "application/json"}, timeout=120)
        r.raise_for_status()
        return r.content, query


def engine_candidates(settings: dict) -> list[str]:
    """VOICEVOX ENGINE の実行ファイルの候補（Windows の既定インストール先など）。"""
    import os
    c = []
    if settings["voice"].get("engine_path"):
        c.append(settings["voice"]["engine_path"])
    la = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("ProgramFiles", "")
    for base in (la + r"\Programs\VOICEVOX", pf + r"\VOICEVOX"):
        c += [base + r"\vv-engine\run.exe", base + r"\run.exe"]
    return c


def ensure_engine(settings: dict, wait_sec: int = 90) -> bool:
    """エンジンが起動していなければ起動する（PC 再起動後の無人運用のため）。"""
    import subprocess
    import time
    from pathlib import Path
    vv = Voicevox(settings["voice"]["engine_url"])
    if vv.alive():
        return True
    for exe in engine_candidates(settings):
        if exe and Path(exe).exists():
            L.info("VOICEVOX ENGINE を起動します: %s", exe)
            flags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0   # ウィンドウを出さない
            subprocess.Popen([exe, "--host", "127.0.0.1", "--port", "50021"], creationflags=flags,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(wait_sec):
                time.sleep(1)
                if vv.alive():
                    return True
            break
    return False


def phrase_timings(query: dict) -> list[tuple[str, float, float]]:
    """アクセント句ごとの (読み, 開始秒, 終了秒)。speedScale を反映。"""
    speed = query.get("speedScale", 1.0)
    t = query.get("prePhonemeLength", 0.1)
    out = []
    for ap in query["accent_phrases"]:
        start = t
        for m in ap["moras"]:
            t += (m.get("consonant_length") or 0) + m["vowel_length"]
        if ap.get("pause_mora"):
            t += ap["pause_mora"]["vowel_length"]
        out.append(("".join(m["text"] for m in ap["moras"]), start / speed, t / speed))
    return out


def wav_to_array(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        if w.getnchannels() == 2:
            a = a.reshape(-1, 2).mean(axis=1)
    return a, sr


def write_wav(path: Path, a: np.ndarray, sr: int) -> None:
    a = np.clip(a, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((a * 32767).astype(np.int16).tobytes())


def narrate(sentences: list[str], settings: dict, out_wav: Path) -> dict:
    """文ごとに合成して連結。戻り値: {duration, sentences:[{text,start,end,phrases}], voice, license}"""
    vs = settings["voice"]
    vv = Voicevox(vs["engine_url"])
    if not vv.alive() and not ensure_engine(settings):
        raise VoiceError("VOICEVOX ENGINE に接続できません。VOICEVOX を起動してください。")
    voice = vv.resolve(vs["speaker_name"], vs["style_name"])
    lic = vv.check_license(voice)
    if not lic["commercial_ok"]:
        raise VoiceError(f"音声「{voice['name']}」は規約上、収益化チャンネルでの利用が明記されていません。別の音声を選んでください。\n{lic['policy'][:200]}")
    gap = vs.get("pause_between_sentences", 0.28)
    chunks, meta, t = [], [], 0.0
    sr = 48000
    for i, s in enumerate(sentences):
        speech = to_speech_text(s)
        data, query = vv.synth(speech, voice["id"], vs["speed"], vs["pitch"], vs["intonation"], vs["volume"])
        ng = check_reading(query)
        if ng:
            raise VoiceError(f"読み上げに不適切に聞こえる語（{ng}）が含まれます: {s}")
        a, sr = wav_to_array(data)
        dur = len(a) / sr
        phrases = [(p, t + a0, t + a1) for p, a0, a1 in phrase_timings(query)]
        meta.append({"text": s, "speech": speech, "start": t, "end": t + dur, "phrases": phrases})
        chunks.append(a)
        pause = gap * (1.6 if i == 0 else 1.0)  # 導入の後は少し長めに間をとる
        if i < len(sentences) - 1:
            chunks.append(np.zeros(int(sr * pause), dtype=np.float32))
            t += dur + pause
        else:
            t += dur
    audio = np.concatenate(chunks)
    # 軽いフェードとピーク正規化（音割れ防止）
    peak = float(np.max(np.abs(audio))) or 1.0
    audio = audio * min(1.0, 0.89 / peak)
    write_wav(out_wav, audio, sr)
    return {"duration": len(audio) / sr, "sentences": meta, "voice": voice, "license": lic,
            "engine_terms": vv.engine_terms()[:2000]}
