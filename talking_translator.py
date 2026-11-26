"""Говорящий переводчик: офлайн (Whisper + Argos + Piper) и онлайн (Google + Edge TTS).

Установка:
    pip install faster-whisper argostranslate piper-tts edge-tts deep-translator sounddevice numpy pygame
Запуск:
    python talking_translator.py
"""
import asyncio, json, os, subprocess, sys, tempfile, threading, time, wave
import tkinter as tk
from tkinter import ttk, messagebox

import numpy as np
import sounddevice as sd
import pygame

BASE = os.path.join(os.path.expanduser("~"), "TalkingTranslator")
os.makedirs(BASE, exist_ok=True)
HIST = os.path.join(BASE, "history.json")
VOICES = os.path.join(BASE, "voices")
os.makedirs(VOICES, exist_ok=True)
TEAL, DARK, LIGHT = "#009688", "#00796b", "#b2e5dd"
SR = 16000

# имя: (код, голос Edge, голос Piper)
LANGS = {
    "русский": ("ru", "ru-RU-SvetlanaNeural", "ru_RU-irina-medium"),
    "английский": ("en", "en-US-AriaNeural", "en_US-lessac-medium"),
    "немецкий": ("de", "de-DE-KatjaNeural", "de_DE-thorsten-medium"),
    "французский": ("fr", "fr-FR-DeniseNeural", "fr_FR-siwis-medium"),
    "испанский": ("es", "es-ES-ElviraNeural", "es_ES-davefx-medium"),
    "итальянский": ("it", "it-IT-ElsaNeural", "it_IT-paola-medium"),
    "португальский": ("pt", "pt-BR-FranciscaNeural", "pt_BR-faber-medium"),
    "польский": ("pl", "pl-PL-ZofiaNeural", "pl_PL-gosia-medium"),
    "украинский": ("uk", "uk-UA-PolinaNeural", "uk_UA-ukrainian_tts-medium"),
    "турецкий": ("tr", "tr-TR-EmelNeural", "tr_TR-dfki-medium"),
    "китайский": ("zh", "zh-CN-XiaoxiaoNeural", "zh_CN-huayan-medium"),
    "японский": ("ja", "ja-JP-NanamiNeural", ""),
    "корейский": ("ko", "ko-KR-SunHiNeural", ""),
    "арабский": ("ar", "ar-SA-ZariyahNeural", "ar_JO-kareem-medium"),
}
GCODE = {"zh": "zh-CN"}

pygame.mixer.init()
_whisper = None


def get_whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _whisper = WhisperModel("small", compute_type="int8")
    return _whisper


# ---------- движки ----------
def stt(path, lang):
    segs, _ = get_whisper().transcribe(path, language=LANGS[lang][0], vad_filter=True)
    return " ".join(s.text.strip() for s in segs).strip()


def argos_translate(text, src, dst):
    import argostranslate.translate as at
    return at.translate(text, LANGS[src][0], LANGS[dst][0])


def translate(text, src, dst, online):
    if online:
        try:
            from deep_translator import GoogleTranslator
            return GoogleTranslator(source=LANGS[src][0],
                                    target=GCODE.get(LANGS[dst][0], LANGS[dst][0])).translate(text)
        except Exception:
            pass
    return argos_translate(text, src, dst)


def tts_edge(text, lang, out):
    import edge_tts
    asyncio.run(edge_tts.Communicate(text, LANGS[lang][1]).save(out))


def tts_piper(text, lang, out):
    model = os.path.join(VOICES, LANGS[lang][2] + ".onnx")
    if not LANGS[lang][2] or not os.path.exists(model):
        raise RuntimeError(f"Нет офлайн-голоса для «{lang}». Меню → Загрузить офлайн-пакеты.")
    from piper import PiperVoice
    voice = PiperVoice.load(model)
    with wave.open(out, "wb") as wf:
        try:
            voice.synthesize_wav(text, wf)
        except AttributeError:
            voice.synthesize(text, wf)


def speak(text, lang, online):
    if not text:
        return
    out = os.path.join(tempfile.gettempdir(), f"tt_{int(time.time()*1000)}")
    path = None
    if online:
        try:
            path = out + ".mp3"
            tts_edge(text, lang, path)
        except Exception:
            path = None
    if path is None:
        path = out + ".wav"
        tts_piper(text, lang, path)
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()


