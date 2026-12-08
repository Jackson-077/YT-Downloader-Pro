#!/usr/bin/env python3
# ==========================================================
# YT Downloader Pro
# Versão: 1.0.14 (Universal Edition - Linux/Windows)
#
# Autor: Jackson Q.
# Downloader gráfico utilizando yt-dlp
# Suporte: Local Binaries (FFmpeg, Deno) para Windows EXE
# ==========================================================

import json
import datetime
import shutil
import os
import sys
import threading
import time
import subprocess
import requests
import re
import io
import hashlib
import queue
import customtkinter as ctk
from tkinter import filedialog, messagebox, simpledialog
from PIL import Image
from io import BytesIO
import zipfile
import tempfile
import webbrowser

# -----------------------------------------------------------
# Atualização do programa via GitHub Releases
# IMPORTANTE: APP_VERSION deve ser igual à tag da release (ex.: tag 1.0.9
# -> APP_VERSION = "1.0.9"). Os scripts de build (.deb / .iss) leem daqui.
# -----------------------------------------------------------
APP_VERSION = "1.0.14"
GITHUB_REPO = "Jackson-077/YT-Downloader-Pro"
GITHUB_API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_LATEST_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"

# Pasta onde o botão "Atualizar componentes" coloca versões novas do yt-dlp
# quando o app está empacotado (.exe/.deb, onde não existe pip).
UPDATES_DIR = os.path.join(os.path.expanduser("~"), ".yt-downloader", "updates")
if getattr(sys, "frozen", False) and os.path.isdir(os.path.join(UPDATES_DIR, "yt_dlp")):
    sys.path.insert(0, UPDATES_DIR)

try:
    from yt_dlp import YoutubeDL
except Exception:
    # Atualização corrompida: descarta e volta para a versão do instalador.
    if UPDATES_DIR in sys.path:
        sys.path.remove(UPDATES_DIR)
    for _m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
        del sys.modules[_m]
    shutil.rmtree(UPDATES_DIR, ignore_errors=True)
    from yt_dlp import YoutubeDL
from yt_dlp.networking.impersonate import ImpersonateTarget
from yt_dlp.postprocessor.common import PostProcessor
from urllib.parse import urlparse, parse_qs


# -----------------------------
# EXE sem console (--windowed): stdout/stderr podem ser None
# -----------------------------
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# No Windows, evita que uma janela preta de console pisque a cada chamada
# do ffmpeg/ffprobe/tasklist quando o programa roda como .exe.
SUBPROCESS_FLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
)


def corrigir_scroll_customtkinter():
    """Corrige o erro que enchia o terminal ao rolar o mouse:
        AttributeError: 'str' object has no attribute 'master'
    O customtkinter recebe, em alguns eventos (lista suspensa do combobox,
    janelas de diálogo), o widget como TEXTO em vez de objeto. Aqui
    convertemos o texto de volta em widget e, se mesmo assim não der,
    simplesmente ignoramos aquele evento de rolagem."""
    try:
        Frame = ctk.CTkScrollableFrame
        if getattr(Frame, "_yt_scroll_patch", False):
            return
        original_valido = Frame._check_if_valid_scroll
        original_roda = Frame._mouse_wheel_all

        def valido(self, widget, *a, **k):
            if isinstance(widget, str):
                try:
                    widget = self.nametowidget(widget)
                except Exception:
                    return False
            try:
                return original_valido(self, widget, *a, **k)
            except AttributeError:
                return False

        def roda(self, event, *a, **k):
            try:
                return original_roda(self, event, *a, **k)
            except Exception:
                return None

        Frame._check_if_valid_scroll = valido
        Frame._mouse_wheel_all = roda
        Frame._yt_scroll_patch = True
    except Exception:
        pass


corrigir_scroll_customtkinter()


# -----------------------------
# UTF-8 Windows
# -----------------------------
AVISOS_YTDLP = []  # últimos avisos do yt-dlp (ajudam a achar a causa real)
# Quantos itens SEGUIDOS o YouTube recusou com "Sign in to confirm you're not a
# bot". Numa playlist, usado para parar cedo (em vez de falhar 100 vezes).
FALHAS_LOGIN = {"seguidas": 0}


class UTF8Logger:

    def debug(self, msg):
        self.safe_print(msg)

    def warning(self, msg):
        try:
            AVISOS_YTDLP.append(str(msg)[:200])
            del AVISOS_YTDLP[:-12]
        except Exception:
            pass
        self.safe_print(msg)

    def error(self, msg):
        try:
            baixo = str(msg).lower()
            if "not a bot" in baixo or "sign in to confirm" in baixo:
                FALHAS_LOGIN["seguidas"] += 1
        except Exception:
            pass
        self.safe_print(msg)

    def safe_print(self, msg):
        try:
            print(str(msg).encode(
                "utf-8",
                "replace"
            ).decode("utf-8"))
        except:
            pass
# -----------------------------
# Configuração de Caminhos para EXE
# -----------------------------
def get_base_path():
    """Retorna o caminho base, seja rodando script ou executável compilado."""
    if getattr(sys, 'frozen', False):
        # Se for um executável compilado (.exe)
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_PATH = get_base_path()


def recurso(nome):
    """Caminho de um arquivo empacotado (ícone etc.), no script ou no EXE."""
    candidatos = []
    if getattr(sys, "_MEIPASS", None):
        candidatos.append(os.path.join(sys._MEIPASS, nome))
    candidatos.append(os.path.join(BASE_PATH, nome))
    candidatos.append(os.path.join(BASE_PATH, "icon", nome))
    for c in candidatos:
        if os.path.isfile(c):
            return c
    return None


def preparar_ambiente():
    """Coloca no PATH as pastas onde ffmpeg/ffprobe/deno podem estar.

    No Windows os binários ficam ao lado do .exe; no Linux o deno instalado
    pelo postinst do .deb fica em /usr/local/bin (ou ~/.deno/bin). Assim o
    yt-dlp os encontra mesmo quando o app é aberto pelo menu (PATH reduzido).
    """
    extras = [BASE_PATH]
    if getattr(sys, "_MEIPASS", None):
        extras.append(sys._MEIPASS)
    # Pasta do usuário (não exige administrador): ~/.yt-downloader/bin
    extras.append(os.path.join(os.path.expanduser("~"), ".yt-downloader", "bin"))
    if sys.platform != "win32":
        extras += ["/usr/local/bin", os.path.expanduser("~/.deno/bin")]
    atual = os.environ.get("PATH", "")
    partes = atual.split(os.pathsep) if atual else []
    novos = [d for d in extras if os.path.isdir(d) and d not in partes]
    os.environ["PATH"] = os.pathsep.join(novos + partes)


preparar_ambiente()


# -----------------------------
# Correção para bug do yt-dlp (ok.ru e similares)
# -----------------------------
def aplicar_patches_yt_dlp():
    """Corrige "the JSON object must be str, bytes or bytearray, not dict".

    Alguns sites (ex.: ok.ru) passaram a enviar certos campos já como objeto
    JSON (dict/list) e não como texto. O extrator do yt-dlp ainda chama
    _parse_json() nesse valor e quebra. Aqui tornamos o _parse_json tolerante:
    se o valor já é dict/list, devolvemos como está. Para qualquer outro
    caso o comportamento original é mantido.
    """
    try:
        from yt_dlp.extractor.common import InfoExtractor

        original = InfoExtractor._parse_json
        if getattr(original, "_yt_patch_tolerante", False):
            return

        def _parse_json_tolerante(self, json_string, video_id, *args, **kwargs):
            if isinstance(json_string, (dict, list)):
                return json_string
            return original(self, json_string, video_id, *args, **kwargs)

        _parse_json_tolerante._yt_patch_tolerante = True
        InfoExtractor._parse_json = _parse_json_tolerante
    except Exception:
        pass


aplicar_patches_yt_dlp()


try:
    # O yt-dlp re-lança DownloadCancelled mesmo com "ignoreerrors": True.
    # Com uma Exception comum, ele engolia o cancelamento e seguia para o
    # próximo item da playlist.
    from yt_dlp.utils import DownloadCancelled as _YDLDownloadCancelled
except Exception:  # versões muito antigas do yt-dlp
    _YDLDownloadCancelled = Exception


class DownloadCancelado(_YDLDownloadCancelled):
    pass


class PlaylistBloqueada(_YDLDownloadCancelled):
    """Levantada para parar a playlist quando o YouTube recusa itens seguidos."""

    def __init__(self, texto=""):
        super().__init__(texto)
        self.texto = texto

    def __str__(self):
        # O DownloadCancelled do yt-dlp devolve sempre a mensagem genérica
        # "The download was cancelled"; precisamos do texto real para o app
        # reconhecer o pedido de login (erro_pede_login) e tentar cookies.
        return self.texto or "Playlist interrompida."


def eh_mix_youtube(url):
    """True para Mix/Rádio automático do YouTube (list=RD...): lista infinita."""
    try:
        lista = parse_qs(urlparse(str(url)).query).get("list", [""])[0]
        return lista.startswith("RD")
    except Exception:
        return False


def rodar_cancelavel(cmd, cancel_event=None, **kwargs):
    """Igual a subprocess.run(check=True, capture_output=True), mas encerra
    o processo (ex.: ffmpeg) assim que o usuário cancelar."""
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs
    )
    while True:
        try:
            saida, erro = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                try:
                    proc.communicate(timeout=5)
                except Exception:
                    pass
                raise DownloadCancelado("Download cancelado pelo usuário.")
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd, saida, erro)
    return subprocess.CompletedProcess(cmd, proc.returncode, saida, erro)


def titulo_seguro(titulo, max_bytes=140):
    """Título pronto para usar LITERALMENTE no outtmpl, cortado em BYTES.

    O Linux limita cada nome de arquivo a 255 bytes (não caracteres).
    Títulos em chinês/japonês/emoji usam 3-4 bytes por caractere, então
    "%(title).100s" (100 caracteres) pode passar de 255 bytes e dar
    "[Errno 36] File name too long".
    """
    from yt_dlp.utils import sanitize_filename
    t = sanitize_filename(str(titulo or "").strip(), restricted=False)
    b = t.encode("utf-8")[:max_bytes]
    t = b.decode("utf-8", "ignore").strip(" .")
    return t.replace("%", "%%") or "video"


def _versao_ytdlp():
    try:
        from yt_dlp.version import __version__
        return __version__
    except Exception:
        return "?"


COMPONENTES = ("yt-dlp", "yt-dlp-ejs", "curl_cffi")


def _versao_pacote(nome):
    try:
        from importlib.metadata import version
        return version(nome)
    except Exception:
        return None


def _versoes_via_python(python_exe):
    """Lê as versões instaladas usando um Python novo (o processo atual
    ainda tem as versões antigas carregadas na memória)."""
    codigo = (
        "import json, importlib.metadata as m\n"
        "r = {}\n"
        f"for n in {list(COMPONENTES)!r}:\n"
        "    try:\n"
        "        r[n] = m.version(n)\n"
        "    except Exception:\n"
        "        r[n] = None\n"
        "print(json.dumps(r))\n"
    )
    try:
        out = subprocess.run(
            [python_exe, "-c", codigo], capture_output=True, text=True,
            timeout=60, creationflags=SUBPROCESS_FLAGS,
        ).stdout.strip()
        return json.loads(out.splitlines()[-1])
    except Exception:
        return {}


def _resumo_versoes(antes, depois):
    """Retorna (mudou, texto) comparando as versões antes/depois."""
    linhas, mudou = [], False
    for nome in COMPONENTES:
        a, d = antes.get(nome), depois.get(nome)
        if a is None and d is None:
            continue
        if d and a != d:
            mudou = True
            linhas.append(f"• {nome}: {a or 'não instalado'}  →  {d}")
        else:
            linhas.append(f"• {nome}: {d or a} (já estava na mais recente)")
    return mudou, "\n".join(linhas)


def atualizar_via_pip(aviso):
    """Execução normal (python/venv): pip install -U dos componentes.
    Retorna {"mudou": bool, "texto": resumo das versões}."""
    antes = {n: _versao_pacote(n) for n in COMPONENTES}
    aviso("Atualizando via pip (pode levar um minuto)...")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U",
             "--disable-pip-version-check", "--no-input", *COMPONENTES],
            capture_output=True, text=True, timeout=900,
            creationflags=SUBPROCESS_FLAGS,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "A atualização demorou demais (mais de 15 minutos). "
            "Confira sua internet e tente de novo.")
    if r.returncode != 0:
        saida = (r.stderr or r.stdout or "").strip()[-500:]
        baixo = saida.lower()
        dica = ""
        if "externally-managed-environment" in baixo:
            dica = ("\n\nEste Python é gerenciado pelo sistema. Rode o "
                    "programa dentro de um venv (python3 -m venv venv) e "
                    "atualize por lá.")
        elif "permission" in baixo or "denied" in baixo:
            dica = ("\n\nSem permissão para gravar no ambiente. Se o app está "
                    "em /opt/yt-downloader, rode no terminal:\n"
                    "sudo /opt/yt-downloader/venv/bin/pip install -U "
                    "yt-dlp yt-dlp-ejs curl_cffi")
        elif any(t in baixo for t in ("connection", "resolution", "timed out",
                                       "network")):
            dica = "\n\nParece problema de internet. Confira a conexão e tente de novo."
        raise RuntimeError(f"O pip falhou:\n{saida}{dica}")
    aviso("Conferindo as versões instaladas...")
    depois = _versoes_via_python(sys.executable)
    mudou, resumo = _resumo_versoes(antes, depois)
    return {"mudou": mudou, "texto": resumo}


