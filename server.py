"""
Servidor do Monteiro Downloads.
Usa o yt-dlp para baixar vídeos do YouTube, TikTok, Instagram, Kwai e outros,
em até 4K, e entrega o arquivo para a pessoa.

Rodar no computador/servidor:  gunicorn -w 2 -t 900 -b 0.0.0.0:$PORT server:app
"""
import os
import shutil
import tempfile
import time
from collections import defaultdict, deque

from flask import Flask, Response, jsonify, request, send_from_directory
import yt_dlp

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)

# ===== MEXA AQUI =====
MAX_DURATION = 2 * 60 * 60        # não baixa vídeos com mais de 2 horas
MAX_PER_MINUTE = 6                # downloads por pessoa (IP) por minuto
COOKIES_FILE = os.environ.get("COOKIES_FILE")  # opcional: cookies.txt se o YouTube pedir login
# =====================

# Cookies colados direto numa variável de ambiente do Render (COOKIES_CONTENT)
if os.environ.get("COOKIES_CONTENT") and not COOKIES_FILE:
    COOKIES_FILE = os.path.join(tempfile.gettempdir(), "cookies.txt")
    with open(COOKIES_FILE, "w") as fh:
        fh.write(os.environ["COOKIES_CONTENT"].replace("\\n", "\n"))

ALLOWED_Q = {"2160", "1440", "1080", "720", "480", "mp3"}
_hits = defaultdict(deque)


def too_many(ip: str) -> bool:
    now = time.time()
    dq = _hits[ip]
    while dq and now - dq[0] > 60:
        dq.popleft()
    if len(dq) >= MAX_PER_MINUTE:
        return True
    dq.append(now)
    return False


def base_opts() -> dict:
    opts = {
        "quiet": True,
        "noplaylist": True,
        "no_warnings": True,
        "socket_timeout": 30,
        # clientes do YouTube que costumam passar pelo bloqueio de servidores
        "extractor_args": {"youtube": {"player_client": ["android_vr", "tv", "web_safari", "mweb"]}},
        "retries": 3,
    }
    if COOKIES_FILE and os.path.exists(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    return opts


def get_url():
    url = (request.args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")) or len(url) > 2000:
        return None
    return url


def nice_error(e: Exception) -> str:
    t = str(e).lower()
    print("ERRO yt-dlp:", str(e)[:500], flush=True)  # aparece nos logs do Render
    if "not a bot" in t or "confirm you" in t or "429" in t:
        return "O YouTube está segurando o servidor agora. Tente de novo em alguns minutos."
    if "private video" in t:
        return "Esse vídeo é privado."
    if "age" in t and ("restricted" in t or "confirm your age" in t):
        return "Esse vídeo tem restrição de idade e não pode ser baixado."
    if "unsupported url" in t:
        return "Esse site ainda não é aceito."
    if "not available" in t or "unavailable" in t:
        return "Vídeo indisponível ou removido."
    return "Não consegui pegar esse vídeo. Confira o link e tente de novo."


@app.get("/")
def home():
    return send_from_directory(BASE, "index.html")


@app.get("/api/info")
def info():
    url = get_url()
    if not url:
        return jsonify(error="Link inválido."), 400
    try:
        with yt_dlp.YoutubeDL(base_opts()) as ydl:
            d = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        return jsonify(error=nice_error(e)), 400
    heights = [f.get("height") for f in d.get("formats") or [] if f.get("height")]
    return jsonify(
        title=d.get("title"),
        uploader=d.get("uploader") or d.get("channel"),
        duration=d.get("duration"),
        thumbnail=d.get("thumbnail"),
        max_height=max(heights) if heights else None,
    )


@app.get("/api/download")
def download():
    if too_many(request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0]):
        return "Muitos downloads seguidos. Espere 1 minuto.", 429
    url = get_url()
    q = request.args.get("q", "1080")
    if not url or q not in ALLOWED_Q:
        return "Link ou qualidade inválida.", 400

    tmp = tempfile.mkdtemp(prefix="md_")
    opts = base_opts()
    opts["outtmpl"] = os.path.join(tmp, "%(title).80B.%(ext)s")
    opts["restrictfilenames"] = True
    opts["match_filter"] = yt_dlp.utils.match_filter_func(f"duration < {MAX_DURATION}")

    if q == "mp3":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        h = int(q)
        # pega o melhor vídeo até a altura escolhida + melhor áudio; se não houver, o melhor que tiver
        # (no TikTok o yt-dlp já prefere a versão sem marca d'água quando ela existe)
        opts["format"] = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
        opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(tmp, ignore_errors=True)
        return nice_error(e), 400

    files = [f for f in os.listdir(tmp) if not f.endswith((".part", ".ytdl"))]
    if not files:
        shutil.rmtree(tmp, ignore_errors=True)
        return "Vídeo muito longo ou não encontrado.", 400

    path = os.path.join(tmp, files[0])
    size = os.path.getsize(path)

    def stream():
        try:
            with open(path, "rb") as fh:
                while chunk := fh.read(1024 * 1024):
                    yield chunk
        finally:
            shutil.rmtree(tmp, ignore_errors=True)  # apaga o arquivo depois de entregar

    mime = "audio/mpeg" if q == "mp3" else "video/mp4"
    return Response(stream(), mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="{files[0]}"',
        "Content-Length": str(size),
    })


