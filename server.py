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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