def atualizar_via_wheels(aviso):
    """App empacotado (sem pip): baixa o yt-dlp e o yt-dlp-ejs do PyPI
    (wheels puros em Python, conferidos por SHA-256) para UPDATES_DIR.
    Só baixa se houver versão nova. Retorna {"mudou": bool, "texto": ...}."""
    antes = {
        "yt-dlp": _versao_ytdlp() if _versao_ytdlp() != "?" else None,
        "yt-dlp-ejs": _versao_pacote("yt-dlp-ejs"),
    }
    pacotes = ("yt-dlp", "yt-dlp-ejs")
    metas = {}
    for pacote in pacotes:
        aviso(f"Verificando {pacote}...")
        meta = requests.get(f"https://pypi.org/pypi/{pacote}/json", timeout=30)
        meta.raise_for_status()
        dados = meta.json()
        arq = next(
            (u for u in dados["urls"]
             if u.get("packagetype") == "bdist_wheel"
             and u["filename"].endswith("py3-none-any.whl")), None)
        if not arq:
            raise RuntimeError(f"Wheel universal de {pacote} não encontrado.")
        metas[pacote] = (dados["info"]["version"], arq)

    if all(antes.get(p) == metas[p][0] for p in pacotes):
        return {"mudou": False, "texto": "\n".join(
            f"• {p}: {metas[p][0]} (já estava na mais recente)" for p in pacotes)}

    novo_dir = UPDATES_DIR + ".new"
    shutil.rmtree(novo_dir, ignore_errors=True)
    os.makedirs(novo_dir, exist_ok=True)
    try:
        for n, pacote in enumerate(pacotes, 1):
            versao, arq = metas[pacote]
            aviso(f"Baixando {pacote} {versao} ({n}/{len(pacotes)})...")
            bin_ = requests.get(arq["url"], timeout=120)
            bin_.raise_for_status()
            if hashlib.sha256(bin_.content).hexdigest() != arq["digests"]["sha256"]:
                raise RuntimeError(f"SHA-256 de {pacote} não confere.")
            with zipfile.ZipFile(io.BytesIO(bin_.content)) as z:
                z.extractall(novo_dir)
        if not os.path.isdir(os.path.join(novo_dir, "yt_dlp")):
            raise RuntimeError("Pacote do yt-dlp veio incompleto.")
        aviso("Instalando...")
        shutil.rmtree(UPDATES_DIR, ignore_errors=True)
        if os.path.exists(UPDATES_DIR):
            # Arquivo em uso (Windows): põe a pasta velha de lado.
            os.replace(UPDATES_DIR, f"{UPDATES_DIR}.old{int(time.time())}")
        os.replace(novo_dir, UPDATES_DIR)
        for velho in [d for d in os.listdir(os.path.dirname(UPDATES_DIR))
                      if d.startswith("updates.old")]:
            shutil.rmtree(os.path.join(os.path.dirname(UPDATES_DIR), velho),
                          ignore_errors=True)
    finally:
        shutil.rmtree(novo_dir, ignore_errors=True)
    depois = {p: metas[p][0] for p in pacotes}
    mudou, resumo = _resumo_versoes(antes, depois)
    return {"mudou": True, "texto": resumo}


def curl_cffi_disponivel():
    try:
        import curl_cffi  # noqa: F401
        return True
    except Exception:
        return False


def _limpar_erro_ytdlp(msg):
    """Remove o aviso padrão que o yt-dlp cola no fim de erros de extrator
    ("; please report this issue ... Confirm you are on the latest version").
    Esse trecho contém "confirm you", que fazia o app achar que o site
    pedia login e varrer os cookies dos navegadores sem necessidade."""
    texto = re.sub(r"\x1b\[[0-9;]*m", "", str(msg))
    texto = re.sub(r"[;,]?\s*please report this issue.*$", "", texto,
                   flags=re.I | re.S)
    texto = re.sub(r"confirm you are on the latest version.*$", "", texto,
                   flags=re.I | re.S)
    return texto.strip()


def erro_pede_atualizacao(erro):
    """True se o erro é do extrator do yt-dlp (site mudou/yt-dlp velho):
    atualizar os componentes é o caminho certo, não cookies."""
    if erro_pede_login(erro):
        return False
    bruto = str(erro).lower()
    limpo = _limpar_erro_ytdlp(erro).lower()
    termos = ("invalid ciphertext", "no video formats found",
              "unable to extract", "json object must be")
    return any(t in limpo for t in termos) or "please report this issue" in bruto


def erro_pede_login(msg):
    """True se o erro indica login/anti-bot (aí vale tentar cookies)."""
    msg = _limpar_erro_ytdlp(msg).lower()
    termos = (
        "sign in", "confirm you", "not a bot", "cookies",
        "login required", "private video", "age-restricted",
        "confirm your age", "age verification", "inappropriate for some users",
        "log in", "registered users", "authentication", "members only",
        "requires login", "use --cookies",
    )
    return any(t in msg for t in termos)


def diagnostico():
    """Resumo do ambiente (versão do yt-dlp, Deno, curl_cffi, FFmpeg). Ajuda a
    entender por que o mesmo vídeo baixa em um computador e não em outro."""
    try:
        from yt_dlp.version import __version__ as ver
    except Exception:
        ver = "?"
    sim = lambda b: "sim" if b else "NÃO"
    linha = (
        f"yt-dlp {ver} | Deno: {sim(shutil.which('deno'))} | "
        f"curl_cffi: {sim(curl_cffi_disponivel())} | FFmpeg: {sim(shutil.which('ffmpeg'))}"
    )
    if not shutil.which("deno"):
        linha += (
            "\nDeno não encontrado: o YouTube pode bloquear sem ele. "
            "Coloque o deno.exe ao lado do programa ou na pasta "
            "~/.yt-downloader/bin (no Windows: %USERPROFILE%\\.yt-downloader\\bin)."
        )
    return linha


def erro_sem_formato(erro):
    """True se o yt-dlp não achou nenhum formato de mídia utilizável."""
    msg = _limpar_erro_ytdlp(erro).lower()
    return (
        "requested format is not available" in msg
        or "no video formats found" in msg
    )


def mensagem_amigavel(erro):
    """Converte erros técnicos do yt-dlp em explicações claras em português."""
    texto = re.sub(r"\x1b\[[0-9;]*m", "", str(erro)).strip()
    texto = re.sub(r"^(ERROR:\s*)+", "", texto)
    texto = _limpar_erro_ytdlp(texto)
    baixo = texto.lower()

    dicas = [
        (("invalid ciphertext", "no video formats found", "unable to extract"),
         "O site mudou a proteção dos vídeos e esta versão do yt-dlp ainda "
         "não consegue ler. Isso NÃO é problema de login nem de cookies.\n\n"
         "Clique em 'Atualizar componentes', reabra o programa e tente de "
         "novo. Se continuar igual na versão mais nova, o yt-dlp ainda não "
         "suporta esse vídeo/site. O app tenta achar o link do stream na página "
         "sozinho; se não conseguir, dá para colar a URL direta (.m3u8) "
         "copiada do navegador (F12 > Rede)."),
        (("file name too long", "errno 36", "unable to open for writing"),
         "O nome do arquivo ficou longo demais para o sistema (títulos "
         "com chinês/emoji ocupam mais bytes). Isso foi corrigido nesta "
         "versão; se aparecer de novo, escolha uma pasta com caminho mais curto."),
        (("json object must be",),
         "O site mudou o formato dos dados e o extrator do yt-dlp falhou. "
         "Atualize o app/yt-dlp para a versão mais recente."),
        (("requested format is not available",),
         "O YouTube não liberou nenhum formato baixável para ESTE vídeo, "
         "mesmo após tentar vários métodos. Costuma ser algo do próprio "
         "vídeo (exclusivo Premium/membros, DRM, restrição de região ou "
         "idade, live/estreia) ou yt-dlp desatualizado. Se outros vídeos "
         "baixam normalmente, o problema é este vídeo. Atualize o yt-dlp "
         "e, se persistir, tente com cookies.txt."),
        (("unsupported url",),
         "Este link não é suportado. Confira se é o link direto do vídeo."),
        (("getaddrinfo", "name or service not known", "network is unreachable",
          "temporary failure in name resolution", "timed out", "connection refused"),
         "Sem conexão com a internet ou o site está fora do ar."),
        (("http error 451", "unavailable for legal reasons"),
         "O site recusou este link por motivo legal (erro 451). Em geral o "
         "vídeo foi removido ou está bloqueado na sua região. Isso vem do "
         "site, não do app. Abra o link no navegador para confirmar."),
        (("http error 403", "403: forbidden"),
         "O site recusou o acesso (403). Tente novamente em instantes ou atualize o yt-dlp."),
        (("http error 404", "video unavailable", "this video is not available",
          "has been removed", "does not exist"),
         "O vídeo não está mais disponível (removido ou link incorreto)."),
        (("private video",),
         "Este vídeo é privado."),
        (("not available in your country", "geo"),
         "Este vídeo é bloqueado na sua região."),
        (("sign in", "not a bot", "confirm you"),
         "O YouTube pediu login/confirmação anti-robô e não foi possível usar "
         "os cookies de nenhum navegador.\n\n"
         "Entre na sua conta do YouTube pelo Firefox (ou Chrome), feche o "
         "navegador e tente de novo. Se continuar, use um arquivo cookies.txt "
         "(extensão 'Get cookies.txt LOCALLY').\n"
         "Obs.: Chrome/Edge/Brave recentes no Windows costumam não funcionar "
         "(criptografia dos cookies) e precisam estar fechados."),
        (("ffmpeg", "ffprobe"),
         "Problema com o FFmpeg. Verifique se ele está instalado / ao lado do programa."),
        (("no space left", "disk full"),
         "Sem espaço em disco na pasta de destino."),
        (("permission denied",),
         "Sem permissão para gravar na pasta escolhida. Escolha outra pasta."),
    ]
    # Outros sites (não YouTube) que exigem login: aviso claro e genérico.
    if ("youtube" not in baixo and "youtu.be" not in baixo
            and "private video" not in baixo and erro_pede_login(baixo)):
        extra = ""
        if ULTIMOS_ERROS_COOKIES:
            extra = "\n\nTentativas de cookies:\n" + "\n".join(ULTIMOS_ERROS_COOKIES[:4])
        return (
            "Este vídeo exige login no site. Entre na sua conta pelo navegador "
            "(de preferência Firefox, fechado antes) e tente de novo, "
            "ou use um arquivo cookies.txt."
            f"{extra}\n\nDetalhes técnicos:\n{texto[:300]}"
        )

    for termos, dica in dicas:
        if any(t in baixo for t in termos):
            extra = ""
            if ULTIMOS_ERROS_COOKIES and "sign in" in baixo:
                extra = "\n\nTentativas de cookies:\n" + "\n".join(ULTIMOS_ERROS_COOKIES[:4])
            if any(t in baixo for t in ("sign in", "not a bot", "confirm you",
                                        "requested format is not available")):
                extra += f"\n\nDiagnóstico: {diagnostico()}"
                if AVISOS_YTDLP:
                    extra += "\n\nAvisos do yt-dlp:\n" + "\n".join(AVISOS_YTDLP[-5:])
            return f"{dica}{extra}\n\nDetalhes técnicos:\n{texto[:300]}"
    return texto[:800]

LOCK_DIR = os.path.join(os.path.expanduser("~"), ".yt-downloader", "locks")


def _pid_ativo(pid):
    """Verifica se um processo com esse PID ainda está rodando (Windows/Linux/Mac)."""
    if sys.platform == "win32":
        try:
            saida = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}"],
                text=True, stderr=subprocess.DEVNULL,
                creationflags=SUBPROCESS_FLAGS,
            )
            return str(pid) in saida
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True


def reservar_download(url, formato, qualidade, download_folder):
    """Evita que duas instâncias do programa, baixando o MESMO vídeo ao
    mesmo tempo, escrevam por cima do mesmo arquivo (o que corrompe o
    resultado). Retorna (sufixo_arquivo, caminho_do_lock):
      - sufixo_arquivo: "" normalmente, ou " (copia)" se outra instância
        já estiver baixando exatamente este vídeo agora.
      - caminho_do_lock: deve ser removido no finally do download.
    """
    try:
        os.makedirs(LOCK_DIR, exist_ok=True)

        chave = hashlib.md5(
            f"{url}|{formato}|{qualidade}|{download_folder}".encode("utf-8")
        ).hexdigest()
        lock_path = os.path.join(LOCK_DIR, chave + ".lock")

        outra_instancia_ativa = False
        if os.path.exists(lock_path):
            try:
                with open(lock_path, "r", encoding="utf-8") as f:
                    pid_antigo = int(f.read().strip())
                if pid_antigo != os.getpid() and _pid_ativo(pid_antigo):
                    outra_instancia_ativa = True
            except Exception:
                pass

        with open(lock_path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))

        return (" (copia)" if outra_instancia_ativa else ""), lock_path

    except Exception:
        # Se o sistema de trava falhar por qualquer motivo, não deve
        # impedir o download normal — só perdemos a proteção extra.
        return "", None


def liberar_download(lock_path):
    if lock_path and os.path.exists(lock_path):
        try:
            os.remove(lock_path)
        except OSError:
            pass


def get_video_only_url(url):
    """Remove parâmetros de playlist de links do YouTube para vídeo único."""
    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    if ("youtube.com" in parsed.netloc or "youtu.be" in parsed.netloc) and query.get("v"):
        return f"https://www.youtube.com/watch?v={query['v'][0]}"

    return url


# -----------------------------------------------------------
# Contorno para sites cujo extrator do yt-dlp está quebrado
# -----------------------------------------------------------
# Quando o yt-dlp não consegue ler a página ("invalid ciphertext" / "No video
# formats found"), o usuário pode colar a URL direta do stream (.m3u8/.mpd/
# .mp4) copiada do navegador (F12 > Rede). Guardamos aqui o Referer e o
# título da página original, usados no download.
STREAM_CFG = {"referer": "", "titulo": ""}

