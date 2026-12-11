"""
Ferramenta de cortes: acha os melhores trechos de um vídeo e corta em 16:9 ou 9:16,
com legenda opcional. Usada pela página /cortes do site.

Como escolhe os "melhores" trechos (sem IA paga):
- fala mais rápida e animada (palavras por segundo)
- volume mais alto (empolgação, risada, grito)
- palavras de gancho ("gente", "olha", "nossa", perguntas, exclamações)
- evita trechos com muito silêncio
"""
import os
import re
import subprocess

import numpy as np

HOOKS = [
    "gente", "olha", "nossa", "sério", "serio", "mano", "meu deus", "cara", "socorro",
    "verdade", "segredo", "ninguém", "ninguem", "nunca", "sempre", "imagina", "escuta",
    "presta atenção", "você sabia", "voce sabia", "absurdo", "inacreditável", "kkk",
    "chocante", "cuidado", "pior", "melhor", "incrível", "incrivel", "polêmica", "polemica",
]

DURACOES = {"curto": (15, 30), "medio": (30, 60), "longo": (60, 90)}

_model = None


def ler_audio(wav: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", wav, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def transcrever(audio_wav: str):
    """Transcreve em português com tempo de cada palavra. Retorna lista de segmentos."""
    global _model
    from faster_whisper import WhisperModel
    if _model is None:
        _model = WhisperModel(os.environ.get("WHISPER_MODEL", "tiny"), device="cpu", compute_type="int8")
    segs, _ = _model.transcribe(ler_audio(audio_wav), language="pt", word_timestamps=True, vad_filter=True)
    out = []
    for s in segs:
        words = [(w.start, w.end, w.word.strip()) for w in (s.words or []) if w.word.strip()]
        out.append({"start": s.start, "end": s.end, "text": s.text.strip(), "words": words})
    return out


def extrair_audio(video: str, wav: str):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)


def volume_por_segundo(wav: str) -> np.ndarray:
    """Volume de cada segundo, lendo aos poucos (não carrega o áudio inteiro na memória)."""
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", wav, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         stdout=subprocess.PIPE)
    vals = []
    while True:
        buf = p.stdout.read(16000 * 2 * 60)  # 1 minuto por vez
        if not buf:
            break
        a = np.frombuffer(buf[: len(buf) // 32000 * 32000], dtype=np.int16).astype(np.float32)
        if len(a):
            vals.extend(np.sqrt((a.reshape(-1, 16000) ** 2).mean(axis=1)).tolist())
    p.wait()
    if not vals:
        return np.zeros(1)
    rms = np.array(vals)
    top = np.percentile(rms, 95) or 1.0
    return np.clip(rms / top, 0, 1)


def _hook_score(text: str) -> float:
    t = text.lower()
    s = sum(t.count(h) for h in HOOKS) + t.count("?") * 0.7 + t.count("!") * 0.7
    return s


def escolher_trechos(segmentos, volume, qtd=3, duracao="medio"):
    """Retorna lista de (inicio, fim, texto, nota) com os melhores trechos sem sobreposição."""
    dmin, dmax = DURACOES.get(duracao, DURACOES["medio"])
    cands = []
    for i, s in enumerate(segmentos):
        start = s["start"]
        texto, palavras = [], 0
        for j in range(i, len(segmentos)):
            seg = segmentos[j]
            end = seg["end"]
            texto.append(seg["text"])
            palavras += len(seg["words"]) or len(seg["text"].split())
            dur = end - start
            if dur > dmax:
                break
            if dur >= dmin:
                txt = " ".join(texto)
                a, b = int(start), max(int(start) + 1, int(end))
                vol = float(volume[a:b].mean()) if a < len(volume) else 0.0
                silencio = float((volume[a:b] < 0.08).mean()) if a < len(volume) else 1.0
                ritmo = palavras / dur  # palavras por segundo
                gancho = _hook_score(txt) / max(dur / 15, 1)
                # o começo conta mais: os primeiros segundos seguram quem está vendo
                inicio = _hook_score(seg_text_inicio(segmentos, i)) * 0.5
                nota = 0.35 * min(ritmo / 3.0, 1) + 0.30 * vol + 0.25 * min(gancho / 3, 1) \
                    + 0.10 * min(inicio, 1) - 0.4 * silencio
                cands.append((start, end, txt, nota))
    cands.sort(key=lambda c: c[3], reverse=True)
    escolhidos = []
    for c in cands:
        if all(c[1] <= e[0] or c[0] >= e[1] for e in escolhidos):
            escolhidos.append(c)
        if len(escolhidos) >= qtd:
            break
    return sorted(escolhidos, key=lambda c: c[0])


def seg_text_inicio(segmentos, i):
    return segmentos[i]["text"] if i < len(segmentos) else ""


def _ts(t: float) -> str:
    t = max(t, 0)
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def gerar_legenda(segmentos, inicio, fim, formato, caminho):
    """Cria legenda .ass estilo Shorts: 3 palavras por vez, letras grandes com contorno."""
    vertical = formato == "9:16"
    W, H = (1080, 1920) if vertical else (1920, 1080)
    tam, margem = (84, 520) if vertical else (68, 90)
    palavras = [w for s in segmentos for w in s["words"] if w[1] > inicio and w[0] < fim]
    linhas = []
    for k in range(0, len(palavras), 3):
        g = palavras[k:k + 3]
        a, b = g[0][0] - inicio, g[-1][1] - inicio
        txt = " ".join(w[2] for w in g).upper().replace("{", "").replace("}", "")
        linhas.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Main,,0,0,0,,{txt}")
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,DejaVu Sans,{tam},&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,{margem},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(linhas) + "\n")


def cortar(video, inicio, fim, formato, legenda_ass, saida, leve=False):
    # modo leve: 720p e codificação mais rápida (bem mais rápido em servidor fraco)
    W, H = (720, 1280) if leve else (1080, 1920)
    if formato != "9:16":
        W, H = H, W
    if formato == "9:16":
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    else:
        vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2"
    if legenda_ass:
        vf += f",ass={legenda_ass}"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", f"{inicio:.2f}", "-i", video, "-t", f"{fim - inicio:.2f}",
        "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast" if leve else "veryfast", "-crf", "23",
        "-threads", "2",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", saida,
    ], check=True)


def titulo(texto: str) -> str:
    t = re.sub(r"\s+", " ", texto).strip()
    return (t[:70] + "…") if len(t) > 70 else t