# ================= FERRAMENTA DE CORTES (/cortes) =================
import threading  # noqa: E402
import uuid  # noqa: E402

import cortes  # noqa: E402

CORTES_DIR = os.path.join(tempfile.gettempdir(), "cortes")
os.makedirs(CORTES_DIR, exist_ok=True)
JOBS = {}
_fila = threading.Semaphore(1)  # um vídeo por vez, pra não estourar a memória


def senha_ok() -> bool:
    senha = os.environ.get("CORTES_SENHA")
    return not senha or request.headers.get("X-Senha") == senha or request.form.get("senha") == senha


def limpar_antigos():
    agora = time.time()
    for jid, j in list(JOBS.items()):
        if agora - j["criado"] > 3 * 3600:
            shutil.rmtree(os.path.join(CORTES_DIR, jid), ignore_errors=True)
            JOBS.pop(jid, None)


def processar(jid, video, formato, legenda, qtd, duracao, rapido=False):
    job = JOBS[jid]
    pasta = os.path.join(CORTES_DIR, jid)
    with _fila:
        try:
            job.update(status="Lendo o áudio…", progresso=10)
            wav = os.path.join(pasta, "audio.wav")
            cortes.extrair_audio(video, wav)
            volume = cortes.volume_por_segundo(wav)
            if rapido and not legenda:
                segs = []  # modo rápido: pula a transcrição e escolhe pelos momentos mais agitados do som
            else:
                job.update(status="Ouvindo o que você fala (transcrição)…", progresso=25)
                segs = cortes.transcrever(wav)
            if not segs:
                # vídeo sem fala (gameplay, música): escolhe pelos momentos mais agitados do áudio
                segs = [{"start": t, "end": t + 5, "text": "", "words": []} for t in range(0, max(len(volume) - 5, 1), 5)]
            job.update(status="Escolhendo os melhores momentos…", progresso=60)
            trechos = cortes.escolher_trechos(segs, volume, qtd, duracao)
            if not trechos:
                raise RuntimeError("O vídeo é curto demais para esse tamanho de corte.")
            for n, (ini, fim, txt, nota) in enumerate(trechos, 1):
                job.update(status=f"Cortando {n} de {len(trechos)}…", progresso=60 + int(38 * (n - 1) / len(trechos)))
                ass = None
                if legenda:
                    ass = os.path.join(pasta, f"leg{n}.ass")
                    cortes.gerar_legenda(segs, ini, fim, formato, ass)
                nome = f"corte_{n}.mp4"
                cortes.cortar(video, ini, fim, formato, ass, os.path.join(pasta, nome), leve=rapido)
                job["cortes"].append({
                    "arquivo": nome, "inicio": round(ini, 1), "fim": round(fim, 1),
                    "texto": cortes.titulo(txt), "nota": round(nota * 100),
                })
            job.update(status="Pronto!", progresso=100, pronto=True)
        except Exception as e:  # noqa: BLE001
            print("ERRO cortes:", e, flush=True)
            job.update(status=f"Deu erro: {e}", erro=True)
        finally:
            for f in (video, os.path.join(pasta, "audio.wav")):
                try:
                    os.remove(f)
                except OSError:
                    pass


@app.get("/cortes")
def pagina_cortes():
    return send_from_directory(BASE, "cortes.html")


@app.post("/api/cortes")
def criar_corte():
    if not senha_ok():
        return jsonify(error="Senha errada."), 403
    arq = request.files.get("video")
    if not arq:
        return jsonify(error="Envie um vídeo."), 400
    limpar_antigos()
    jid = uuid.uuid4().hex[:12]
    pasta = os.path.join(CORTES_DIR, jid)
    os.makedirs(pasta)
    video = os.path.join(pasta, "original")
    arq.save(video)
    formato = "9:16" if request.form.get("formato") == "9:16" else "16:9"
    legenda = request.form.get("legenda") == "sim"
    qtd = max(1, min(int(request.form.get("qtd", 3) or 3), 10))
    duracao = request.form.get("duracao", "medio")
    rapido = request.form.get("modo", "rapido") == "rapido"
    JOBS[jid] = {"status": "Na fila…", "progresso": 5, "cortes": [], "criado": time.time(),
                 "formato": formato, "pronto": False, "erro": False}
    threading.Thread(target=processar, args=(jid, video, formato, legenda, qtd, duracao, rapido), daemon=True).start()
    return jsonify(id=jid)


@app.get("/api/cortes/<jid>")
def status_corte(jid):
    j = JOBS.get(jid)
    if not j:
        return jsonify(error="Não encontrei esse trabalho (pode ter expirado)."), 404
    return jsonify({k: v for k, v in j.items() if k != "criado"})


@app.get("/api/cortes/<jid>/<nome>")
def baixar_corte(jid, nome):
    if jid not in JOBS or not re.fullmatch(r"corte_\d+\.mp4", nome):
        return "Não encontrado.", 404
    return send_from_directory(os.path.join(CORTES_DIR, jid), nome, as_attachment=request.args.get("baixar") == "1")


import re  # noqa: E402


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