def _host(url):
    try:
        return (urlparse(str(url).strip()).hostname or "").lower()
    except Exception:
        return ""


def eh_stream_direto(url):
    """True se for uma URL http(s) direta de mídia (.m3u8, .mpd ou .mp4)."""
    try:
        p = urlparse(str(url).strip())
    except Exception:
        return False
    return (p.scheme in ("http", "https")
            and bool(re.search(r"\.(m3u8|mpd|mp4)$", p.path, re.I)))


def titulo_do_link(url):
    """Título legível a partir do último trecho do link (plano B, usado
    quando a página não tem título)."""
    from urllib.parse import unquote
    try:
        trechos = [s for s in urlparse(str(url)).path.split("/") if s]
        trecho = unquote(trechos[-1])
    except Exception:
        return ""
    trecho = re.sub(r"\.(html?|php|aspx?)$", "", trecho, flags=re.I)
    texto = re.sub(r"[-_+]+", " ", trecho).strip()
    return texto[:1].upper() + texto[1:] if texto else ""


def achar_m3u8_no_html(html):
    """Procura no HTML da página a URL .m3u8 principal (a playlist com todas as
    qualidades). O navegador a pede direto do HTML (preload), então ela costuma
    aparecer em texto puro mesmo quando o extrator do yt-dlp não decifra os
    campos do player. Prefere a playlist '_TPL_' e, entre codecs, H.264."""
    if not html:
        return None
    t = (html.replace("\\u0026", "&").replace("\\u003d", "=")
             .replace("\\u002F", "/").replace("\\/", "/").replace("&amp;", "&"))
    achados = re.findall(
        r"https?://[^\s\"'<>\\]+?\.m3u8(?:\?[^\s\"'<>\\]*)?", t)
    vistos = []
    for u in achados:
        if u not in vistos:
            vistos.append(u)
    if not vistos:
        return None

    def prioridade(u):
        pts = 0
        baixo = u.lower()
        if "_TPL_" in u:
            pts += 4          # playlist principal (todas as qualidades)
        if re.search(r"/(master|index|playlist|main)[^/]*\.m3u8", baixo):
            pts += 3          # nomes típicos da playlist principal
        if ".h264." in u:
            pts += 2          # toca em qualquer lugar, sem recodificar
        elif ".av1." in u:
            pts += 1
        # Anúncios, prévias e miniaturas animadas não são o vídeo.
        if re.search(r"(preview|trailer|teaser|thumb|sprite|/ads?/|advert|vast)",
                     baixo):
            pts -= 5
        return -pts

    melhor = sorted(vistos, key=prioridade)[0]
    # Se o único candidato parece anúncio/prévia, é melhor não achar nada
    # (cai na janela manual) do que baixar o arquivo errado.
    return None if prioridade(melhor) > 0 else melhor


def titulo_da_html(html):
    """Título da página (og:title ou <title>), para nomear o arquivo."""
    if not html:
        return ""
    import html as _h
    padroes = (
        r"""<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)""",
        r"""<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:title["']""",
        r"<title[^>]*>([^<]+)</title>",
    )
    for pad in padroes:
        m = re.search(pad, html, re.I)
        if m:
            t = _h.unescape(m.group(1)).strip()
            if t:
                return t[:200]
    return ""


def raiz_do_site(url):
    """https://dominio/ da página (usado como Referer em sites genéricos)."""
    try:
        p = urlparse(str(url).strip())
        return f"{p.scheme}://{p.netloc}/" if p.scheme and p.netloc else ""
    except Exception:
        return ""


def descobrir_stream_pagina(url, opts):
    """Baixa a página (com impressão digital de navegador quando possível) e
    tenta achar a URL do stream nela. Retorna (url_ou_None, titulo_da_pagina)."""
    from yt_dlp.networking import Request
    base = {k: v for k, v in opts.items()
            if k in ("socket_timeout", "force_ipv4", "nocolor", "logger")}
    base.update({"quiet": True, "no_warnings": True})
    tentativas = []
    if curl_cffi_disponivel():
        tentativas.append(
            {"impersonate": ImpersonateTarget.from_str("chrome-133:macos-15")})
    tentativas.append({})
    html = ""
    for ext in tentativas:
        try:
            with YoutubeDL(base) as ydl:
                resp = ydl.urlopen(Request(url, extensions=ext))
                html = resp.read().decode("utf-8", "replace")
            if html:
                break
        except Exception:
            continue
    achado = achar_m3u8_no_html(html)
    titulo = titulo_da_html(html)
    try:
        if achado:
            print(f"[Contorno] Stream achado na página: {achado[:90]}...")
        else:
            print(f"[Contorno] Página lida ({len(html)} bytes), "
                  f"mas nenhuma URL .m3u8 encontrada nela.")
    except Exception:
        pass
    return achado, titulo


def aplicar_titulo_stream(info):
    """Em modo 'URL direta', troca o título genérico (ex.: 'master') pelo
    título da página original."""
    titulo = STREAM_CFG.get("titulo")
    if titulo and isinstance(info, dict):
        info["title"] = titulo


# cookies.txt guardado pelo usuário (só é pedido quando nada mais funciona).
COOKIES_CFG = {"file": ""}

# Motivos pelos quais os navegadores falharam na última varredura. Mostrados
# junto do erro final para ajudar a entender o que fazer.
ULTIMOS_ERROS_COOKIES = []


def _ordem_navegadores():
    """Firefox primeiro no Windows: Chrome/Edge/Brave recentes protegem os
    cookies com criptografia atrelada ao app (app-bound), que o yt-dlp não
    consegue ler. Firefox não tem essa limitação."""
    if sys.platform == "win32":
        return ["firefox", "chrome", "edge", "brave", "vivaldi", "opera"]
    return ["firefox", "chrome", "brave", "edge", "vivaldi", "opera"]


def _motivo_cookie_amigavel(browser, erro):
    """Traduz o erro técnico do yt-dlp para algo que o usuário entenda."""
    nome = browser.capitalize()
    msg = re.sub(r"\s+", " ", str(erro)).strip()
    baixo = msg.lower()
    if "could not find" in baixo:
        return f"{nome}: não encontrado neste computador"
    if "could not copy" in baixo or "database is locked" in baixo or "permission" in baixo:
        return f"{nome}: cookies bloqueados (feche o {nome} por completo, inclusive em segundo plano)"
    if "decrypt" in baixo or "dpapi" in baixo or "app-bound" in baixo or "app bound" in baixo:
        return f"{nome}: criptografia do navegador impede a leitura dos cookies"
    return f"{nome}: {msg[:90]}"


def iter_opts_cookies(opts):
    """Gera, um de cada vez e só quando pedido, cópias de opts usando os
    cookies de cada navegador cujo perfil seja legível e, por último, o
    cookies.txt guardado (se existir).

    É um gerador de propósito: quem usa tenta o download com o primeiro
    resultado e só pede o próximo se aquele navegador não tinha login
    válido. Assim, um Firefox legível mas deslogado não impede o uso do
    Chrome, e a varredura (lenta) pára no primeiro que funcionar.
    Nada é impresso e nenhum erro é mostrado; os motivos das falhas ficam
    em ULTIMOS_ERROS_COOKIES.
    """
    ULTIMOS_ERROS_COOKIES.clear()

    for browser in _ordem_navegadores():
        try:
            teste = opts.copy()
            teste["cookiesfrombrowser"] = (browser,)
            teste["quiet"] = True
            teste["no_warnings"] = True

            with YoutubeDL(teste) as ydl:
                # Força a leitura real dos cookies (e não só a criação do
                # objeto), que é onde erros de perfil/DB bloqueado aparecem.
                ydl.cookiejar
        except Exception as e:
            ULTIMOS_ERROS_COOKIES.append(_motivo_cookie_amigavel(browser, e))
            continue

        o = opts.copy()
        o["cookiesfrombrowser"] = (browser,)
        yield o

    arquivo = COOKIES_CFG.get("file") or ""
    if arquivo and os.path.isfile(arquivo):
        o = opts.copy()
        o.pop("cookiesfrombrowser", None)
        o["cookiefile"] = arquivo
        yield o


# Clientes do YouTube que costumam funcionar SEM login e SEM PO Token. São
# tentados antes de qualquer cookie quando o YouTube bloqueia o acesso padrão.
CLIENTES_SEM_LOGIN = (
    ["android_vr"],
    ["tv_simply"],
    ["web_embedded"],
)


def eh_youtube(url):
    u = str(url).lower()
    return "youtube.com" in u or "youtu.be" in u


def com_clientes(opts, clientes):
    """Cópia de opts forçando outros player_client do YouTube (mantém o
    restante de extractor_args, como o provedor de PO Token)."""
    o = opts.copy()
    ea = {k: dict(v) for k, v in (o.get("extractor_args") or {}).items()}
    yt = ea.setdefault("youtube", {})
    yt["player_client"] = list(clientes)
    o["extractor_args"] = ea
    return o


def extrair_info_com_fallback(ydl_opts, url, **extract_kwargs):
    """Chama ydl.extract_info tentando primeiro sem cookies e, se o site
    pedir login/confirmação (ex.: "Sign in to confirm you're not a bot"
    do YouTube), tenta de novo automaticamente com cookies de algum
    navegador instalado — sem nunca expor esse processo como erro.

    Usado tanto na busca rápida (extract_flat) quanto na busca detalhada,
    para que o mesmo problema não precise ser corrigido em dois lugares.
    """

    opts = ydl_opts.copy()
    opts.pop("cookiesfrombrowser", None)

    try:
        with YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, **extract_kwargs)

    except Exception as primeiro_erro:
        # Só vale a pena tentar cookies se o erro for de autenticação/
        # bloqueio anti-bot. Para outros erros (URL inválida, vídeo
        # removido, etc.) tentar cookies não resolveria nada.
        precisa_login = erro_pede_login(primeiro_erro)

        if not precisa_login:
            raise

        # 1º) Outros clientes do YouTube, sem cookies (não exige que o
        # usuário esteja logado em nenhum navegador).
        if eh_youtube(url):
            for clientes in CLIENTES_SEM_LOGIN:
                try:
                    with YoutubeDL(com_clientes(opts, clientes)) as ydl:
                        return ydl.extract_info(url, **extract_kwargs)
                except Exception:
                    continue

        # 2º) Deixa o yt-dlp escolher livremente entre TODOS os clientes
        # (em vez dos fixados em get_common_opts), ainda sem cookies.
        livre = opts.copy()
        livre.pop("extractor_args", None)
        if "extractor_args" in opts:
            try:
                with YoutubeDL(livre) as ydl:
                    return ydl.extract_info(url, **extract_kwargs)
            except Exception:
                pass

        # 3º) Só agora varre os navegadores (e o cookies.txt guardado) atrás
        # de um login válido, tentando um por vez.
        for o in iter_opts_cookies(opts):
            variantes = [o]
            if "extractor_args" in o:
                sem = o.copy()
                sem.pop("extractor_args", None)
                variantes.append(sem)
            for variante in variantes:
                try:
                    with YoutubeDL(variante) as ydl:
                        return ydl.extract_info(url, **extract_kwargs)
                except Exception:
                    continue

        # Nada funcionou: relata o erro original (mais claro para o
        # usuário do que os erros das tentativas intermediárias).
        raise primeiro_erro