# ---------- история ----------
def load_hist():
    try:
        with open(HIST, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_hist(h):
    with open(HIST, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=1)


# ---------- приложение ----------
class App:
    def __init__(self, root):
        self.root = root
        root.title("Говорящий переводчик")
        root.geometry("420x780")
        root.configure(bg="white")
        self.online = tk.BooleanVar(value=True)
        self.hist = load_hist()
        self.frames, self.rec_side, self.last = [], None, None
        self.top_text = self.bot_text = ""
        self.src = tk.StringVar(value="русский")
        self.dst = tk.StringVar(value="английский")
        self.status = tk.StringVar(value="Нажмите микрофон")
        self.build_menu()
        self.build_ui()

    def build_menu(self):
        m = tk.Menu(self.root)
        mode = tk.Menu(m, tearoff=0)
        mode.add_radiobutton(label="Онлайн (Google + Edge)", variable=self.online, value=True)
        mode.add_radiobutton(label="Офлайн (Argos + Piper)", variable=self.online, value=False)
        m.add_cascade(label="Режим", menu=mode)
        m.add_command(label="История", command=lambda: self.show_history(False))
        m.add_command(label="Избранное", command=lambda: self.show_history(True))
        m.add_command(label="Загрузить офлайн-пакеты", command=self.download_packs)
        self.root.config(menu=m)

    def build_ui(self):
        self.top = tk.Canvas(self.root, bg=TEAL, highlightthickness=0, height=330)
        self.top.pack(fill="x")
        self.top.bind("<Configure>", lambda e: self.redraw())
        self.top.bind("<Button-1>", lambda e: self.top_click(e))

        tools = tk.Frame(self.root, bg="white")
        tools.pack(fill="x", padx=10, pady=(8, 0))
        tk.Button(tools, text="★", relief="flat", bg="white", command=self.fav).pack(side="left")
        tk.Button(tools, text="🔊", relief="flat", bg="white",
                  command=lambda: self.say(self.bot_text, self.src.get())).pack(side="right")
        tk.Button(tools, text="⧉", relief="flat", bg="white",
                  command=lambda: self.copy(self.bot_text)).pack(side="right")

        self.bot = tk.Label(self.root, textvariable=self.status, bg="white", fg="#222",
                            font=("Segoe UI", 18), wraplength=380, justify="center")
        self.bot.pack(fill="both", expand=True, padx=15)

        bar = tk.Frame(self.root, bg="white")
        bar.pack(pady=8)
        tk.Button(bar, text="🕘", font=("Segoe UI", 16), relief="flat", bg=LIGHT, width=3,
                  command=lambda: self.show_history(False)).grid(row=0, column=0, padx=18)
        self.mic = tk.Button(bar, text="🎙", font=("Segoe UI", 24), bg=TEAL, fg="white",
                             relief="flat", width=3, command=lambda: self.toggle("bottom"))
        self.mic.grid(row=0, column=1, padx=18)
        tk.Button(bar, text="✕", font=("Segoe UI", 16), relief="flat", bg="#eee", width=3,
                  command=self.clear).grid(row=0, column=2, padx=18)

        langs = tk.Frame(self.root, bg="white")
        langs.pack(fill="x", padx=15, pady=(0, 15))
        names = list(LANGS)
        ttk.Combobox(langs, textvariable=self.src, values=names, state="readonly",
                     width=14).pack(side="left", expand=True)
        tk.Button(langs, text="⇄", relief="flat", bg="white", font=("Segoe UI", 14),
                  command=self.swap).pack(side="left", padx=8)
        ttk.Combobox(langs, textvariable=self.dst, values=names, state="readonly",
                     width=14).pack(side="left", expand=True)

    # верхняя половина — перевёрнута на 180° для собеседника
    def redraw(self):
        c = self.top
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        c.create_oval(w/2-26, 20, w/2+26, 72, outline="white", width=2)
        c.create_text(w/2, 46, text="🎙", font=("Segoe UI", 18), angle=180, fill="white")
        c.create_text(w/2, h/2 + 10, text=self.top_text or "Собеседник…", angle=180,
                      fill="white" if self.top_text else "#7fd1c7",
                      font=("Segoe UI", 20), width=w-50, justify="center")
        c.create_text(w-30, h-25, text="🔊", font=("Segoe UI", 14), angle=180, fill="white", tags="top_say")
        c.create_text(w-65, h-25, text="⧉", font=("Segoe UI", 14), angle=180, fill="white", tags="top_copy")

    def top_click(self, e):
        w, h = self.top.winfo_width(), self.top.winfo_height()
        if h - 45 < e.y < h and e.x > w - 50:
            self.say(self.top_text, self.dst.get())
        elif h - 45 < e.y < h and e.x > w - 90:
            self.copy(self.top_text)
        elif e.y < 80 and abs(e.x - w/2) < 30:
            self.toggle("top")

    # запись
    def toggle(self, side):
        if self.rec_side is None:
            self.rec_side, self.frames = side, []
            self.stream = sd.InputStream(samplerate=SR, channels=1, dtype="int16",
                                         callback=lambda d, f, t, s: self.frames.append(d.copy()))
            self.stream.start()
            self.mic.config(text="⏹")
            self.status.set("Слушаю…")
        elif self.rec_side == side:
            self.stream.stop(); self.stream.close()
            self.mic.config(text="🎙")
            s, self.rec_side = self.rec_side, None
            self.status.set("Перевожу…")
            threading.Thread(target=self.process, args=(s,), daemon=True).start()

    def process(self, side):
        try:
            if not self.frames:
                raise RuntimeError("Нет звука")
            path = os.path.join(tempfile.gettempdir(), "tt_rec.wav")
            data = np.concatenate(self.frames)
            with wave.open(path, "wb") as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR)
                f.writeframes(data.tobytes())
            a, b = (self.src.get(), self.dst.get()) if side == "bottom" else (self.dst.get(), self.src.get())
            text = stt(path, a)
            if not text:
                raise RuntimeError("Речь не распознана")
            res = translate(text, a, b, self.online.get())
            self.root.after(0, self.show, side, text, res, a, b)
            speak(res, b, self.online.get())
        except Exception as e:
            self.root.after(0, self.status.set, f"Ошибка: {e}")

    def show(self, side, text, res, a, b):
        if side == "bottom":
            self.bot_text, self.top_text = text, res
        else:
            self.top_text, self.bot_text = text, res
        self.status.set(self.bot_text)
        self.redraw()
        self.last = {"src": a, "dst": b, "text": text, "tr": res, "fav": False,
                     "time": time.strftime("%d.%m.%Y %H:%M")}
        self.hist.insert(0, self.last)
        save_hist(self.hist)

    # действия
    def say(self, text, lang):
        threading.Thread(target=lambda: self.safe(speak, text, lang, self.online.get()),
                         daemon=True).start()

    def safe(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:
            self.root.after(0, self.status.set, f"Ошибка: {e}")

    def copy(self, text):
        self.root.clipboard_clear(); self.root.clipboard_append(text)

    def fav(self):
        if self.last:
            self.last["fav"] = not self.last["fav"]
            save_hist(self.hist)
            self.status.set("★ В избранном" if self.last["fav"] else self.bot_text)

    def clear(self):
        self.top_text = self.bot_text = ""
        self.status.set("Нажмите микрофон")
        self.redraw()

    def swap(self):
        a, b = self.src.get(), self.dst.get()
        self.src.set(b); self.dst.set(a)

    def show_history(self, only_fav):
        w = tk.Toplevel(self.root)
        w.title("Избранное" if only_fav else "История")
        w.geometry("400x500")
        lb = tk.Listbox(w, font=("Segoe UI", 11), activestyle="none")
        lb.pack(fill="both", expand=True)
        items = [h for h in self.hist if h["fav"] or not only_fav]
        for h in items:
            lb.insert("end", f'{"★ " if h["fav"] else ""}{h["time"]}  {h["text"]}  →  {h["tr"]}')

        def pick(_):
            if lb.curselection():
                h = items[lb.curselection()[0]]
                self.bot_text, self.top_text = h["text"], h["tr"]
                self.src.set(h["src"]); self.dst.set(h["dst"])
                self.status.set(h["text"]); self.redraw()
        lb.bind("<Double-Button-1>", pick)

    def download_packs(self):
        a, b = self.src.get(), self.dst.get()
        if not messagebox.askyesno("Офлайн-пакеты",
                                   f"Скачать перевод и голоса для «{a}» и «{b}»? Нужен интернет."):
            return
        self.status.set("Скачиваю офлайн-пакеты…")
        threading.Thread(target=self._download, args=(a, b), daemon=True).start()

    def _download(self, a, b):
        try:
            import argostranslate.package as ap
            ap.update_package_index()
            av = ap.get_available_packages()
            for s, d in ((LANGS[a][0], LANGS[b][0]), (LANGS[b][0], LANGS[a][0])):
                for p in av:
                    if p.from_code == s and p.to_code == d:
                        ap.install_from_path(p.download())
            for l in (a, b):
                v = LANGS[l][2]
                if v:
                    from pathlib import Path
                    from piper.download_voices import download_voice
                    download_voice(v, Path(VOICES))
            get_whisper()
            self.root.after(0, self.status.set, "Офлайн-пакеты установлены ✓")
        except Exception as e:
            self.root.after(0, self.status.set, f"Ошибка загрузки: {e}")


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