# -----------------------------
# Garantia de Compatibilidade (H.264 + AAC)
# -----------------------------
class EnsureH264AACPP(PostProcessor):
    """Garante que o arquivo .mp4 final seja H.264 (vídeo) + AAC (áudio).

    O YouTube frequentemente só oferece os streams separados em VP9/AV1
    (vídeo) e Opus (áudio). Quando isso acontece, o "merge_output_format":
    "mp4" do yt-dlp apenas troca o CONTÊINER (remux) para .mp4, mas mantém
    os codecs originais dentro dele — resultando em um arquivo .mp4 que
    muitos players/TVs/celulares não conseguem reproduzir.

    Este pós-processador roda depois do download/merge e:
      1) Verifica os codecs reais do arquivo final via ffprobe.
      2) Se já estiverem em H.264 + AAC, não faz nada (0 custo).
      3) Caso contrário, recodifica apenas a trilha necessária (vídeo e/ou
         áudio) com ffmpeg, mantendo a outra em "copy" sempre que possível
         para economizar tempo e preservar qualidade.
    """

    # Cache no nível da classe: a detecção de hardware só precisa
    # rodar uma vez por execução do programa, não a cada vídeo.
    _encoder_cache = None

    def __init__(self, downloader=None, ffmpeg_path="ffmpeg", ffprobe_path="ffprobe",
                 cancel_event=None):
        super().__init__(downloader)
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.cancel_event = cancel_event

    def _detectar_encoder_video(self):
        """Detecta o melhor codificador H.264 disponível: hardware primeiro
        (muito mais rápido que CPU), com fallback para libx264 por software.

        Retorna uma lista de argumentos ffmpeg (ex.: ["-c:v", "h264_nvenc", ...]).
        """

        if EnsureH264AACPP._encoder_cache is not None:
            return EnsureH264AACPP._encoder_cache

        # (encoder, args extras, nome amigável)
        candidatos = [
            ("h264_nvenc", ["-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-b:v", "0"], "NVIDIA NVENC"),
            ("h264_qsv", ["-preset", "faster", "-global_quality", "20"], "Intel Quick Sync"),
            ("h264_videotoolbox", ["-q:v", "55"], "Apple VideoToolbox"),
            ("h264_amf", ["-quality", "speed", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20"], "AMD AMF"),
        ]

        try:
            encoders_disponiveis = subprocess.run(
                [self.ffmpeg_path, "-hide_banner", "-encoders"],
                capture_output=True, text=True, timeout=15,
                creationflags=SUBPROCESS_FLAGS,
            ).stdout.lower()
        except Exception:
            encoders_disponiveis = ""

        for nome_encoder, args_extra, label in candidatos:
            if nome_encoder not in encoders_disponiveis:
                continue

            # Confirma que o encoder realmente funciona nesta máquina
            # (listado no ffmpeg não significa necessariamente que há
            # GPU/driver compatível disponível em tempo de execução).
            teste = subprocess.run(
                [
                    self.ffmpeg_path, "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=black:s=64x64:d=0.1",
                    "-c:v", nome_encoder, "-frames:v", "1", "-f", "null", "-",
                ],
                capture_output=True, text=True, timeout=15,
                creationflags=SUBPROCESS_FLAGS,
            )

            if teste.returncode == 0:
                resultado = ["-c:v", nome_encoder] + args_extra
                EnsureH264AACPP._encoder_cache = (resultado, label)
                return EnsureH264AACPP._encoder_cache

        # Nenhuma GPU utilizável: usa libx264 por software, mas com preset
        # rápido e todos os threads da CPU (em vez do "medium" original,
        # que em vídeos longos de 1h+ demorava demais).
        resultado = [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-threads", "0",
        ]
        EnsureH264AACPP._encoder_cache = (resultado, "CPU (libx264 veryfast)")
        return EnsureH264AACPP._encoder_cache

    def _probe_codec(self, filepath, stream_select):
        cmd = [
            self.ffprobe_path,
            "-v", "error",
            "-select_streams", stream_select,
            "-show_entries", "stream=codec_name",
            "-of", "csv=p=0",
            filepath,
        ]
        resultado = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=SUBPROCESS_FLAGS,
        )
        return resultado.stdout.strip().lower()

    def run(self, info, _forcar_software=False):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise DownloadCancelado("Download cancelado pelo usuário.")

        filepath = info.get("filepath")

        if not filepath or not os.path.exists(filepath):
            return [], info

        # Só nos interessa o resultado final em .mp4 (fluxo de vídeo).
        if not filepath.lower().endswith(".mp4"):
            return [], info

        try:
            vcodec = self._probe_codec(filepath, "v:0")
            acodec = self._probe_codec(filepath, "a:0")
        except Exception as e:
            self.report_warning(
                f"[H.264/AAC] Não foi possível verificar os codecs ({e}). "
                "Mantendo o arquivo como está."
            )
            return [], info

        precisa_video = bool(vcodec) and not vcodec.startswith(("h264", "avc1"))
        precisa_audio = bool(acodec) and not acodec.startswith("aac")

        if not precisa_video and not precisa_audio:
            # Já está no padrão desejado (H.264 + AAC). Nada a fazer.
            return [], info

        self.to_screen(
            f"[H.264/AAC] Ajustando compatibilidade "
            f"(vídeo: {vcodec or '?'} -> "
            f"{'h264' if precisa_video else 'mantido'}, "
            f"áudio: {acodec or '?'} -> "
            f"{'aac' if precisa_audio else 'mantido'})..."
        )

        tmp_path = filepath + ".h264aac.tmp.mp4"

        cmd = [self.ffmpeg_path, "-y", "-i", filepath]

        if precisa_video:
            if _forcar_software:
                args_encoder, label_encoder = [
                    "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "21", "-pix_fmt", "yuv420p", "-threads", "0",
                ], "CPU (libx264 veryfast)"
            else:
                args_encoder, label_encoder = self._detectar_encoder_video()
            self.to_screen(f"[H.264/AAC] Codificando com: {label_encoder}")
            cmd += args_encoder
        else:
            cmd += ["-c:v", "copy"]

        if precisa_audio:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-c:a", "copy"]

        # +faststart move os metadados para o início do arquivo, permitindo
        # início de reprodução mais rápido (importante em navegadores/TVs).
        cmd += ["-movflags", "+faststart", tmp_path]

        try:
            rodar_cancelavel(
                cmd, self.cancel_event,
                creationflags=SUBPROCESS_FLAGS,
            )
        except DownloadCancelado:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
        except subprocess.CalledProcessError as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

            # Se o encoder de hardware falhou nesta execução real (driver
            # desatualizado, VRAM insuficiente, etc.), força libx264 por
            # software numa única nova tentativa antes de desistir do vídeo.
            if precisa_video and not _forcar_software:
                EnsureH264AACPP._encoder_cache = None
                self.to_screen(
                    "[H.264/AAC] Encoder de hardware falhou, tentando por software..."
                )
                return self.run(info, _forcar_software=True)

            self.report_warning(
                f"[H.264/AAC] Falha ao converter, mantendo arquivo original: {e.stderr}"
            )
            return [], info

        os.replace(tmp_path, filepath)
        info["filepath"] = filepath

        return [], info


# -----------------------------
# Configuração da Interface
# -----------------------------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# -----------------------------
# Atualização do programa (GitHub Releases)
# -----------------------------
def parse_versao(txt):
    """'v1.0.9' / '1.0.9' -> (1, 0, 9). Permite comparar versões."""
    nums = re.findall(r"\d+", str(txt))
    return tuple(int(n) for n in nums) or (0,)


def _ext_do_sistema():
    return ".exe" if sys.platform == "win32" else ".deb"


def _headers_github():
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"YT-Downloader-Pro/{APP_VERSION}",
    }


def buscar_ultima_release(timeout=15):
    """Consulta a última release publicada no GitHub.

    Retorna dict: tag, nome, url, sha256 (ou None), notas, pagina.
    Tenta a API (traz o SHA-256 do arquivo); se a API estiver limitada
    (403, comum em redes compartilhadas), usa o redirect de /releases/latest.
    """
    ext = _ext_do_sistema()
    try:
        r = requests.get(GITHUB_API_LATEST, headers=_headers_github(), timeout=timeout)
        if r.status_code == 200:
            d = r.json()
            tag = d["tag_name"]
            asset = next((a for a in d.get("assets", [])
                          if a["name"].lower().endswith(ext)), None)
            if asset is None:
                raise RuntimeError(f"A release {tag} não tem arquivo {ext}.")
            digest = asset.get("digest") or ""
            sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else None
            return {
                "tag": tag,
                "nome": asset["name"],
                "url": asset["browser_download_url"],
                "sha256": sha,
                "notas": (d.get("body") or "").strip(),
                "pagina": d.get("html_url") or GITHUB_RELEASES_PAGE,
            }
    except requests.RequestException:
        pass

    # Fallback sem API: /releases/latest redireciona para /releases/tag/<tag>
    r = requests.get(GITHUB_LATEST_PAGE, headers=_headers_github(),
                     timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    tag = r.url.rstrip("/").rsplit("/", 1)[-1]
    if not re.search(r"\d", tag):
        raise RuntimeError("Não consegui descobrir a última versão no GitHub.")
    nome = f"YT-Downloader-Pro{ext}"
    return {
        "tag": tag,
        "nome": nome,
        "url": f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/{nome}",
        "sha256": None,
        "notas": "",
        "pagina": r.url,
    }


def baixar_arquivo(url, destino, sha256_esperado=None, progresso=None):
    """Baixa url para destino (via .part) e confere o SHA-256 se informado."""
    if not url.startswith("https://github.com/"):
        raise RuntimeError("URL de atualização inesperada; abortando por segurança.")
    h = hashlib.sha256()
    tmp = destino + ".part"
    with requests.get(url, stream=True, timeout=30, headers=_headers_github()) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        feito = 0
        with open(tmp, "wb") as f:
            for bloco in r.iter_content(chunk_size=256 * 1024):
                if not bloco:
                    continue
                f.write(bloco)
                h.update(bloco)
                feito += len(bloco)
                if progresso and total:
                    progresso(feito, total)
    if sha256_esperado and h.hexdigest().lower() != sha256_esperado.lower():
        os.remove(tmp)
        raise RuntimeError("O arquivo baixado está corrompido (SHA-256 não confere).")
    os.replace(tmp, destino)


def env_limpo_para_filho():
    """Ambiente para rodar apt/pkexec ou reabrir o app a partir do binário
    PyInstaller sem herdar as bibliotecas/variáveis internas dele."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


class Downloader:
    def __init__(self):
        self.window = ctk.CTk()
        self.window.title("YT Downloader Pro")
        self.window.geometry("900x850")
        self.window.resizable(True, True)

        # Caminhos e Configurações
        self.download_folder = os.path.join(os.path.expanduser("~"), "Downloads")
        app_dir = os.path.join(os.path.expanduser("~"), ".yt-downloader")
        os.makedirs(app_dir, exist_ok=True)
        
        self.config_file = os.path.join(app_dir, "config.json")
        self.history_file = os.path.join(app_dir, "history.json")

        # Variáveis de Estado
        self.info = None
        self.playlist_info = None
        self.thumbnail = None
        self.tipo_download = "video"  # "video" ou "playlist"
        self.video_url = None
        self.playlist_url = None
        
        self.cancel_event = threading.Event()
        self._ui_queue = queue.Queue()

        self.load_config()
        self.create_widgets()
        self.definir_icone()
        self.window.after(50, self._drenar_fila_ui)
        
        # Verifica binários na inicialização
        self.check_local_binaries()

        # Verifica atualização do programa em segundo plano (só instalado)
        if getattr(sys, "frozen", False):
            self.window.after(4000, lambda: self.verificar_atualizacao_app(silencioso=True))
        
        self.window.mainloop()

    # -----------------------------------------
    # Atualizações de UI vindas de threads (thread-safe)
    # -----------------------------------------
    def ui_after(self, ms, fn):
        """Agenda fn na thread principal do Tk. Chamado de threads de
        trabalho, passa por uma fila (o Tkinter não é thread-safe)."""
        if threading.current_thread() is threading.main_thread():
            return self.window.after(ms, fn)
        self._ui_queue.put(fn)

    def _drenar_fila_ui(self):
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.window.after(50, self._drenar_fila_ui)

    def definir_icone(self):
        try:
            caminho = recurso("icone.png") or recurso("ytdown_icon_192x192.png")
            if caminho:
                from tkinter import PhotoImage
                self._icone = PhotoImage(file=caminho)
                self.window.iconphoto(True, self._icone)
        except Exception:
            pass

    def check_local_binaries(self):
        """Verifica binários locais (Windows) ou do sistema (Linux)."""
        msg = []
        
        # O PATH já inclui a pasta do programa (ver preparar_ambiente), então
        # shutil.which encontra tanto binários locais (EXE) quanto do sistema.
        if shutil.which("ffmpeg"): msg.append("FFmpeg")
        if shutil.which("deno"): msg.append("Deno")
        if not curl_cffi_disponivel(): msg.append("sem curl_cffi")
            
        if msg:
            status_text = f"Pronto. ({' + '.join(msg)})"
            self.ui_after(1000, lambda: self.status_label.configure(text=status_text))

    def create_widgets(self):
        # Título Principal
        title = ctk.CTkLabel(self.window, text="YT Downloader Pro", font=("Arial", 28, "bold"))
        title.pack(pady=10)

        # Área com rolagem
        self.main_frame = ctk.CTkScrollableFrame(self.window, width=850, height=750)
        self.main_frame.pack(padx=10, pady=10, fill="both", expand=True)

        # Campo de URL
        self.url_entry = ctk.CTkEntry(self.main_frame, width=700, placeholder_text="Cole aqui a URL do vídeo ou playlist...")
        self.url_entry.pack(pady=10)
         
        self.search_btn = ctk.CTkButton(self.main_frame, text="Buscar informações", command=self.start_info_thread)
        self.search_btn.pack(pady=5)

        # Botões auxiliares
        frame_botoes = ctk.CTkFrame(self.main_frame)
        frame_botoes.pack(pady=10)

        self.clear_btn = ctk.CTkButton(frame_botoes, text="Limpar URL", width=150, command=self.clear_url)
        self.clear_btn.grid(row=0, column=0, padx=10)

        self.open_folder_btn = ctk.CTkButton(frame_botoes, text="Abrir Pasta", width=150, command=self.open_download_folder)
        self.open_folder_btn.grid(row=0, column=1, padx=10)

        self.help_btn = ctk.CTkButton(frame_botoes, text="Ajuda", width=150, command=self.show_help)
        self.help_btn.grid(row=0, column=2, padx=10)

        self.update_btn = ctk.CTkButton(
            frame_botoes, text="Atualizar componentes", width=200,
            fg_color="#6b4f1d", hover_color="#85631f",
            command=self.atualizar_componentes)
        self.update_btn.grid(row=1, column=0, columnspan=3, pady=(10, 0))

        self.app_update_btn = ctk.CTkButton(
            frame_botoes, text=f"Verificar atualização do programa (v{APP_VERSION})",
            width=330, fg_color="#1d4f6b", hover_color="#1f6385",
            command=self.verificar_atualizacao_app)
        self.app_update_btn.grid(row=2, column=0, columnspan=3, pady=(10, 0))

        # Exibição de Informações
        self.thumb_label = ctk.CTkLabel(self.main_frame, text="")
        self.thumb_label.pack(pady=10)

        self.title_label = ctk.CTkLabel(self.main_frame, text="Título:", wraplength=760, justify="left", font=("Arial", 14, "bold"))
        self.title_label.pack()

        self.channel_label = ctk.CTkLabel(self.main_frame, text="Canal:")
        self.channel_label.pack()

        self.duration_label = ctk.CTkLabel(self.main_frame, text="Duração:")
        self.duration_label.pack()

        # Opções de Formato e Qualidade
        self.format_var = ctk.StringVar(value="mp4")
        
        frame_opcoes = ctk.CTkFrame(self.main_frame)
        frame_opcoes.pack(pady=15)

        ctk.CTkRadioButton(frame_opcoes, text="Vídeo MP4", variable=self.format_var, value="mp4").grid(row=0, column=0, padx=20)
        ctk.CTkRadioButton(frame_opcoes, text="Áudio MP3", variable=self.format_var, value="mp3").grid(row=0, column=1, padx=20)

        ctk.CTkLabel(self.main_frame, text="Qualidade").pack(pady=(10, 0))
        self.quality_combo = ctk.CTkComboBox(self.main_frame, width=200, values=["Melhor", "2160p (4K)", "1440p", "1080p", "720p", "480p", "360p"])
        self.quality_combo.set("Melhor")
        self.quality_combo.pack(pady=5)

        # Pasta de Destino
        ctk.CTkButton(self.main_frame, text="Escolher Pasta", command=self.choose_folder).pack(pady=10)
        self.folder_label = ctk.CTkLabel(self.main_frame, text=self.download_folder, wraplength=700, text_color="gray")
        self.folder_label.pack()

        # Progresso e Status
        self.progress_bar = ctk.CTkProgressBar(self.main_frame, width=600)
        self.progress_bar.pack(pady=20)
        self.progress_bar.set(0)

        self.status_label = ctk.CTkLabel(self.main_frame, text="Pronto.")
        self.status_label.pack()

        # Botão de Download
        self.download_btn = ctk.CTkButton(self.main_frame, text="BAIXAR", width=250, height=45, font=("Arial", 16, "bold"), command=self.start_download)
        self.download_btn.pack(pady=(20, 5))

        self.cancel_btn = ctk.CTkButton(
            self.main_frame, text="Cancelar download", width=250, height=32,
            fg_color="gray40", hover_color="#8b2d2d", state="disabled",
            command=self.cancel_download,
        )
        self.cancel_btn.pack(pady=(0, 20))

    # -----------------------------------------
    # Lógica de Informações
    # -----------------------------------------
    def get_common_opts(self):

        opts = {

            "quiet": True,
            "no_warnings": False,
            "socket_timeout": 60,
            "nocolor": True,
            "retries": 10,
            "fragment_retries": 10,
            # Links de mídia do YouTube expiram rapidamente. Arquivos .part
            # antigos não devem ser retomados, pois o servidor responde 403
            # ao receber a requisição Range com a URL expirada.
            "continuedl": False,
            "nopart": True,
            # O YouTube pode recusar a conexão IPv6 de alguns provedores,
            # mesmo quando a página e os metadados são carregados normalmente.
            "force_ipv4": True,
            # Usa uma impressão digital real de navegador (curl_cffi), em vez
            # de apenas alterar o texto do User-Agent. Isso reduz erros 403
            # causados pela validação anti-bot do YouTube.
            "logger": UTF8Logger(),
        }

        # Só usa impersonate se o curl_cffi estiver disponível (no EXE/.deb
        # empacotado ele precisa ter sido incluído). Sem ele, o yt-dlp
        # falharia com "Impersonate target not available".
        if curl_cffi_disponivel():
            opts["impersonate"] = ImpersonateTarget.from_str("chrome-133:macos-15")

        # Stream direto copiado do navegador (contorno para extrator quebrado):
        # o CDN costuma exigir o Referer/Origin do site de origem.
        if STREAM_CFG.get("referer"):
            _ref = STREAM_CFG["referer"]
            _p = urlparse(_ref)
            opts["http_headers"] = {
                "Referer": _ref,
                "Origin": f"{_p.scheme}://{_p.netloc}",
            }

        # Nomes de arquivo seguros no Windows (remove : ? " etc.).
        if sys.platform == "win32":
            opts["windowsfilenames"] = True


        opts["remote_components"] = [
            "ejs:github"
        ]

        # Provedor de PO Token. O YouTube passou a exigir esse token para
        # liberar algumas URLs de áudio/vídeo; sem ele o servidor retorna 403.
        # O caminho é relativo ao aplicativo para não depender de ~/. 
        pot_server_home = os.path.join(
            BASE_PATH,
            ".tools",
            "bgutil-ytdlp-pot-provider",
            "server",
        )
        # A implementação Deno do provedor é TypeScript.
        if os.path.isfile(os.path.join(pot_server_home, "src", "generate_once.ts")):
            opts["extractor_args"] = {
                "youtube": {
                    # "mweb" primeiro (usa o PO Token do provedor local),
                    # mas com "tv" e "web_safari" como alternativas — esses
                    # dois raramente são bloqueados pelo "confirm you're
                    # not a bot" mesmo sem PO Token/cookies.
                    "player_client": ["mweb", "tv", "web_safari"],
                },
                "youtubepot-bgutilscript": {
                    "server_home": [pot_server_home],
                },
            }


        if sys.platform == "win32":

            ffmpeg = os.path.join(
                BASE_PATH,
                "ffmpeg.exe"
            )

            if os.path.exists(ffmpeg):

                opts["ffmpeg_location"] = ffmpeg


        # NÃO coloca cookie aqui direto
        # tenta primeiro sem cookie


        return opts



    def start_info_thread(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Informe uma URL.")
            return
        
        # Descarta resultados antigos para não baixar o vídeo errado caso
        # esta nova busca falhe.
        self.reset_ui_state()
        self.search_btn.configure(state="disabled")
        self.status_label.configure(text="Buscando informações...")
        threading.Thread(target=self.get_info, args=(url,), daemon=True).start()

    def get_info(self, url, _retry=False, _stream=False):
        try:
            ydl_opts_fast = self.get_common_opts()
            ydl_opts_fast.update({
                "skip_download": True,
                "extract_flat": True,
                # Para identificar uma playlist basta ler o primeiro item.
                # Consultar os 100 itens de um Mix antes de o usuário decidir
                # baixar apenas o vídeo dispara muitas chamadas ao YouTube e
                # pode provocar bloqueio HTTP 403 na mídia logo em seguida.
                "playlistend": 1,
            })

            info_raw = extrair_info_com_fallback(
                ydl_opts_fast, url, download=False
            )

            query = parse_qs(urlparse(url).query)

            # A URL possui parâmetro list=
            is_playlist_url = "list" in query

            entries = info_raw.get("entries") or []

            # Alguns tipos de playlist do YouTube retornam entries vazio.
            # Nesse caso consultamos diretamente a playlist.
            if is_playlist_url and not entries:
                playlist_url = f"https://www.youtube.com/playlist?list={query['list'][0]}"

                playlist_info = extrair_info_com_fallback(
                    ydl_opts_fast, playlist_url, download=False
                )

                if playlist_info:
                    info_raw = playlist_info
                    entries = info_raw.get("entries") or []

            # Quantidade total (limitada a 100). Dá prioridade ao total que
            # o YouTube informa, pois acima só carregamos o primeiro item.
            total_videos = (
                info_raw.get("playlist_count")
                or info_raw.get("n_entries")
                or len(entries)
                or 0
            )

            total_videos = min(total_videos, 100)

            # Salva para a interface
            info_raw["video_count"] = total_videos

            is_real_playlist = (
                is_playlist_url
                or info_raw.get("_type") == "playlist"
                or total_videos > 1
            )

            if is_real_playlist:

                self.playlist_info = info_raw
                self.playlist_url = url

                escolha = self.show_playlist_dialog()

                if escolha == "cancelar":
                    self.reset_ui_state()
                    return

                if escolha.startswith("playlist"):

                    self.tipo_download = "playlist"

                    if "mp3" in escolha:
                        self.ui_after(
                            0,
                            lambda: self.format_var.set("mp3")
                        )
                    else:
                        self.ui_after(
                            0,
                            lambda: self.format_var.set("mp4")
                        )

                    self.update_ui_playlist(info_raw)
                    return

                else:
                    # Usuário escolheu baixar apenas o vídeo atual
                    self.tipo_download = "video"
                    self.video_url = get_video_only_url(url)

            else:

                self.tipo_download = "video"
                self.video_url = get_video_only_url(url)

                # Vídeo único já extraído por completo na busca rápida:
                # reaproveita e evita uma segunda requisição ao site.
                if (info_raw.get("formats") and info_raw.get("title")
                        and info_raw.get("_type", "video") == "video"
                        and self.video_url == url):
                    aplicar_titulo_stream(info_raw)
                    self.info = info_raw
                    self.ui_after(0, lambda: self.update_ui_video(self.info))
                    return

            self.fetch_video_details(self.video_url)

        except Exception as e:
            # Captura a mensagem agora: a variável "e" deixa de existir ao
            # sair do except e a lambda roda depois, na thread principal.
            # Extrator do site quebrado (ex.: erro "invalid ciphertext"):
            # procura a URL do stream (.m3u8) na própria página e, se não
            # achar, pede a URL copiada do navegador. Vale para qualquer site
            # (o YouTube tem tratamento próprio).
            if (not _stream and not eh_stream_direto(url)
                    and not eh_youtube(url)
                    and not erro_pede_login(e) and erro_pede_atualizacao(e)):
                self.ui_after(0, lambda: self.status_label.configure(
                    text="Procurando o link do stream na página..."))
                novo, titulo_pag = descobrir_stream_pagina(
                    url, self.get_common_opts())
                if not novo:
                    # Não achou sozinho: pede a URL copiada do navegador.
                    novo = self.perguntar_url_stream(url)
                if novo:
                    STREAM_CFG["referer"] = raiz_do_site(url)
                    STREAM_CFG["titulo"] = titulo_pag or titulo_do_link(url)
                    self.ui_after(0, lambda: self.status_label.configure(
                        text="Tentando com a URL direta do stream..."))
                    self.get_info(novo, _stream=True)
                    return
                # Cancelou: segue para a mensagem de erro normal abaixo.

            if not _retry and erro_pede_login(e):
                # Navegadores já foram varridos sem sucesso: pede o login.
                if self.perguntar_cookies_txt(e):
                    self.ui_after(0, lambda: self.status_label.configure(
                        text="Tentando novamente com o login..."))
                    self.get_info(url, _retry=True)
                else:
                    self.ui_after(0, lambda: self.status_label.configure(
                        text="Login necessário para este vídeo."))
                return

            erro = mensagem_amigavel(e)
            self._mostrar_erro(
                "Erro ao obter informações:", erro,
                oferecer_atualizar=erro_pede_atualizacao(e))

            self.ui_after(
                0,
                lambda: self.status_label.configure(
                    text="Erro ao carregar."
                )
            )

        finally:
            self.ui_after(
                0,
                lambda: self.search_btn.configure(
                    state="normal"
                )
            )
    
    def fetch_video_details(self, url):

        try:

            ydl_opts = self.get_common_opts()

            ydl_opts.update({
                "skip_download": True,
                "noplaylist": True,
            })

            self.info = extrair_info_com_fallback(
                ydl_opts, url, download=False
            )
            aplicar_titulo_stream(self.info)

            self.ui_after(
                0,
                lambda: self.update_ui_video(self.info)
            )


        except Exception as e:

            raise e

    def update_ui_video(self, info):
        title = info.get("title", "Desconhecido")
        uploader = info.get("uploader") or info.get("uploader_id") or "Desconhecido"
        duration = info.get("duration", 0)
        thumb_url = info.get("thumbnail")

        if duration:
            try:
                duration = int(float(duration))
                m, s = divmod(duration, 60)
                h, m = divmod(m, 60)
                tempo = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
            except:
                tempo = "N/A"
        else:
            tempo = "N/A"

        self.title_label.configure(text=f"Título: {title}")
        self.channel_label.configure(text=f"Canal: {uploader}")
        self.duration_label.configure(text=f"Duração: {tempo}")
        self.status_label.configure(text="Vídeo carregado.")
        
        if thumb_url:
            threading.Thread(target=self.load_thumbnail, args=(thumb_url,), daemon=True).start()
        else:
            self.thumb_label.configure(image="", text="🎥", font=("Arial", 50))

    def update_ui_playlist(self, info):
        title = info.get("title", "Playlist")

        # Usa a quantidade calculada em get_info()
        count = info.get(
            "video_count",
            len(info.get("entries", []))
        )

        self.title_label.configure(
            text=f"Playlist: {title}"
        )

        self.channel_label.configure(
            text=f"Vídeos encontrados: {count} (Máximo de 100 processados)"
        )

        self.duration_label.configure(
            text="Pronto para baixar a playlist."
        )

        self.status_label.configure(
            text="Playlist carregada."
        )

        self.thumb_label.configure(
            image="",
            text="📚",
            font=("Arial", 50)
        )
    
    def load_thumbnail(self, url):
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"}
            response = requests.get(url, timeout=10, headers=headers)
            img_data = Image.open(BytesIO(response.content)).convert("RGB")
            img_data.thumbnail((400, 225))
            
            self.thumbnail = ctk.CTkImage(light_image=img_data, dark_image=img_data, size=(400, 225))
            self.ui_after(0, lambda: self.thumb_label.configure(image=self.thumbnail, text=""))
        except:
            self.ui_after(0, lambda: self.thumb_label.configure(image="", text="🖼️", font=("Arial", 50)))

    def show_playlist_dialog(self):
        resultado = "cancelar"
        dialog_done = threading.Event()
        dialog = None

        def set_result(res):
            nonlocal resultado
            resultado = res
            if dialog:
                dialog.destroy()
            dialog_done.set()

        def on_close():
            set_result("cancelar")

        def create_dialog():
            nonlocal dialog
            dialog = ctk.CTkToplevel(self.window)
            dialog.title("Playlist detectada")
            dialog.geometry("450x520")
            dialog.resizable(False, False)
            dialog.transient(self.window)
            dialog.grab_set()
            dialog.protocol("WM_DELETE_WINDOW", on_close)

            title = self.playlist_info.get("title", "Sem título")
            count = (
                self.playlist_info.get("video_count")
                or len(self.playlist_info.get("entries") or [])
            )

            ctk.CTkLabel(dialog, text=" Playlist detectada", font=("Arial", 22, "bold")).pack(pady=(20, 10))
            ctk.CTkLabel(dialog, text=f"Título: {title}", wraplength=400, font=("Arial", 14)).pack(pady=5)
            ctk.CTkLabel(dialog, text=f"Vídeos: {count} (Máximo 100 processados)", text_color="orange").pack(pady=5)
            if eh_mix_youtube(self.playlist_url):
                ctk.CTkLabel(
                    dialog,
                    text=("⚠ Este é um Mix automático do YouTube (lista "
                          "infinita). Baixar o Mix inteiro é lento e o "
                          "YouTube costuma pedir login. Para só o vídeo do "
                          "link, use \"Baixar apenas este vídeo\"."),
                    wraplength=400, text_color="#e0a030",
                ).pack(pady=5)

            ctk.CTkButton(dialog, text="Baixar Playlist Completa (MP4)", width=320, height=45, fg_color="#1f538d", font=("Arial", 14, "bold"), command=lambda: set_result("playlist_mp4")).pack(pady=10)
            ctk.CTkButton(dialog, text="Baixar Playlist Completa (MP3)", width=320, height=45, fg_color="#2c6e49", font=("Arial", 14, "bold"), command=lambda: set_result("playlist_mp3")).pack(pady=5)
            ctk.CTkButton(dialog, text="Baixar apenas este vídeo", width=320, height=40, command=lambda: set_result("video")).pack(pady=10)
            ctk.CTkButton(dialog, text="Cancelar", width=320, height=40, fg_color="gray40", command=on_close).pack(pady=10)

        self.ui_after(0, create_dialog)
        dialog_done.wait()
        return resultado

    # -----------------------------------------
    # Lógica de Download
    # -----------------------------------------
    def start_download(self):
        if getattr(self, "_atualizando", False):
            messagebox.showwarning(
                "Aviso", "Os componentes estão sendo atualizados. "
                "Aguarde terminar para baixar.")
            return
        if self.tipo_download == "video" and not self.info:
            messagebox.showwarning("Aviso", "Busque as informações primeiro.")
            return
        if self.tipo_download == "playlist" and not self.playlist_info:
            messagebox.showwarning("Aviso", "Busque as informações primeiro.")
            return

        if not self.check_ffmpeg():
            return

        self.cancel_event.clear()
        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.progress_bar.set(0)
        self.status_label.configure(text="Iniciando download...")
        
        threading.Thread(target=self.run_download, daemon=True).start()

    def cancel_download(self):
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_label.configure(text="Cancelando...")

    _CHAVES_ACESSO = ("extractor_args", "cookiesfrombrowser", "cookiefile")

    def _delta_acesso(self, o):
        return {k: o.get(k) for k in self._CHAVES_ACESSO}

    def _aplicar_acesso(self, o, delta):
        o = o.copy()
        for k in self._CHAVES_ACESSO:
            if delta.get(k) is None:
                o.pop(k, None)
            else:
                o[k] = delta[k]
        return o

    def _baixar_youtube_dl(self, opts, url, formato, preferido=None):
        """Baixa com yt-dlp tentando primeiro SEM cookies (mais rápido e
        não mexe nos navegadores). Só busca cookies de sessão se o próprio
        site pedir login/confirmação de que não é um robô — e, mesmo
        assim, em silêncio, sem mostrar isso como erro."""

        def _run(o):
            FALHAS_LOGIN["seguidas"] = 0
            with YoutubeDL(o) as ydl:
                if formato == "mp4":
                    ydl.add_post_processor(
                        EnsureH264AACPP(
                            downloader=ydl,
                            ffmpeg_path=self.get_ffmpeg_binary(),
                            ffprobe_path=self.get_ffprobe_binary(),
                            cancel_event=self.cancel_event,
                        ),
                        when="after_move",
                    )
                ydl.download([url])

        base = opts.copy()
        base.pop("cookiesfrombrowser", None)

        def _sem_restricao(o):
            # Deixa o yt-dlp escolher livremente entre TODOS os clientes do
            # YouTube, em vez de fixar mweb/tv/web_safari.
            o = o.copy()
            o.pop("extractor_args", None)
            return o

        # Em playlist, repete primeiro o método (cookies/cliente) que já
        # funcionou no item anterior, em vez de refazer toda a escada.
        if preferido is not None:
            try:
                _run(self._aplicar_acesso(base, preferido))
                return preferido
            except Exception:
                if self.cancel_event.is_set():
                    raise

        try:
            _run(base)
            return self._delta_acesso(base)
        except Exception as primeiro_erro:
            if self.cancel_event.is_set():
                raise

            sem_formato = erro_sem_formato(primeiro_erro)
            if not (sem_formato or erro_pede_login(primeiro_erro)):
                raise

            def alternativas():
                """Ordem: sem cookies (outros clientes) -> varre navegadores
                -> cookies.txt guardado. Cada item é (aviso, opts); opts None
                só atualiza o aviso (antes de uma etapa demorada)."""
                msg_outro = "O site bloqueou o acesso. Tentando outro método..."
                clientes = []
                if eh_youtube(url):
                    clientes = [(msg_outro, com_clientes(base, c))
                                for c in CLIENTES_SEM_LOGIN]

                if sem_formato:
                    # Falha costuma ser transitória: repete (com clientes livres).
                    yield "YouTube não liberou os formatos. Tentando de novo...", _sem_restricao(base)
                    yield from clientes
                else:
                    yield from clientes
                    if "extractor_args" in base:
                        yield msg_outro, _sem_restricao(base)

                yield "Procurando login salvo nos navegadores...", None
                for o in iter_opts_cookies(base):
                    yield "Tentando com o login do navegador...", o
                    if "extractor_args" in o:
                        yield "Tentando com o login do navegador...", _sem_restricao(o)

            for aviso, alt in alternativas():
                if self.cancel_event.is_set():
                    raise primeiro_erro
                self.ui_after(
                    0, lambda t=aviso: self.status_label.configure(text=t)
                )
                if alt is None:
                    continue
                if sem_formato:
                    time.sleep(1.5)
                try:
                    _run(alt)
                    return self._delta_acesso(alt)
                except Exception:
                    if self.cancel_event.is_set():
                        raise
                    continue

            raise primeiro_erro

    def _baixar_playlist(self, opts, url, formato, sufixo):
        """Baixa a playlist item a item, cada um pelo MESMO caminho do vídeo
        individual (com cookies/outros clientes quando o YouTube recusa).

        Antes o yt-dlp percorria a lista sozinho com ignoreerrors: se o
        YouTube recusasse os itens (anti-robô), todos falhavam em silêncio e
        o app nunca usava as alternativas."""
        self.ui_after(0, lambda: self.status_label.configure(
            text="Lendo a lista de vídeos..."))
        info_opts = self.get_common_opts()
        info_opts.update({
            "skip_download": True,
            "extract_flat": "in_playlist",
            "noplaylist": False,
            "playlistend": 100,
        })
        info = extrair_info_com_fallback(info_opts, url, download=False)
        entradas = [e for e in ((info or {}).get("entries") or []) if e]
        if not entradas:
            # Não é uma lista: baixa como vídeo único.
            self._baixar_youtube_dl(opts, url, formato)
            return

        pasta = titulo_seguro(info.get("title") or "Playlist", 60)
        total = len(entradas)
        ok, falhas, seguidas, preferido = 0, [], 0, None

        for i, e in enumerate(entradas, 1):
            if self.cancel_event.is_set():
                raise DownloadCancelado("Download cancelado pelo usuário.")
            vid = e.get("id")
            item_url = (f"https://www.youtube.com/watch?v={vid}"
                        if vid and eh_youtube(url)
                        else (e.get("url") or e.get("webpage_url")))
            if not item_url:
                continue

            self._prefixo_item = f"[{i}/{total}] "
            self.ui_after(0, lambda t=f"Item {i} de {total}...":
                          self.status_label.configure(text=t))
            o = opts.copy()
            o.pop("ignoreerrors", None)
            o.pop("playlistend", None)
            o.update({
                "noplaylist": True,
                "outtmpl": os.path.join(
                    self.download_folder, pasta,
                    f"{i:03d} - %(title).45s{sufixo}.%(ext)s"),
            })
            try:
                preferido = self._baixar_youtube_dl(o, item_url, formato, preferido)
                ok += 1
                seguidas = 0
            except Exception as err:
                if self.cancel_event.is_set():
                    raise
                msg = str(err).lower()
                if any(t in msg for t in (
                        "no space left", "permission denied",
                        "unable to open for writing", "file name too long")):
                    raise
                falhas.append(vid or item_url)
                seguidas += 1
                if seguidas >= 3:
                    break  # o YouTube recusou 3 seguidos mesmo com as alternativas

        self._prefixo_item = ""
        if ok == 0:
            raise RuntimeError(
                "Nenhum item da playlist foi baixado. O YouTube recusou os "
                "vídeos (verificação anti-robô) mesmo com cookies e outros "
                "métodos. Entre na sua conta pelo Firefox, feche-o e tente "
                "de novo, ou use um cookies.txt.")
        if falhas or ok < total:
            self._resumo_playlist = (
                f"{ok} de {total} vídeos baixados."
                + (f"\nNão baixaram: {', '.join(falhas[:10])}" if falhas else "")
                + ("\nParei após 3 falhas seguidas." if seguidas >= 3 else ""))

    def run_download(self, _retry=False):
        lock_path = None
        try:
            formato = self.format_var.get()
            qualidade = self.quality_combo.get()
            url = self.playlist_url if self.tipo_download == "playlist" else self.video_url
           
            # Protege contra a mesma URL sendo baixada ao mesmo tempo por
            # duas instâncias do programa (o que corromperia o arquivo).
            sufixo_duplicata, lock_path = reservar_download(
                url, formato, qualidade, self.download_folder
            )

            if sufixo_duplicata:
                self.ui_after(
                    0,
                    lambda: self.status_label.configure(
                        text="Este vídeo já está sendo baixado em outra janela. Salvando como cópia..."
                    )
                )

            opts = self.get_common_opts()
            self._arquivo_em_andamento = None
            self._itens_ok = 0
            self._prefixo_item = ""
            self._resumo_playlist = ""
            FALHAS_LOGIN["seguidas"] = 0
            opts.update({
                "progress_hooks": [self.update_progress_hook],
                # Garantem o cancelamento também entre itens da playlist
                # e entre etapas de conversão (ex.: ffmpeg do MP3).
                "postprocessor_hooks": [self._checar_cancelamento_hook],
                "match_filter": self._match_filter_cancelavel,
            })

            # Configurações de Formato
            if formato == "mp3":
                opts.update({
                    "format": "bestaudio/best",
                    "postprocessors": [{
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }],
                })
            else:  # mp4
                m_res = re.match(r"(\d+)p", qualidade)
                res = m_res.group(1) if m_res else None

                # Prioriza vídeo H.264 (avc1) + áudio AAC (mp4a) nativos do
                # YouTube sempre que existirem para essa resolução — assim
                # evitamos recodificação desnecessária. Se não existirem
                # (comum em 1440p/4K, que costuma vir apenas em VP9/AV1),
                # caímos para o melhor disponível; o EnsureH264AACPP cuida
                # de recodificar apenas quando for realmente preciso.
                if res:
                    opts["format"] = (
                        f"bestvideo[vcodec^=avc1][height<={res}]+bestaudio[acodec^=mp4a]/"
                        f"bestvideo[height<={res}]+bestaudio/"
                        f"best[height<={res}]/"
                        f"best/"
                        f"bestvideo*/bestaudio"
                    )
                else:
                    opts["format"] = (
                        "bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
                        "bestvideo*+bestaudio/"
                        "best/bestvideo*/bestaudio"
                    )

                opts["merge_output_format"] = "mp4"

            # Caminho de Saída
            if self.tipo_download == "playlist":
                opts.update({
                    "outtmpl": os.path.join(
                        self.download_folder, "%(playlist_title).45s",
                        f"%(playlist_index)s - %(title).45s{sufixo_duplicata}.%(ext)s",
                    ),
                    "noplaylist": False,
                    "playlistend": 100,
                    # Evita que o YouTube bloqueie a sequência de 100
                    # downloads como tráfego automatizado. A pequena pausa é
                    # aplicada somente em playlists, não em vídeo único.
                    "sleep_interval_requests": 1,
                    "sleep_interval": 2,
                    "max_sleep_interval": 4,
                    # Se o YouTube recusar temporariamente um item, segue
                    # com os próximos da playlist em vez de abortar tudo.
                    "ignoreerrors":  True,
                })
            else:
                opts.update({
                    "outtmpl": os.path.join(
                        self.download_folder,
                        f"{titulo_seguro((getattr(self, 'info', None) or {}).get('title'))} [%(id)s]{sufixo_duplicata}.%(ext)s",
                    ),
                    "noplaylist": True,
                })

            
            try:
                if self.tipo_download == "playlist":
                    self._baixar_playlist(opts, url, formato, sufixo_duplicata)
                else:
                    self._baixar_youtube_dl(opts, url, formato)
            except Exception as erro_download:
                if self.cancel_event.is_set():
                    raise
                # Alguns fluxos separados do YouTube (vídeo + áudio) exigem
                # um PO Token e podem devolver 403. Para vídeo individual,
                # tentamos então um MP4 progressivo, que já contém áudio e
                # vídeo no mesmo arquivo; assim nunca concluímos com vídeo
                # mudo por causa da falha do fluxo de áudio.
                is_youtube = "youtube.com" in url or "youtu.be" in url
                msg_dl = str(erro_download).lower()
                # Erros de disco/nome de arquivo não têm a ver com o formato:
                # tentar outro formato só esconderia o erro verdadeiro.
                if any(t in msg_dl for t in (
                        "unable to open for writing", "file name too long",
                        "no space left", "permission denied")):
                    raise
                if (self.tipo_download != "video" or formato != "mp4"
                        or not is_youtube):
                    raise erro_download

                self.ui_after(
                    0,
                    lambda: self.status_label.configure(
                        text="YouTube recusou alta qualidade. Tentando MP4 com áudio..."
                    )
                )

                opts_fallback = opts.copy()
                opts_fallback.update({
                    # Formatos progressivos têm vídeo e áudio juntos. No
                    # YouTube, normalmente a melhor alternativa é 360p.
                    "format": (
                        "best[ext=mp4][vcodec!=none][acodec!=none]/"
                        "best[vcodec!=none][acodec!=none]/"
                        "best/bestvideo*/bestaudio"
                    ),
                    "merge_output_format": "mp4",
                    "overwrites": True,
                    "retries": 3,
                })

                try:
                    self._baixar_youtube_dl(opts_fallback, url, formato)
                except Exception:
                    if self.cancel_event.is_set():
                        raise
                    # Mostra o erro ORIGINAL (o do fallback costuma ser só
                    # consequência e confunde o diagnóstico).
                    raise erro_download

            # Rede de segurança: se o cancelamento foi engolido em algum
            # ponto, não mostra "concluído".
            if self.cancel_event.is_set():
                raise DownloadCancelado("Download cancelado pelo usuário.")

            self.ui_after(0, lambda: self.cancel_btn.configure(state="disabled"))
            self.ui_after(0, lambda: self.status_label.configure(text="Download concluído!"))
            self.ui_after(0, lambda: messagebox.showinfo(
                "Sucesso", self._resumo_playlist or "Download finalizado com sucesso."))
            
            if self.tipo_download == "video":
                self.save_history(self.info.get("title", "Vídeo"))

        except Exception as e:
            if self.cancel_event.is_set():
                self._remover_arquivo_incompleto()
                self.ui_after(0, lambda: self.status_label.configure(text="Download cancelado."))
                self.ui_after(0, lambda: self.progress_bar.set(0))
            elif not _retry and erro_pede_login(e):
                # Navegadores já foram varridos sem sucesso: pede o login.
                if self.perguntar_cookies_txt(e):
                    self.ui_after(0, lambda: self.status_label.configure(
                        text="Tentando novamente com o login..."))
                    self.run_download(_retry=True)
                else:
                    self.ui_after(0, lambda: self.status_label.configure(
                        text="Login necessário para este vídeo."))
            else:
                erro = mensagem_amigavel(e).encode("utf-8", "replace").decode("utf-8")

                self.ui_after(
                    0,
                    lambda: self.status_label.configure(text="Erro no download.")
                )

                self._mostrar_erro(
                    "Erro no download:", erro,
                    oferecer_atualizar=erro_pede_atualizacao(e))

        finally:
            liberar_download(lock_path)
            self.ui_after(
                0,
                lambda: self.download_btn.configure(state="normal")
            )
            self.ui_after(
                0,
                lambda: self.cancel_btn.configure(state="disabled")
            )

    def _checar_cancelamento_hook(self, d):
        if self.cancel_event.is_set():
            raise DownloadCancelado("Download cancelado pelo usuário.")

    def _match_filter_cancelavel(self, info_dict, *args, **kwargs):
        # Chamado pelo yt-dlp antes de cada item; nunca filtra nada.
        if self.cancel_event.is_set():
            raise DownloadCancelado("Download cancelado pelo usuário.")
        return None

    def _remover_arquivo_incompleto(self):
        """Com "nopart", o arquivo em andamento fica com o nome final e
        incompleto. Remove só ele ao cancelar."""
        caminho = getattr(self, "_arquivo_em_andamento", None)
        self._arquivo_em_andamento = None
        if caminho and os.path.isfile(caminho):
            try:
                os.remove(caminho)
            except OSError:
                pass

    def update_progress_hook(self, d):
        if self.cancel_event.is_set():
            raise DownloadCancelado("Download cancelado pelo usuário.")
        if d.get("status") == "downloading":
            self._arquivo_em_andamento = d.get("filename") or d.get("tmpfilename")
        elif d.get("status") == "finished":
            self._arquivo_em_andamento = None
            self._itens_ok = getattr(self, "_itens_ok", 0) + 1
        if d.get("status") in ("downloading", "finished"):
            FALHAS_LOGIN["seguidas"] = 0
        if d["status"] == "downloading":
            try:
                downloaded = d.get("downloaded_bytes", 0)
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                
                if total:
                    percent = downloaded / total
                    self.ui_after(0, lambda p=percent: self.progress_bar.set(min(max(p, 0), 1)))
                else:
                    p_str = d.get("_percent_str", "0%").replace("%", "")
                    if "\x1b" in p_str:
                        p_str = re.sub(r"\x1b\[[0-9;]*m", "", p_str)
                    pct = float(p_str.strip()) / 100
                    self.ui_after(0, lambda p=pct: self.progress_bar.set(min(max(p, 0), 1)))

                speed = d.get("_speed_str", "N/A")
                if "\x1b" in speed:
                    speed = re.sub(r"\x1b\[[0-9;]*m", "", speed)
                
                eta = re.sub(r"\x1b\[[0-9;]*m", "", str(d.get("_eta_str", "") or "")).strip()
                texto = f"{getattr(self, '_prefixo_item', '')}Baixando... {speed}" + (f"  •  restam {eta}" if eta and eta != "N/A" else "")
                self.ui_after(0, lambda t=texto: self.status_label.configure(text=t))
            except: pass
        elif d["status"] == "finished":
            self.ui_after(0, lambda: self.progress_bar.set(1))
            self.ui_after(0, lambda: self.status_label.configure(text="Processando..."))

    # -----------------------------------------
    # Utilitários
    # -----------------------------------------
    def check_ffmpeg(self):
        # Verifica local primeiro, depois system path
        ffmpeg_local = os.path.join(BASE_PATH, "ffmpeg.exe")
        if os.path.exists(ffmpeg_local) or shutil.which("ffmpeg"):
            return True
        messagebox.showwarning(
            "FFmpeg",
            "FFmpeg não encontrado.\n\n"
            "Windows: coloque ffmpeg.exe e ffprobe.exe na pasta do programa.\n"
            "Linux: sudo apt install ffmpeg"
        )
        return False

    def get_ffmpeg_binary(self):
        """Retorna o caminho do ffmpeg: local (Windows/EXE) ou do sistema (PATH)."""
        if sys.platform == "win32":
            local = os.path.join(BASE_PATH, "ffmpeg.exe")
            if os.path.exists(local):
                return local
        found = shutil.which("ffmpeg")
        return found or "ffmpeg"

    def get_ffprobe_binary(self):
        """Retorna o caminho do ffprobe: local (Windows/EXE) ou do sistema (PATH)."""
        if sys.platform == "win32":
            local = os.path.join(BASE_PATH, "ffprobe.exe")
            if os.path.exists(local):
                return local
        found = shutil.which("ffprobe")
        return found or "ffprobe"

    def clear_url(self):
        self.url_entry.delete(0, "end")
        self.reset_ui_state()
        self.status_label.configure(text="Campos limpos.")

    def reset_ui_state(self):
        STREAM_CFG["referer"] = ""
        STREAM_CFG["titulo"] = ""
        self.info = None
        self.playlist_info = None
        self.tipo_download = "video"
        self.video_url = None
        self.playlist_url = None
        self.title_label.configure(text="Título:")
        self.channel_label.configure(text="Canal:")
        self.duration_label.configure(text="Duração:")
        self.thumb_label.configure(image="", text="")
        self.progress_bar.set(0)

    def choose_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            self.download_folder = folder
            self.folder_label.configure(text=folder)
            self.save_config()

    def open_download_folder(self):
        if not os.path.exists(self.download_folder):
            os.makedirs(self.download_folder)
        
        if sys.platform == "win32": os.startfile(self.download_folder)
        elif sys.platform == "darwin": subprocess.Popen(["open", self.download_folder])
        else: subprocess.Popen(["xdg-open", self.download_folder])

    # -----------------------------------------
    # Login (cookies.txt) — só é pedido quando nada automático funcionou
    # -----------------------------------------
    def choose_cookies_file(self):
        """Pede um cookies.txt, guarda uma cópia na pasta do app (o original
        nunca é alterado pelo yt-dlp) e lembra dele nas próximas vezes."""
        caminho = filedialog.askopenfilename(
            title="Selecione o arquivo cookies.txt",
            filetypes=[("cookies.txt", "*.txt"), ("Todos", "*.*")],
        )
        if not caminho:
            return False
        try:
            destino = os.path.join(os.path.dirname(self.config_file), "cookies.txt")
            shutil.copyfile(caminho, destino)
            COOKIES_CFG["file"] = destino
            self.save_config()
            return True
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível usar este arquivo:\n\n{e}")
            return False

    def perguntar_cookies_txt(self, erro):
        """Chamado de uma thread de trabalho quando o site exige login e
        nenhum navegador serviu. Explica o que fazer e oferece escolher um
        cookies.txt. Retorna True se o usuário forneceu um (aí tentamos de
        novo)."""
        resultado = {"retry": False}
        pronto = threading.Event()

        def perguntar():
            try:
                texto = (
                    mensagem_amigavel(erro)
                    + "\n\nDeseja selecionar um arquivo cookies.txt agora e tentar novamente?"
                )
                if messagebox.askyesno("Login necessário", texto):
                    resultado["retry"] = self.choose_cookies_file()
            finally:
                pronto.set()

        self.ui_after(0, perguntar)
        pronto.wait()
        return resultado["retry"]

    def perguntar_url_stream(self, url_pagina):
        """Chamado de uma thread de trabalho quando o extrator do site está
        quebrado. Pede a URL direta do stream (.m3u8/.mpd/.mp4) copiada do
        navegador. Retorna a URL, ou None se o usuário cancelou."""
        resultado = {"url": None}
        pronto = threading.Event()

        def perguntar():
            try:
                texto = (
                    "O yt-dlp não consegue ler este site no momento\n"
                    "(o site mudou a proteção dos vídeos).\n\n"
                    "Contorno: abra o vídeo no navegador, aperte F12 e vá na\n"
                    "aba Rede (Network). Filtre por 'm3u8', recarregue a\n"
                    "página, clique com o botão direito no arquivo .m3u8 e\n"
                    "escolha Copiar > Copiar URL. Cole a URL abaixo:\n"
                    "(a URL expira; use logo depois de copiar)"
                )
                valor = simpledialog.askstring("URL direta do stream", texto)
                valor = (valor or "").strip()
                if valor and eh_stream_direto(valor):
                    resultado["url"] = valor
                elif valor:
                    messagebox.showwarning(
                        "URL inválida",
                        "A URL precisa começar com http(s) e terminar em "
                        ".m3u8, .mpd ou .mp4.")
            finally:
                pronto.set()

        self.ui_after(0, perguntar)
        pronto.wait()
        return resultado["url"]

    def load_config(self):
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    self.download_folder = config.get("download_folder", self.download_folder)
                    COOKIES_CFG["file"] = config.get("cookies_file", "")
            except: pass

    def save_config(self):
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump({
                "download_folder": self.download_folder,
                "cookies_file": COOKIES_CFG.get("file", ""),
            }, f, indent=4)

    def save_history(self, titulo):
        registro = {
            "titulo": titulo,
            "data": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
            "pasta": self.download_folder
        }
        historico = []
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, "r", encoding="utf-8") as f: historico = json.load(f)
            except: pass
        historico.append(registro)
        with open(self.history_file, "w", encoding="utf-8") as f:
            json.dump(historico, f, indent=4, ensure_ascii=False)

    def atualizar_componentes(self, confirmar=True):
        if getattr(self, "_atualizando", False):
            return
        if str(self.cancel_btn.cget("state")) == "normal":
            messagebox.showwarning(
                "Atualizar componentes",
                "Há um download em andamento. Termine ou cancele o download "
                "antes de atualizar.")
            return
        if confirmar and not messagebox.askyesno(
                "Atualizar componentes",
                f"Versão atual do yt-dlp: {_versao_ytdlp()}\n\n"
                "Vou procurar a versão mais recente do yt-dlp (que lê os "
                "sites) e do solver de JavaScript do YouTube (yt-dlp-ejs) e "
                "instalar apenas se houver novidade.\n\n"
                "É preciso internet. Continuar?"):
            return
        self._atualizando = True
        self.update_btn.configure(
            state="disabled", text="Atualizando...",
            fg_color="#6b4f1d", hover_color="#85631f")
        self.status_label.configure(text="Procurando atualizações...")
        try:
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start()
        except Exception:
            pass
        threading.Thread(target=self._run_atualizacao, daemon=True).start()

    def _run_atualizacao(self):
        def aviso(t):
            self.ui_after(0, lambda: self.status_label.configure(text=t))
        resultado, erro = None, None
        try:
            if getattr(sys, "frozen", False):
                resultado = atualizar_via_wheels(aviso)
            else:
                resultado = atualizar_via_pip(aviso)
        except Exception as e:
            erro = (str(e)[:700] or e.__class__.__name__)
        self.ui_after(0, lambda: self._fim_atualizacao(resultado, erro))

    def _fim_atualizacao(self, resultado, erro):
        self._atualizando = False
        try:
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate")
            self.progress_bar.set(0)
        except Exception:
            pass
        normal = "Atualizar componentes"

        if erro:
            self.status_label.configure(text="Falha ao atualizar.")
            self.update_btn.configure(state="normal", text=normal)
            messagebox.showerror("Erro na atualização", erro)
            return

        if not resultado["mudou"]:
            self.status_label.configure(text="Componentes já estão na versão mais recente.")
            self.update_btn.configure(state="normal", text=normal)
            messagebox.showinfo(
                "Atualizar componentes",
                "Tudo já está na versão mais recente:\n\n"
                f"{resultado['texto']}\n\n"
                "Se um site ainda não funciona, é porque o yt-dlp ainda não "
                "tem suporte para a mudança que ele fez.")
            return

        self.status_label.configure(text="Componentes atualizados. Reinicie o programa.")
        self.update_btn.configure(
            state="normal", text="Atualizado ✔ (reinicie o programa)",
            fg_color="#1f6b3a", hover_color="#27854a")
        if messagebox.askyesno(
                "Atualização concluída",
                f"{resultado['texto']}\n\n"
                "Para usar a versão nova o programa precisa reiniciar. "
                "Reiniciar agora?"):
            self.reiniciar_programa()

    def reiniciar_programa(self):
        """Fecha e abre o programa de novo (para carregar o yt-dlp novo)."""
        try:
            cmd = [sys.executable] + (sys.argv[1:] if getattr(sys, "frozen", False)
                                      else sys.argv)
            subprocess.Popen(cmd, env=env_limpo_para_filho(),
                             start_new_session=(sys.platform != "win32"),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            messagebox.showinfo(
                "Reiniciar",
                f"Não consegui reabrir sozinho ({e}).\n\n"
                "Feche e abra o programa manualmente.")
            return
        self._sair_para_atualizar()

    def _mostrar_erro(self, prefixo, erro, oferecer_atualizar=False):
        """Mostra o erro; se for do extrator do yt-dlp, oferece atualizar."""
        def mostrar():
            if oferecer_atualizar and not getattr(self, "_atualizando", False):
                if messagebox.askyesno(
                        "Erro",
                        f"{prefixo}\n\n{erro}\n\nDeseja atualizar os componentes agora?"):
                    self.atualizar_componentes(confirmar=False)
            else:
                messagebox.showerror("Erro", f"{prefixo}\n\n{erro}")
        self.ui_after(0, mostrar)

    # -----------------------------------------
    # Atualização do programa (GitHub Releases)
    # -----------------------------------------
    def verificar_atualizacao_app(self, silencioso=False):
        if getattr(self, "_verificando_app", False):
            return
        self._verificando_app = True
        if not silencioso:
            self.app_update_btn.configure(state="disabled", text="Verificando...")
        threading.Thread(target=self._thread_verificar_app,
                         args=(silencioso,), daemon=True).start()

    def _restaurar_botao_app(self):
        self._verificando_app = False
        self.app_update_btn.configure(
            state="normal",
            text=getattr(self, "_texto_botao_app",
                         f"Verificar atualização do programa (v{APP_VERSION})"))

    def _thread_verificar_app(self, silencioso):
        try:
            rel = buscar_ultima_release()
        except Exception as e:
            msg = str(e)[:400]
            if not silencioso:
                self.ui_after(0, lambda: messagebox.showerror(
                    "Atualização",
                    "Não foi possível verificar atualizações.\n"
                    f"Confira sua internet e tente de novo.\n\n{msg}"))
            self.ui_after(0, self._restaurar_botao_app)
            return

        if parse_versao(rel["tag"]) <= parse_versao(APP_VERSION):
            if not silencioso:
                self.ui_after(0, lambda: messagebox.showinfo(
                    "Atualização",
                    f"Você já está na versão mais recente (v{APP_VERSION})."))
            self.ui_after(0, self._restaurar_botao_app)
            return

        if silencioso:
            def avisar():
                self._texto_botao_app = f"Atualizar para v{rel['tag']} (nova versão!)"
                self.status_label.configure(
                    text=f"Nova versão disponível: v{rel['tag']}")
                self._restaurar_botao_app()
            self.ui_after(0, avisar)
        else:
            self.ui_after(0, lambda: self._oferecer_atualizacao(rel))

    def _oferecer_atualizacao(self, rel):
        self._restaurar_botao_app()
        notas = rel["notas"][:600]
        texto = (f"Nova versão disponível: v{rel['tag']}\n"
                 f"Você está na v{APP_VERSION}.\n\n")
        if notas:
            texto += f"{notas}\n\n"
        if not getattr(sys, "frozen", False):
            if messagebox.askyesno("Atualização",
                                   texto + "Abrir a página de downloads no navegador?"):
                webbrowser.open(rel["pagina"])
            return
        if str(self.download_btn.cget("state")) == "disabled":
            messagebox.showwarning(
                "Atualização",
                texto + "Há um download em andamento. Espere terminar e tente de novo.")
            return
        if not messagebox.askyesno("Atualização",
                                   texto + "Baixar e instalar agora? O programa vai reiniciar."):
            return
        self.app_update_btn.configure(state="disabled")
        self._verificando_app = True
        threading.Thread(target=self._thread_instalar_app, args=(rel,), daemon=True).start()

    def _thread_instalar_app(self, rel):
        def status(t):
            self.ui_after(0, lambda: self.status_label.configure(text=t))
        try:
            pasta = os.path.join(tempfile.gettempdir(), "yt-downloader-update")
            os.makedirs(pasta, exist_ok=True)
            destino = os.path.join(pasta, rel["nome"])
            ultimo = [-1]

            def prog(feito, total):
                pct = int(feito * 100 / total)
                if pct != ultimo[0]:
                    ultimo[0] = pct
                    self.ui_after(0, lambda: (
                        self.progress_bar.set(pct / 100),
                        self.status_label.configure(
                            text=f"Baixando v{rel['tag']}... {pct}%")))

            status(f"Baixando v{rel['tag']}...")
            baixar_arquivo(rel["url"], destino, rel.get("sha256"), prog)
            status("Instalando atualização...")
            self._instalar_pacote(destino, rel["tag"])
        except Exception as e:
            msg = str(e)[:700]
            status("Falha ao atualizar.")
            self.ui_after(0, lambda: messagebox.showerror("Erro na atualização", msg))
            self.ui_after(0, self._restaurar_botao_app)

    def _instalar_pacote(self, arquivo, tag):
        if sys.platform == "win32":
            import ctypes
            # "runas" pede a permissão de administrador (UAC) para o instalador.
            ret = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", arquivo,
                "/SILENT /CLOSEAPPLICATIONS", None, 1)
            if ret <= 32:
                raise RuntimeError("A instalação foi cancelada ou negada pelo Windows.")
            self.ui_after(500, self._sair_para_atualizar)
            return

        # Linux (.deb)
        env = env_limpo_para_filho()
        pk = shutil.which("pkexec")
        if not pk:
            subprocess.Popen(["xdg-open", arquivo], env=env, start_new_session=True)
            raise RuntimeError(
                "Não encontrei o pkexec. Abri o pacote no instalador do sistema; "
                "instale por lá e reabra o programa.")
        # Saída do apt vai para um arquivo (não por pipe) e sem perguntas
        # interativas: assim nada fica esperando e dá para ver o que houve.
        log = os.path.join(os.path.expanduser("~"), ".yt-downloader", "update.log")
        self.ui_after(0, lambda: self.status_label.configure(
            text="Instalando atualização... (informe a senha na janela do sistema)"))
        inicio = time.time()
        ultimo_aviso = 0
        with open(log, "w", encoding="utf-8", errors="replace") as lf:
            proc = subprocess.Popen(
                [pk, "env", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=a",
                 "apt-get", "install", "-y", "--allow-downgrades", arquivo],
                stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, env=env)
            while True:
                try:
                    rc = proc.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                dec = int(time.time() - inicio)
                if dec > 900:
                    proc.kill()
                    raise RuntimeError(f"A instalação demorou demais. Veja o log: {log}")
                est = self._estado_pacote(env)
                if (dec > 5 and est and est[0] == "ii"
                        and parse_versao(est[1]) == parse_versao(tag)):
                    rc = 0  # pacote já instalado e configurado; o apt só está terminando
                    break
                if dec - ultimo_aviso >= 5:
                    ultimo_aviso = dec
                    self.ui_after(0, lambda d=dec: self.status_label.configure(
                        text=f"Instalando atualização... {d}s"))
        if rc in (126, 127):
            raise RuntimeError("Autorização cancelada. Nada foi alterado.")
        if rc != 0:
            try:
                with open(log, encoding="utf-8", errors="replace") as lf:
                    fim = lf.read()[-600:]
            except Exception:
                fim = ""
            if "lock" in fim.lower() or "trava" in fim.lower():
                raise RuntimeError(
                    "Já existe outra instalação do sistema (apt) em andamento. "
                    "Aguarde alguns minutos e tente de novo; se continuar, "
                    "reinicie o computador.")
            raise RuntimeError(f"Falha na instalação (código {rc}).\n{fim}\nLog: {log}")

        exe = shutil.which("yt-downloader") or "/usr/bin/yt-downloader"

        def concluir():
            messagebox.showinfo(
                "Atualização concluída",
                f"O programa foi atualizado para a v{tag}.\n\nEle vai reabrir agora.")
            subprocess.Popen([exe], env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._sair_para_atualizar()
        self.ui_after(0, concluir)

    def _estado_pacote(self, env):
        """(estado, versão) do pacote no dpkg; estado 'ii' = instalado e configurado."""
        try:
            r = subprocess.run(
                ["dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Version}", "yt-downloader"],
                capture_output=True, text=True, timeout=5, env=env)
            ab, _, ver = r.stdout.partition("|")
            return ab.strip(), ver.strip()
        except Exception:
            return None

    def _sair_para_atualizar(self):
        try:
            self.window.destroy()
        except Exception:
            pass
        os._exit(0)

    def show_help(self):
        help_win = ctk.CTkToplevel(self.window)
        help_win.title("Ajuda")
        help_win.geometry("600x600")
        help_text = ctk.CTkTextbox(help_win, wrap="word", font=("Arial", 14))
        help_text.pack(fill="both", expand=True, padx=10, pady=10)
        help_text.insert(
            "1.0",
    """
    ==============================
        YT Downloader Pro
    ==============================

    COMO USAR

    1) Copie o link do vídeo.

    Atalhos:

    Ctrl + C = Copiar
    Ctrl + V = Colar

    ----------------------------------------

    2) Cole o link na caixa de texto.

    ----------------------------------------

    3) Clique em:

    Buscar informações

    ----------------------------------------

    4) Escolha:

    • Vídeo MP4

    ou

    • Áudio MP3

    ----------------------------------------

    5) Escolha a qualidade desejada.

    ----------------------------------------

    6) Escolha uma das opções:

    • BAIXAR
    Baixa apenas o vídeo informado.

    • Baixar Playlist (MP4)
    Baixa todos os vídeos da playlist do YouTube
    em formato MP4.

    • Baixar Playlist (MP3)
    Baixa todos os vídeos da playlist do YouTube
    convertidos para MP3.

    ----------------------------------------

    OBSERVAÇÃO

    • As opções de Playlist funcionam apenas
    com playlists do YouTube.

    • Caso seja informado o link de um vídeo
    comum, apenas esse vídeo será baixado.

    • Cada playlist será salva automaticamente
    em uma pasta com o nome da playlist.

    ----------------------------------------

    SITES SUPORTADOS
    (podem variar conforme o yt-dlp)

    • YouTube
    • TikTok
    • Facebook
    • Instagram
    • Dailymotion
    • X (Twitter)
    • Vimeo
    • Twitch
    • SoundCloud
    • Bilibili
    • Reddit
    • Pinterest
    • e centenas de outros.

    ----------------------------------------

    TELA PRETA APENAS NO VLC

    Se o vídeo abrir normalmente em outros
    reprodutores (MPV, Celluloid, Videos,
    Windows Media Player etc.), mas ficar
    preto apenas no VLC, o arquivo NÃO está
    com defeito.

    Algumas versões do VLC possuem problemas
    com a aceleração por hardware.

    No VLC faça:

    Ferramentas

    → Preferências

    → Entrada / Codecs

    → Decodificação acelerada por hardware

    Altere para:

    • Desativar

    ou

    • Automático

    Feche o VLC e abra novamente.

    ----------------------------------------

    OBSERVAÇÕES

    • Nem todos os sites oferecem todas as
    qualidades.

    • Alguns vídeos existem apenas em
    360p, 480p ou 720p.

    • O YouTube normalmente possui
    1080p, 1440p e 4K.

    • O programa suporta download de vídeos
    individuais e de playlists completas
    do YouTube.

    • As playlists podem ser baixadas em
    MP4 ou convertidas automaticamente
    para MP3.

    • A velocidade do download depende da
    sua conexão com a Internet e do
    servidor do YouTube.

    • Alguns sites podem bloquear vídeos
    privados ou protegidos.

    • Caso algum site pare de funcionar,
    atualize o yt-dlp:

    pip install -U yt-dlp

    ----------------------------------------

    BOTÕES

    Buscar informações
    Obtém título, duração, canal e miniatura.

    Escolher Pasta
    Seleciona onde salvar os downloads.

    Abrir Pasta
    Abre a pasta dos downloads.

    Limpar URL
    Limpa todas as informações da tela.

    ----------------------------------------

    FORMATOS

    MP4
    Baixa vídeo + áudio em H.264 + AAC,
    o padrão mais compatível com
    celulares, TVs, players e navegadores.
    Se o YouTube só oferecer o vídeo em
    VP9/AV1 ou o áudio em Opus (comum em
    1440p/4K), o programa converte
    automaticamente para H.264 + AAC.

    MP3
    Extrai somente o áudio.

    ----------------------------------------

    PROBLEMAS COMUNS

    Erro de download:
    Atualize o yt-dlp.

    Erro no TikTok:
    Alguns vídeos são protegidos.

    Erro no Facebook:
    Alguns vídeos possuem títulos muito
    grandes ou restrições do próprio site.

    ----------------------------------------

    Autor

    Jackson Q.

    YT Downloader Pro
    """
        )
        help_text.configure(state="disabled")

if __name__ == "__main__":
    Downloader()
