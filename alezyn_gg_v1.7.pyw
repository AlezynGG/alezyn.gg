"""
alezyn.gg - v1.7

Um app so: coleta partidas em segundo plano pela API oficial da Riot e, quando
comeca a selecao de campeoes, mostra duas runas para o confronto: a mais usada e
a de maior chance de vitoria. Um clique cria a pagina no LoL.

Dois cliques neste arquivo ja abrem o app. Para virar .exe, use criar_exe_v1.7.bat.
Python 3.9+; com o pacote pillow as imagens ficam melhores (o .exe ja leva). Nao grava nome de nenhum jogador.
"""
import argparse
import base64
import hashlib
import html
import io
import itertools
import json
import math
import os
import queue
import random
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

try:                                           # imagens bonitas; sem ele o app abre igual
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

VERSAO = "1.7"
REPOSITORIO = "AlezynGG/alezyn.gg"             # de onde vem as atualizacoes
ULTIMA = f"https://api.github.com/repos/{REPOSITORIO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPOSITORIO}/releases/download/"
# as runas prontas ficam numa publicacao separada, com a tag "base"
ULTIMA_BASE = f"https://api.github.com/repos/{REPOSITORIO}/releases/tags/base"

# no .exe, os dados ficam ao lado do executavel
PASTA = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
BANCO = PASTA / "runas.db"
ARQ_CHAVE = PASTA / "chave_riot.txt"
PASTA_IMG = PASTA / "imagens_cache"
CONFIG = PASTA / "config.json"
HISTORICO = PASTA / "minhas_partidas.json"      # seus resultados, para a tela de fim de jogo
BASE = PASTA / "base_pronta.db"                # runas baixadas prontas, para quem nao coleta
PACOTE = PASTA / "base_runas.zip"              # o que voce publica no GitHub
PATCH_MADURO = 3000    # partidas do patch atual que bastam para largar o anterior
DDRAGON = "https://ddragon.leagueoflegends.com"
FORMATO_CHAVE = re.compile(r"RGAPI-[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
REGIAO = {
    "br1": "americas", "na1": "americas", "la1": "americas", "la2": "americas",
    "euw1": "europe", "eun1": "europe", "tr1": "europe", "ru": "europe",
    "kr": "asia", "jp1": "asia",
}
FILA_SOLO = 420
DIAS = 14
INTERVALO = 1.25
ESQUEMA = """
CREATE TABLE IF NOT EXISTS partidas (
    id TEXT PRIMARY KEY,
    patch TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS picks (
    partida TEXT NOT NULL,
    patch TEXT NOT NULL,
    campeao INTEGER NOT NULL,
    lane TEXT NOT NULL,
    inimigo INTEGER NOT NULL,
    estilo1 INTEGER NOT NULL,
    estilo2 INTEGER NOT NULL,
    runas TEXT NOT NULL,
    venceu INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS itens (
    partida TEXT NOT NULL,
    campeao INTEGER NOT NULL,
    itens TEXT NOT NULL,
    PRIMARY KEY (partida, campeao)
);
CREATE TABLE IF NOT EXISTS feiticos (
    partida TEXT NOT NULL,
    campeao INTEGER NOT NULL,
    f1 INTEGER NOT NULL,
    f2 INTEGER NOT NULL,
    PRIMARY KEY (partida, campeao)
);
CREATE TABLE IF NOT EXISTS habilidades (
    partida TEXT NOT NULL,
    campeao INTEGER NOT NULL,
    lane TEXT NOT NULL,
    ordem TEXT NOT NULL,
    PRIMARY KEY (partida, campeao)
);
CREATE TABLE IF NOT EXISTS desempenho (
    partida TEXT NOT NULL,
    campeao INTEGER NOT NULL,
    minutos REAL NOT NULL,
    abates INTEGER NOT NULL,
    mortes INTEGER NOT NULL,
    assistencias INTEGER NOT NULL,
    farm INTEGER NOT NULL,
    ouro INTEGER NOT NULL,
    dano INTEGER NOT NULL,
    sofrido INTEGER NOT NULL,
    visao INTEGER NOT NULL,
    PRIMARY KEY (partida, campeao)
);
CREATE INDEX IF NOT EXISTS ix_picks ON picks (campeao, lane, patch);
"""
EXTRA_MINIMO = 5       # jogos para mostrar itens e feiticos
COUNTER_MINIMO = 5     # jogos no confronto para virar sugestao
PREFIXO = "Alezyn"         # nome da pagina de runas que pertence ao app
LANES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
NOME_LANE = {"TOP": "Topo", "JUNGLE": "Selva", "MIDDLE": "Meio",
             "BOTTOM": "Atirador", "UTILITY": "Suporte"}
FRAGMENTOS = {5001: "Vida por nível", 5005: "Vel. de ataque", 5007: "Aceleração",
              5008: "Força adaptativa", 5010: "Vel. de movimento", 5011: "Vida",
              5013: "Tenacidade"}
PESO_LANE = 60
PESO_MATCHUP = 40
USO_MINIMO = 0.04
JOGOS_MINIMO = 15


# ================================================================ coleta
class ChaveInvalida(Exception):
    pass


class Api:
    def __init__(self, chave, nova, avisar):
        self.chave, self.nova, self.avisar = chave, nova, avisar
        self.ultima = 0.0
        self.funcionou = False

    def get(self, host, caminho, **params):
        url = f"https://{host}.api.riotgames.com{caminho}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for tentativa in range(6):
            espera = INTERVALO - (time.monotonic() - self.ultima)
            if espera > 0:
                time.sleep(espera)
            self.ultima = time.monotonic()
            req = urllib.request.Request(url, headers={
                "X-Riot-Token": self.chave, "Accept": "application/json",
                "User-Agent": "alezyn.gg/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    dados = json.load(r)
                self.funcionou = True
                return dados
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    motivo = f"HTTP {e.code} em {host}: " + " ".join(
                        e.read().decode("utf-8", "replace").split())[:300]
                    # chave recem-gerada pode levar um tempinho para valer
                    if not self.funcionou and tentativa < 4:
                        self.avisar("espera", "A Riot recusou a chave. Chave nova pode "
                                    "demorar um pouco, tentando de novo...")
                        if self.nova.wait(15):
                            raise ChaveInvalida("chave trocada")
                        continue
                    raise ChaveInvalida(motivo)
                if e.code == 404:
                    return None
                if e.code == 429:
                    pausa = int(e.headers.get("Retry-After") or 10)
                    self.avisar("espera", f"Limite da Riot atingido, volto em {pausa}s.")
                    time.sleep(pausa + 1)
                elif e.code >= 500:
                    time.sleep(2 ** tentativa)
                else:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(2 ** tentativa)
        return None


def jogadores(api, servidor):
    """Gera jogadores de Mestre pra cima e depois de Diamante e Esmeralda."""
    base = "/lol/league/v4"
    fila = "RANKED_SOLO_5x5"
    for liga in ("challengerleagues", "grandmasterleagues", "masterleagues"):
        dados = api.get(servidor, f"{base}/{liga}/by-queue/{fila}") or {}
        lista = [e["puuid"] for e in dados.get("entries", []) if e.get("puuid")]
        random.shuffle(lista)
        yield from lista
    for tier in ("DIAMOND", "EMERALD"):
        for divisao in ("I", "II", "III", "IV"):
            pagina = 1
            while True:
                dados = api.get(servidor, f"{base}/entries/{fila}/{tier}/{divisao}",
                                page=pagina)
                if not dados:
                    break
                yield from (e["puuid"] for e in dados if e.get("puuid"))
                pagina += 1


def transformar(partida):
    """JSON da Riot -> (patch, linhas para a tabela picks)."""
    info = partida["info"]
    patch = ".".join(info.get("gameVersion", "").split(".")[:2])
    if info.get("queueId") != FILA_SOLO or info.get("gameDuration", 0) < 600:
        return patch, []                       # remake ou outra fila
    por_lane = {(p["teamId"], p.get("teamPosition")): p for p in info["participants"]}
    linhas = []
    for p in info["participants"]:
        lane = p.get("teamPosition")
        rival = por_lane.get((300 - p["teamId"], lane))
        if not lane or not rival:
            continue
        perks = p["perks"]
        prim, sec = perks["styles"][0], perks["styles"][1]
        stats = perks["statPerks"]
        ids = [s["perk"] for s in prim["selections"]]
        # a ordem da secundaria nao importa: ordenar evita paginas duplicadas
        ids += sorted(s["perk"] for s in sec["selections"])
        ids += [stats["offense"], stats["flex"], stats["defense"]]
        if len(ids) != 9 or 0 in ids:
            continue
        itens = ",".join(str(p.get(f"item{i}", 0)) for i in range(6))
        if p.get("roleBoundItem"):             # a bota que a missao da lane tira dos seis espacos
            itens += f",{p['roleBoundItem']}"
        magias = tuple(sorted((p.get("summoner1Id") or 0, p.get("summoner2Id") or 0)))
        jogou = (info["gameDuration"] / 60, p.get("kills", 0), p.get("deaths", 0),
                 p.get("assists", 0), p.get("totalMinionsKilled", 0) +
                 p.get("neutralMinionsKilled", 0), p.get("goldEarned", 0),
                 p.get("totalDamageDealtToChampions", 0), p.get("totalDamageTaken", 0),
                 p.get("visionScore", 0))
        linhas.append((p["championId"], lane, rival["championId"], prim["style"],
                       sec["style"], ",".join(map(str, ids)), int(p["win"]), itens, magias, jogou))
    return patch, linhas


def gravar(con, id_partida, patch, linhas):
    with con:
        novo = con.execute("INSERT OR IGNORE INTO partidas VALUES (?,?)", (id_partida, patch))
        if novo.rowcount == 1:
            con.executemany("INSERT INTO picks VALUES (?,?,?,?,?,?,?,?,?)",
                            [(id_partida, patch, *l[:7]) for l in linhas])
            con.executemany("INSERT OR IGNORE INTO itens VALUES (?,?,?)",
                            [(id_partida, l[0], l[7]) for l in linhas if len(l) > 7])
            con.executemany("INSERT OR IGNORE INTO feiticos VALUES (?,?,?,?)",
                            [(id_partida, l[0], *l[8]) for l in linhas if len(l) > 8 and all(l[8])])
            con.executemany("INSERT OR IGNORE INTO desempenho VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            [(id_partida, l[0], *l[9]) for l in linhas if len(l) > 9])


def ler_habilidades(partida, tempo):
    """Ordem em que cada um subiu Q, W, E e R (1 a 4), do arquivo de linha do tempo."""
    quem = {p.get("participantId"): p for p in partida["info"]["participants"]}
    ordem = defaultdict(list)
    for quadro in tempo.get("info", {}).get("frames") or []:
        for ev in quadro.get("events", []):
            if ev.get("type") == "SKILL_LEVEL_UP" and ev.get("levelUpType") == "NORMAL":
                ordem[ev.get("participantId")].append(str(ev.get("skillSlot")))
    return [(quem[i]["championId"], quem[i]["teamPosition"], ",".join(o))
            for i, o in ordem.items()
            if len(o) >= 9 and quem.get(i, {}).get("teamPosition")]


def coletar(api, con, servidor, avisar):
    regiao = REGIAO[servidor]
    inicio = int(time.time()) - DIAS * 86400
    novas = 0
    atual = max((p for p, in con.execute("SELECT DISTINCT patch FROM picks")), key=ordem_patch,
                default="")
    do_atual = contar(con, atual)
    # quantas ordens de habilidade ja tenho de cada campeao, no patch mais novo
    tenho = Counter({(c, l): n for c, l, n in con.execute(
        "SELECT h.campeao, h.lane, COUNT(*) FROM habilidades h JOIN partidas p ON p.id=h.partida "
        "WHERE p.patch=(SELECT patch FROM partidas ORDER BY rowid DESC LIMIT 1) GROUP BY 1, 2")})
    for puuid in jogadores(api, servidor):
        ids = api.get(regiao, f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
                      queue=FILA_SOLO, startTime=inicio, count=30) or []
        for id_partida in ids:
            if con.execute("SELECT 1 FROM partidas WHERE id=?", (id_partida,)).fetchone():
                continue
            partida = api.get(regiao, f"/lol/match/v5/matches/{id_partida}")
            if not partida:
                continue
            patch, linhas = transformar(partida)
            if linhas and ordem_patch(patch) < ordem_patch(atual) and do_atual >= PATCH_MADURO:
                gravar(con, id_partida, patch, [])     # patch velho: so anoto que ja vi
                break                                  # as proximas desse jogador sao mais velhas
            if linhas and ordem_patch(patch) > ordem_patch(atual):
                atual, do_atual = patch, 0
            do_atual += bool(linhas) and patch == atual
            gravar(con, id_partida, patch, linhas)
            # a ordem de habilidade custa outra consulta: so quando ainda falta dado
            if novas % 2 == 0 and sum(tenho[l[0], l[1]] < 20 for l in linhas) >= 3:
                tempo = api.get(regiao, f"/lol/match/v5/matches/{id_partida}/timeline")
                achadas = ler_habilidades(partida, tempo or {})
                with con:
                    con.executemany("INSERT OR IGNORE INTO habilidades VALUES (?,?,?,?)",
                                    [(id_partida, *h) for h in achadas])
                tenho.update((c, l) for c, l, _ in achadas)
            novas += 1
            avisar(novas)
    return novas


def ordem_patch(p):
    return tuple(int(x) for x in p.split(".") if x.isdigit())


def contar(con, patch=None):
    """Partidas com dados (as de patch velho ficam so anotadas, para nao baixar de novo)."""
    if patch is not None:
        return con.execute("SELECT COUNT(DISTINCT partida) FROM picks WHERE patch=?",
                           (patch,)).fetchone()[0]
    return con.execute("SELECT COUNT(DISTINCT partida) FROM picks").fetchone()[0]


def limpar_antigas(con):
    """Fica o patch atual. O anterior so sai quando o atual ja tem partidas de sobra."""
    patches = sorted((p for p, in con.execute("SELECT DISTINCT patch FROM picks")),
                     key=ordem_patch)
    if len(patches) < 2:
        return 0
    fica = 1 if contar(con, patches[-1]) >= PATCH_MADURO else 2
    fora, apagadas = patches[:-fica], 0
    with con:
        for p in fora:
            apagadas += contar(con, p)
            for t in ("itens", "feiticos", "habilidades", "desempenho"):
                con.execute(f"DELETE FROM {t} WHERE partida IN "
                            "(SELECT id FROM partidas WHERE patch=?)", (p,))
            con.execute("DELETE FROM picks WHERE patch=?", (p,))
        for p, in con.execute("SELECT DISTINCT patch FROM partidas").fetchall():
            if ordem_patch(p) < ordem_patch(patches[-2]):      # velha demais: nem a anotacao
                con.execute("DELETE FROM partidas WHERE patch=?", (p,))
    if apagadas:
        try:
            con.execute("VACUUM")              # devolve o espaco em disco
        except sqlite3.OperationalError:
            pass                               # a janela esta lendo; fica para a proxima
    return apagadas


def abrir_banco():
    con = sqlite3.connect(BANCO, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")     # a janela le enquanto a coleta grava
    con.executescript(ESQUEMA)
    return con


class Coletor:
    """Baixa partidas em segundo plano enquanto o app estiver aberto."""

    def __init__(self, eventos, servidor="br1"):
        self.eventos, self.servidor = eventos, servidor
        self.nova = threading.Event()              # ligado quando chega chave nova

    def avisar(self, estado, texto):
        self.eventos.put(("coleta", (estado, texto)))

    def rodar(self):
        con = abrir_banco()
        limpar_antigas(con)
        inicio = contar(con)

        def progresso(novas):
            if novas == 1 or novas % 10 == 0:
                self.eventos.put(("total", inicio + novas))
                self.avisar("ok", f"Coletando partidas: {novas} novas desde que abriu.")

        while True:
            self.nova.clear()
            chave = ARQ_CHAVE.read_text(encoding="utf-8-sig").strip() if ARQ_CHAVE.exists() else ""
            if not FORMATO_CHAVE.fullmatch(chave):
                self.avisar("chave", "Entre no site com sua conta, copie a chave e cole aqui.")
                self.nova.wait()
                continue
            self.avisar("inicio", "Conectando com a Riot...")
            try:
                coletar(Api(chave, self.nova, self.avisar), con, self.servidor, progresso)
                limpar_antigas(con)
                inicio = contar(con)
                self.avisar("ok", "Coleta em dia. Procuro partidas novas daqui a pouco.")
                self.nova.wait(600)
            except ChaveInvalida:
                inicio = contar(con)
                if not self.nova.is_set():
                    self.avisar("chave", "Sua chave da Riot expirou ou foi recusada. Gere outra "
                                "no site e cole aqui.")
                self.nova.wait()
            except Exception as e:
                inicio = contar(con)
                self.avisar("espera", f"A coleta tropeçou e volta em 1 minuto. ({type(e).__name__})")
                self.nova.wait(60)


# ================================================================ atualizacao
class ErroAtualizacao(Exception):
    pass


def ler_versao(nome):
    """'v1.10' -> (1, 10), que e maior que (1, 9). Qualquer outra coisa -> ()."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", (nome or "").strip().lower())
    return tuple(int(x) for x in m.groups() if x) if m else ()


def arquivo_publicado(dados, final):
    """Primeiro arquivo da publicacao com esse final e impressao digital."""
    for a in dados.get("assets") or []:
        digital = (a.get("digest") or "").lower()
        if (a.get("name", "").lower().endswith(final)
                and a.get("browser_download_url", "").startswith(DOWNLOADS)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digital)):
            return {"url": a["browser_download_url"], "tamanho": a.get("size") or 0,
                    "sha256": digital[7:]}
    return None


def perguntar_github(url):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"alezyn.gg/{VERSAO}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except (OSError, ValueError):
        return {}                              # sem internet ou nada publicado ainda


def procurar_atualizacao():
    """Pergunta ao GitHub qual e a versao publicada. None se nao ha nada mais novo."""
    dados = perguntar_github(ULTIMA)
    versao = ler_versao(dados.get("tag_name"))
    if versao <= ler_versao(VERSAO):
        return None
    return {"versao": ".".join(map(str, versao)), "arquivo": arquivo_publicado(dados, ".exe"),
            "pagina": f"https://github.com/{REPOSITORIO}/releases/latest"}


def baixar_atualizacao(arquivo, destino, progresso):
    """Baixa e confere a impressao digital: so fica o que e igual ao publicado."""
    conta, lido = hashlib.sha256(), 0
    req = urllib.request.Request(arquivo["url"], headers={"User-Agent": f"alezyn.gg/{VERSAO}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(destino, "wb") as saida:
            while True:
                parte = r.read(256 * 1024)
                if not parte:
                    break
                saida.write(parte)
                conta.update(parte)
                lido += len(parte)
                if arquivo["tamanho"]:
                    progresso(min(100, lido * 100 // arquivo["tamanho"]))
        if conta.hexdigest() != arquivo["sha256"]:
            raise ErroAtualizacao("arquivo diferente do publicado")
    except (OSError, ErroAtualizacao) as e:
        destino.unlink(missing_ok=True)
        raise ErroAtualizacao(str(e))


def trocar_programa(novo):
    """O Windows deixa renomear um programa aberto: o atual vira '_anterior' e o novo entra."""
    atual = Path(sys.executable)
    anterior = atual.with_name(atual.stem + "_anterior" + atual.suffix)
    try:
        anterior.unlink(missing_ok=True)
        atual.rename(anterior)
    except OSError as e:
        raise ErroAtualizacao(str(e))
    try:
        novo.rename(atual)
        os.chmod(atual, 0o755)
        subprocess.Popen([str(atual), "--atualizado"], cwd=PASTA, close_fds=True,
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    except OSError as e:                       # desfaz: volta o que estava funcionando
        atual.unlink(missing_ok=True)
        anterior.rename(atual)
        raise ErroAtualizacao(str(e))


# ---- a base de runas pronta
TABELAS = ("partidas", "picks", "itens", "feiticos", "habilidades", "desempenho")


def gerar_pacote():
    """Copia as runas para um zip publicavel. O codigo de cada partida vira um numero solto,
    para ninguem conseguir chegar aos jogadores a partir dele. Devolve partidas e bytes."""
    novo, zipado = PASTA / "base_gerando.tmp", PASTA / "base_zip.tmp"
    novo.unlink(missing_ok=True)
    con = sqlite3.connect(novo)
    try:
        con.executescript(ESQUEMA)
        con.execute("ATTACH ? AS de", (str(BANCO),))
        con.execute("CREATE TEMP TABLE troca (id TEXT PRIMARY KEY, n INTEGER)")
        ids = [i for i, in con.execute("SELECT DISTINCT partida FROM de.picks")]
        random.shuffle(ids)
        con.executemany("INSERT INTO troca VALUES (?,?)", [(i, n) for n, i in enumerate(ids, 1)])
        con.execute("INSERT INTO partidas SELECT t.n, p.patch FROM de.partidas p "
                    "JOIN troca t ON t.id=p.id ORDER BY t.n")
        for tabela in TABELAS[1:]:
            colunas = [c[1] for c in con.execute(f"PRAGMA table_info({tabela})")][1:]
            nomes = ", ".join(f"x.{c}" for c in colunas)
            con.execute(f"INSERT INTO {tabela} SELECT t.n, {nomes} FROM de.{tabela} x "
                        "JOIN troca t ON t.id=x.partida ORDER BY t.n")
        con.commit()
        con.execute("DETACH de")
        con.execute("VACUUM")
    finally:
        con.close()
    with zipfile.ZipFile(zipado, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(novo, "base.db")
    novo.unlink(missing_ok=True)
    zipado.replace(PACOTE)
    return len(ids), PACOTE.stat().st_size


def abrir_pacote(zipado, destino):
    """Descompacta e confere. Se algo estiver errado, nao deixa nada no destino."""
    try:
        with zipfile.ZipFile(zipado) as z:
            dentro = z.getinfo("base.db")
            if dentro.file_size > 2 * 1024 ** 3:
                raise ErroAtualizacao("base grande demais")
            with z.open(dentro) as de, open(destino, "wb") as para:
                while True:
                    parte = de.read(1024 * 1024)
                    if not parte:
                        break
                    para.write(parte)
        con = sqlite3.connect(destino)
        try:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ErroAtualizacao("base danificada")
            for t in TABELAS[:5]:              # bases antigas nao tem o desempenho
                con.execute(f"SELECT 1 FROM {t} LIMIT 1")
            if not contar(con):
                raise ErroAtualizacao("base vazia")
        finally:
            con.close()
    except (OSError, KeyError, zipfile.BadZipFile, sqlite3.Error, ErroAtualizacao) as e:
        destino.unlink(missing_ok=True)
        raise ErroAtualizacao(str(e))


def melhor_banco():
    """O que voce coletou ou a base pronta: vale o de patch mais novo e, no empate, o maior."""
    def nota(caminho):
        try:
            con = sqlite3.connect(caminho)
            try:
                patches = [p for p, in con.execute("SELECT DISTINCT patch FROM picks")]
                return max(map(ordem_patch, patches), default=()), contar(con)
            finally:
                con.close()
        except sqlite3.Error:
            return (), -1
    return BASE if BASE.exists() and nota(BASE) > nota(BANCO) else BANCO


# ------------------------------------------------ itens completos e fim de partida
JUNTOS = set()         # pares de itens que alguem ja fechou na mesma partida


def aprender_pares(caminho, tipos):
    """Alguns itens nao podem ir juntos. Quem nunca apareceu junto em partida nenhuma, eu nao junto."""
    pares = set()
    try:
        con = sqlite3.connect(caminho)
        try:
            for lista, in con.execute("SELECT itens FROM itens"):
                prontos = sorted({x for x in map(int, lista.split(",")) if tipos.get(x) == "item"})
                pares.update(itertools.combinations(prontos, 2))
        finally:
            con.close()
    except sqlite3.Error:
        return
    JUNTOS.update(pares)


def montar_itens(opcoes, tipos, combina, nota):
    """Comeca pelo melhor e vai somando itens que as pessoas fazem juntos: ate cinco e uma bota."""
    fica = []

    def valor(d):
        return nota(d, sum(combina(d["id"], f["id"]) for f in fica) / len(fica) if fica else 1)
    while len(fica) < 5:
        cabem = [d for d in opcoes if tipos[d["id"]] == "item" and d not in fica and all(
            not JUNTOS or tuple(sorted((d["id"], f["id"]))) in JUNTOS for f in fica)]
        if not cabem:
            break
        fica.append(max(cabem, key=valor))
    botas = [d for d in opcoes if tipos[d["id"]] == "bota"]
    return fica + ([max(botas, key=valor)] if botas else [])


POSICOES = {"TOP": "TOP", "JUNGLE": "JUNGLE", "MIDDLE": "MIDDLE", "MID": "MIDDLE",
            "BOTTOM": "BOTTOM", "BOT": "BOTTOM", "ADC": "BOTTOM", "UTILITY": "UTILITY",
            "SUPPORT": "UTILITY"}
CONTAS = {"abates": ("CHAMPIONS_KILLED",), "mortes": ("NUM_DEATHS",), "assistencias": ("ASSISTS",),
          "farm": ("MINIONS_KILLED", "NEUTRAL_MINIONS_KILLED"), "ouro": ("GOLD_EARNED",),
          "dano": ("TOTAL_DAMAGE_DEALT_TO_CHAMPIONS",), "sofrido": ("TOTAL_DAMAGE_TAKEN",),
          "visao": ("VISION_SCORE",)}


def ler_fim(bloco):
    """Placar que o LoL mostra no fim -> so voce e o oponente da lane, sem nome de ninguem."""
    def linha(p):
        def numero(chave):
            try:
                return int(float((p.get("stats") or {}).get(chave) or 0))
            except (TypeError, ValueError):
                return 0
        onde = str(p.get("detectedTeamPosition") or p.get("selectedPosition") or "").upper()
        return dict({n: sum(map(numero, chaves)) for n, chaves in CONTAS.items()},
                    campeao=p.get("championId"), lane=POSICOES.get(onde, ""),
                    itens=[i for i in (p.get("items") or [])[:6] if i])
    try:
        times = bloco["teams"]
        eu, time_meu = next((p, t) for t in times for p in t["players"] if p.get("isLocalPlayer"))
        meu = linha(eu)
        outros = [linha(p) for t in times if t is not time_meu for p in t["players"]]
        segundos = int(bloco.get("gameLength") or 0)
        if not meu["campeao"] or segundos <= 0:
            return None
        rival = next((o for o in outros if meu["lane"] and o["lane"] == meu["lane"]),
                     outros[0] if len(outros) == 1 else None)
        return dict(jogo=bloco.get("gameId"), venceu=bool(time_meu.get("isWinningTeam")),
                    segundos=segundos, voce=meu, rival=rival)
    except (KeyError, TypeError, ValueError, AttributeError, StopIteration):
        return None


def ler_historico():
    try:
        lista = json.loads(HISTORICO.read_text(encoding="utf-8"))
        return lista if isinstance(lista, list) else []
    except (OSError, ValueError):
        return []


def guardar_historico(fim):
    """Seus proprios resultados, so neste PC. Devolve os anteriores com o mesmo campeao."""
    antes = ler_historico()
    if fim["segundos"] >= 300 and all(p.get("jogo") != fim["jogo"] for p in antes):
        novo = dict(fim["voce"], jogo=fim["jogo"], venceu=fim["venceu"], segundos=fim["segundos"],
                    rival=fim["rival"] and fim["rival"]["campeao"], dia=time.strftime("%Y-%m-%d"))
        try:
            HISTORICO.write_text(json.dumps((antes + [novo])[-300:]), encoding="utf-8")
        except OSError:
            pass
    return [p for p in antes if p.get("campeao") == fim["voce"]["campeao"]
            and p.get("jogo") != fim["jogo"] and p.get("segundos")]


# ================================================================ estatistica
class Dados:
    def __init__(self, caminho):
        self.caminho = caminho
        self.con = sqlite3.connect(caminho)
        patches = [r[0] for r in self.con.execute("SELECT DISTINCT patch FROM partidas")]
        patches = [p for p in patches if p.count(".") == 1]
        patches.sort(key=lambda p: tuple(int(x) for x in p.split(".")))
        self.patches = patches[-2:]            # patch atual e o anterior
        self.memo = {}                         # respostas ja calculadas
        self.freq = defaultdict(Counter)       # campeao -> lane -> jogos
        for campeao, lane, n in self._sql("SELECT campeao, lane, COUNT(*) FROM picks "
                                          "WHERE {p} GROUP BY campeao, lane"):
            self.freq[campeao][lane] = n

    def _sql(self, sql, *args):
        marcas = ",".join("?" * len(self.patches)) or "NULL"
        return self.con.execute(sql.replace("{p}", f"patch IN ({marcas})"),
                                (*self.patches, *args)).fetchall()

    def lane_principal(self, campeao):
        c = self.freq.get(campeao)
        return c.most_common(1)[0][0] if c else None

    def adivinhar_oponente(self, inimigos, lane):
        """O cliente nao diz a lane dos inimigos: escolhe a divisao mais provavel."""
        inimigos = [i for i in inimigos if i][:5]
        melhor, melhor_nota = None, -math.inf
        for ordem in itertools.permutations(LANES, len(inimigos)):
            nota = 0.0
            for campeao, l in zip(inimigos, ordem):
                c = self.freq.get(campeao, {})
                nota += math.log((c.get(l, 0) + 0.5) / (sum(c.values()) + 2.5))
            if nota > melhor_nota:
                melhor, melhor_nota = ordem, nota
        if not melhor or lane not in melhor:
            return None
        return inimigos[melhor.index(lane)]

    def _extra(self, coluna, tabela, campeao, lane):
        return self._sql(f"SELECT {coluna}, p.inimigo, p.venceu FROM picks p JOIN {tabela} x "
                         "ON x.partida=p.partida AND x.campeao=p.campeao "
                         "WHERE p.{p} AND p.campeao=? AND p.lane=?", campeao, lane)

    def lembrar(self, funcao, *args):
        chave = (funcao.__name__, *args)
        if chave not in self.memo:
            self.memo[chave] = funcao(*args)
        return self.memo[chave]

    def feiticos_usados(self, campeao, lane, rival):
        """O par mais usado, dando mais peso a quem enfrentou esse rival."""
        linhas = self._extra("x.f1, x.f2", "feiticos", campeao, lane)
        if len(linhas) < EXTRA_MINIMO:
            return None
        todos = Counter((a, b) for a, b, _, _ in linhas)
        contra = Counter((a, b) for a, b, r, _ in linhas if r == rival)
        soma = sum(contra.values())
        uso = {p: (contra[p] + PESO_MATCHUP * n / len(linhas)) / (soma + PESO_MATCHUP)
               for p, n in todos.items()}
        par = max(uso, key=uso.get)
        return dict(par=par, uso=uso[par], n=len(linhas))

    def habilidades(self, campeao, lane):
        """Qual habilidade completar primeiro e o que pegar nos tres primeiros niveis."""
        linhas = [o.split(",") for o, _, _ in self._extra("x.ordem", "habilidades", campeao, lane)]
        if len(linhas) < 3:
            return None

        def prioridade(ordem):
            def quando(h):                     # nivel em que chegou a 5 pontos, ou pontos que tem
                onde = [i for i, x in enumerate(ordem) if x == h]
                return (0, onde[4]) if len(onde) >= 5 else (1, -len(onde))
            return tuple(sorted("123", key=quando))
        melhor, vezes = Counter(map(prioridade, linhas)).most_common(1)[0]
        inicio = Counter(tuple(o[:3]) for o in linhas).most_common(1)[0][0]
        return dict(ordem=melhor, inicio=inicio, n=len(linhas), uso=vezes / len(linhas))

    def itens(self, campeao, lane, rival, tipos):
        """As duas montagens completas, cinco itens e a bota. 'tipos' diz o que e item completo."""
        linhas = self._extra("x.itens", "itens", campeao, lane)
        if len(linhas) < EXTRA_MINIMO:
            return None
        total, total_m = len(linhas), sum(r == rival for _, r, _ in linhas)
        base = sum(v for _, _, v in linhas) / total
        dados = defaultdict(lambda: [0, 0, 0, 0])
        for lista, r, venceu in linhas:
            for i in {int(x) for x in lista.split(",")}:
                if i in tipos:
                    d, contra = dados[i], r == rival
                    d[0] += 1
                    d[1] += venceu
                    d[2] += contra
                    d[3] += venceu * contra
        fim = []
        for i, (n, v, nm, vm) in dados.items():
            geral = (v + 20 * base) / (n + 20)
            fim.append(dict(id=i, n=n, chance=(vm + 20 * geral) / (nm + 20),
                            uso=(nm + 20 * n / total) / (total_m + 20)))
        bastante = [d for d in fim if d["n"] >= max(4, total * 0.05)]
        vezes, pares = {d["id"]: d["n"] for d in fim}, Counter()
        for lista, _, _ in linhas:
            pares.update(itertools.combinations(
                sorted(i for i in {int(x) for x in lista.split(",")} if i in tipos), 2))

        def combina(a, b):
            """Acima de 1, quem faz um costuma fazer o outro; perto de 0, sao montagens diferentes."""
            return (pares[min(a, b), max(a, b)] + 1) / (vezes[a] * vezes[b] / total + 1)
        return dict(mais=montar_itens(fim, tipos, combina, lambda d, c: d["uso"] * c),
                    vence=montar_itens(bastante, tipos, combina,
                                       lambda d, c: d["chance"] * min(1, 0.4 + 0.6 * c)),
                    n=total, nm=total_m)

    def medias(self, campeao, lane, rival):
        """Como costuma ir quem joga esse campeao; contra o rival, quando ha partidas."""
        try:
            linhas = self._extra("x.minutos, x.abates, x.mortes, x.assistencias, x.farm, x.ouro, "
                                 "x.dano, x.sofrido, x.visao", "desempenho", campeao, lane)
        except sqlite3.OperationalError:           # base antiga, sem esses dados
            return None
        contra = [l for l in linhas if l[9] == rival]
        usa = contra if len(contra) >= EXTRA_MINIMO else linhas
        if len(usa) < EXTRA_MINIMO:
            return None
        minutos = sum(l[0] for l in usa)
        nomes = ("abates", "mortes", "assistencias", "farm", "ouro", "dano", "sofrido", "visao")
        return dict({n: sum(l[i] for l in usa) / minutos for i, n in enumerate(nomes, 1)},
                    n=len(usa), contra=usa is contra)

    def counters(self, rival, lane, livres=None, quantos=3):
        """Quem mais ganha desse rival na lane. Poucos jogos puxam a nota para a media."""
        geral = {c: (v + 15) / (n + 30) for c, n, v in self._sql(
            "SELECT campeao, COUNT(*), SUM(venceu) FROM picks WHERE {p} AND lane=? "
            "GROUP BY campeao", lane)}
        achados = []
        for c, n, v in self._sql("SELECT campeao, COUNT(*), SUM(venceu) FROM picks WHERE {p} "
                                 "AND lane=? AND inimigo=? GROUP BY campeao", lane, rival):
            if n < COUNTER_MINIMO or c == rival or (livres and c not in livres):
                continue
            chance = (v + 20 * geral.get(c, 0.5)) / (n + 20)
            if chance > 0.5:
                achados.append(dict(campeao=c, n=n, chance=chance))
        return sorted(achados, key=lambda a: -a["chance"])[:quantos]

    def recomendar(self, campeao, lane, inimigo=None):
        """Devolve ate duas opcoes. Agrupa por runa essencial + arvore secundaria."""
        linhas = self._sql("SELECT inimigo, estilo1, estilo2, runas, venceu FROM picks "
                           "WHERE {p} AND campeao=? AND lane=?", campeao, lane)
        if not linhas:
            return []
        grupos = {}
        for rival, e1, e2, runas, venceu in linhas:
            chave = (runas.split(",", 1)[0], e2)
            g = grupos.setdefault(chave, dict(e1=e1, e2=e2, n=0, v=0, nm=0, vm=0,
                                              paginas=Counter()))
            contra = rival == inimigo
            g["n"] += 1
            g["v"] += venceu
            g["nm"] += contra
            g["vm"] += venceu * contra
            g["paginas"][runas] += 1
        total = len(linhas)
        total_m = sum(g["nm"] for g in grupos.values())
        base = sum(g["v"] for g in grupos.values()) / total
        for g in grupos.values():
            geral = (g["v"] + PESO_LANE * base) / (g["n"] + PESO_LANE)
            g["chance"] = (g["vm"] + PESO_MATCHUP * geral) / (g["nm"] + PESO_MATCHUP)
            g["uso"] = (g["nm"] + PESO_MATCHUP * g["n"] / total) / (total_m + PESO_MATCHUP)

        usada = max(grupos.values(), key=lambda g: g["uso"])
        usada["titulo"] = "Mais usada"
        resto = [g for g in grupos.values()
                 if g is not usada and g["n"] >= JOGOS_MINIMO and g["uso"] >= USO_MINIMO]
        opcoes = [usada]
        if not resto and len(grupos) > 1:      # pouca partida: ainda assim da duas opcoes
            segunda = max((g for g in grupos.values() if g is not usada),
                          key=lambda g: (g["uso"], g["chance"]))
            segunda["titulo"] = "Segunda mais usada"
            opcoes.append(segunda)
        elif resto:
            melhor = max(resto, key=lambda g: g["chance"])
            if melhor["chance"] > usada["chance"]:
                melhor["titulo"] = "Maior chance de vitória"
            else:
                usada["titulo"] = "Mais usada e maior chance de vitória"
                melhor["titulo"] = "Segunda opção"
            opcoes.append(melhor)
        for g in opcoes:
            g["runas"] = [int(x) for x in g["paginas"].most_common(1)[0][0].split(",")]
        return opcoes


# ================================================================ cliente do LoL
class SemCliente(Exception):
    pass


class ErroCliente(Exception):
    pass


def combinar_feiticos(d, f, atual, lane):
    """Junta o que voce pediu com o que ja esta no LoL, sem repetir feitico."""
    if not d and not f:
        return None
    if not f:                                  # so o D foi pedido: se ja estava no F, inverte
        f = atual[0] if atual[1] == d else atual[1]
    elif not d:
        d = atual[1] if atual[0] == f else atual[0]
    if lane == "JUNGLE" and GOLPEAR not in (d, f):
        if f == FLASH:
            d = GOLPEAR
        else:
            f = GOLPEAR
    return (d, f) if d and f and d != f else None


class Cliente:
    """API local do cliente do LoL, com porta e senha lidas do lockfile."""

    def __init__(self, pasta=None):
        self.bots = []
        if pasta:
            self.locais = [Path(pasta) / "lockfile"]
        else:
            self.locais = [Path(f"{d}:/{p}/League of Legends/lockfile") for d in "CDEFG"
                           for p in ("Riot Games", "Games", "Jogos", "Jogos/Riot Games")]
            try:                               # onde o instalador da Riot diz que esta
                inst = json.loads(Path("C:/ProgramData/Riot Games/RiotClientInstalls.json")
                                  .read_text(encoding="utf-8"))
                self.locais[:0] = [Path(p) / "lockfile" for p in inst["associated_client"]
                                   if "League of Legends" in p]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        self.ssl = ssl.create_default_context()
        self.ssl.check_hostname = False        # certificado proprio, so 127.0.0.1
        self.ssl.verify_mode = ssl.CERT_NONE

    def chamar(self, metodo, caminho, corpo=None):
        for arq in self.locais:
            try:
                _, _, porta, senha, proto = arq.read_text().strip().split(":")
                break
            except (OSError, ValueError):
                continue
        else:
            raise SemCliente()
        cred = base64.b64encode(f"riot:{senha}".encode()).decode()
        req = urllib.request.Request(
            f"{proto}://127.0.0.1:{porta}{caminho}", method=metodo,
            data=None if corpo is None else json.dumps(corpo).encode(),
            headers={"Authorization": f"Basic {cred}", "Content-Type": "application/json"})
        ctx = self.ssl if proto == "https" else None
        try:
            with urllib.request.urlopen(req, timeout=5, context=ctx) as r:
                texto = r.read()
                return json.loads(texto) if texto else None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise ErroCliente(e.read().decode("utf-8", "replace")[:200])
        except (urllib.error.URLError, OSError):
            raise SemCliente()

    def por_feiticos(self, d, f, lane):
        """Ajusta D e F na selecao. 0 = nao mexer. Devolve o par colocado ou None."""
        jogo = self.chamar("GET", "/lol-gameflow/v1/session") or {}
        modo = (jogo.get("map") or {}).get("gameMode") or "CLASSIC"
        if modo not in ("CLASSIC", "PRACTICETOOL"):
            return None                        # ARAM e afins tem feiticos proprios
        s = self.chamar("GET", "/lol-champ-select/v1/session") or {}
        eu = next((j for j in s.get("myTeam", [])
                   if j.get("cellId") == s.get("localPlayerCellId")), {})
        atual = eu.get("spell1Id") or 0, eu.get("spell2Id") or 0
        par = combinar_feiticos(d, f, atual, lane)
        if not par or par == atual:
            return None
        self.chamar("PATCH", "/lol-champ-select/v1/session/my-selection",
                    {"spell1Id": par[0], "spell2Id": par[1]})
        return par

    def fase(self):
        return self.chamar("GET", "/lol-gameflow/v1/gameflow-phase")

    def fim_de_jogo(self):
        try:
            return ler_fim(self.chamar("GET", "/lol-end-of-game/v1/eog-stats-block"))
        except ErroCliente:                    # o placar ainda nao ficou pronto
            return None

    def aceitar(self):
        """Aceita a partida encontrada, se voce ainda nao respondeu."""
        r = self.chamar("GET", "/lol-matchmaking/v1/ready-check") or {}
        if r.get("state") != "InProgress" or r.get("playerResponse") != "None":
            return False
        self.chamar("POST", "/lol-matchmaking/v1/ready-check/accept")
        return True

    def tempo_jogo(self):
        """Segundos de jogo pela API oficial da partida; None fora dela ou carregando."""
        try:
            with urllib.request.urlopen("https://127.0.0.1:2999/liveclientdata/gamestats",
                                        timeout=2, context=self.ssl) as r:
                return float(json.load(r)["gameTime"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def bots_inimigos(self):
        """Bots do outro time, lidos da sala personalizada antes da selecao."""
        try:
            sala = self.chamar("GET", "/lol-lobby/v2/lobby") or {}
            conf, eu = sala.get("gameConfig") or {}, (sala.get("localMember") or {}).get("puuid")
            times = [conf.get("customTeam100") or [], conf.get("customTeam200") or []]
            meu = next((t for t in times if any(eu and m.get("puuid") == eu for m in t)), None)
            if meu is None:
                return []
            outro = times[1] if meu is times[0] else times[0]
            return [m["botChampionId"] for m in outro if m.get("botChampionId")]
        except (ErroCliente, AttributeError, TypeError):
            return []

    def selecao(self):
        """None fora da selecao; senao (campeao, lane, inimigos, confirmado)."""
        s = self.chamar("GET", "/lol-champ-select/v1/session")
        if not s:
            self.bots = self.bots_inimigos()   # na selecao o LoL nao mostra os bots
            return None
        eu = next((j for j in s.get("myTeam", [])
                   if j.get("cellId") == s.get("localPlayerCellId")), None)
        if not eu:
            return None
        campeao = eu.get("championId") or eu.get("championPickIntent") or 0
        lane = (eu.get("assignedPosition") or "").upper()
        inimigos = [j.get("championId") or 0 for j in s.get("theirTeam", [])]
        inimigos = tuple(inimigos + [b for b in self.bots if b not in inimigos])
        # confirmado = sua escolha foi travada; modos sem escolha ja comecam travados
        minhas = [x for rodada in s.get("actions") or [] for x in rodada
                  if x.get("type") == "pick" and x.get("actorCellId") == eu["cellId"]]
        travado = bool(eu.get("championId")) and all(x.get("completed") for x in minhas)
        return campeao, lane if lane in LANES else "", inimigos, travado

    def pagina_atual(self):
        """Pagina selecionada no LoL, se puder ser trocada."""
        pag = self.chamar("GET", "/lol-perks/v1/currentpage") or {}
        return pag if pag.get("id") and pag.get("name") and pag.get("isDeletable") else None

    def disponiveis(self):
        """Campeoes que voce tem e que ninguem baniu nem pegou."""
        return frozenset(self.chamar("GET", "/lol-champ-select/v1/pickable-champion-ids") or [])

    def aplicar(self, nome, opcao, trocar=None):
        # so troca a pagina "Alezyn" (criada por voce ou pelo app) ou a que voce mandou
        for pag in self.chamar("GET", "/lol-perks/v1/pages") or []:
            dele = pag.get("name", "").strip().lower().startswith((PREFIXO.lower(), "[auto]"))
            if dele and pag.get("isDeletable", True):
                self.chamar("DELETE", f"/lol-perks/v1/pages/{pag['id']}")
        if trocar:
            self.chamar("DELETE", f"/lol-perks/v1/pages/{trocar['id']}")
        try:
            self.chamar("POST", "/lol-perks/v1/pages", {
                "name": f"{PREFIXO} {nome}", "primaryStyleId": opcao["e1"],
                "subStyleId": opcao["e2"], "selectedPerkIds": opcao["runas"],
                "current": True})
        except ErroCliente:
            if trocar:                         # nao deu: devolve a sua pagina
                campos = ("name", "primaryStyleId", "subStyleId", "selectedPerkIds")
                self.chamar("POST", "/lol-perks/v1/pages",
                            {**{k: trocar[k] for k in campos}, "current": True})
            raise


def limpar_html(t):
    t = re.sub(r"<br ?/?>|</li>", " ", t)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", t)).split())


def carregar_nomes(idioma="pt"):
    """Nomes, icones e descricoes no idioma pedido (Data Dragon), com cache local."""
    def baixar(c):
        with urllib.request.urlopen(DDRAGON + c, timeout=8) as r:
            return json.load(r)
    cache = PASTA / f"nomes_cache_v4_{idioma}.json"
    chaves = ("campeoes", "ids", "runas", "icones", "descr", "slot", "itens", "faz", "tipo")
    try:
        versao = baixar("/api/versions.json")[0]
        base = f"/cdn/{versao}/data/{'en_US' if idioma == 'en' else 'pt_BR'}"
        n = {"versao": versao, **{k: {} for k in chaves}}
        for c in baixar(base + "/champion.json")["data"].values():
            n["campeoes"][c["key"]], n["ids"][c["key"]] = c["name"], c["id"]
        for arvore in baixar(base + "/runesReforged.json"):
            n["runas"][str(arvore["id"])] = arvore["name"]
            n["icones"][str(arvore["id"])] = arvore["icon"]
            for linha, slot in enumerate(arvore["slots"]):
                for r in slot["runes"]:
                    k = str(r["id"])
                    n["runas"][k], n["icones"][k], n["slot"][k] = r["name"], r["icon"], linha
                    n["descr"][k] = limpar_html(r.get("shortDesc", ""))
        for k, item in baixar(base + "/item.json")["data"].items():
            preco, bota = item["gold"]["total"], "Boots" in item.get("tags", [])
            if item.get("maps", {}).get("11") and preco >= (900 if bota else 2000):
                texto = limpar_html(item.get("description", ""))
                n["itens"][k], n["tipo"][k] = item["name"], "bota" if bota else "item"
                n["faz"][k] = texto if len(texto) < 260 else texto[:250].rsplit(" ", 1)[0] + "..."
        cache.write_text(json.dumps(n, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError, KeyError):
        n = (json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else
             {"versao": "", **{k: {} for k in chaves}})
    fim = {k: {int(i): v for i, v in n[k].items()} for k in chaves}
    return {**fim, "versao": n["versao"], "runas": {**FRAGMENTOS, **fim["runas"]}}


LOGOS = {27: "iVBORw0KGgoAAAANSUhEUgAAABsAAAAbCAYAAACN1PRVAAAEmUlEQVR42r2Wa4hVVRTHf2vvfc65znVe1yTKx1SYlBaUYIJGRQVBWUYxQc8PQYVWEJEJ2oMiDae+OYbfKnwQhPTSHpJRapRFzlQgPpossZkpm7lep3ndc85efTij6djcOxW0vh04Z/33b521/2sJgD6LkefwuuKeawnNo6R6JaoFwPDPwyPSi5VdlP0aWbnhkxP5RZubrbz5ZqpP3buaQJ7AGEOcgir/OkQgsOC9J9aX5YX1y7S52QqALr97NY35Jyn1exBFMICMeXQFIxXlFMWDCvV5Q7G/RVZtXCa64q6rCILPSNMEsJVEToYzkPjxMCqQYq0jjq82GLOUDFCqComAwKGegZPPVYqd5bQCxiw1wALilGrN4IEE5f73DzDn9T3cu3U/ZVV05PgVwozkX2CAxpFmGJMq9YqJHO/t/50Ne3+jPnK8se8ob+07iokc3mtluix/47haW4yQxilr27uoDS0A9ZHllfYukuEEY2RcTVpVLKOybPuhh91dfeRDS+KVfGD5pruPrQd7kMiRev3vYiKCJkprW1fWRwqxV1QhMIa17Z34OEXGQVdRLNWM6tNDvez6pURd6Ei8cnY+IFGlNrJ82dnHxx29mMhWpTPV+havtLZ1IkCiSl1kee3GiyjkHHGqWBFa2zrRRBGRfyeWUTm+OHyMTw6XaMwFlIYSbr1wMnNmNHDbzMmUhhMaco4dR0rs/KmY0VWwOVORSqF1TyepVxLvmZQPWXzJJLzkeWj2JM6eGBGnHgXWtHWCakVXMGNShY62IyU++qlIIefoHVbumJaj6Yp59N33PFPmzefOphzFslKIHNt/PsZXh0uY0I1JZyr9sNa2ToZTxSM0mJgHF15DuuhRZGIDyc1LeOCW6yjYhAQh8ZrRydjuYM50dMUElr2dfWzp6M2oBsssmjWFmQ8/w2CYJxgYYtDVcP7ip7n90ukUB4YpTAj48Mci3x45PibdGWKqIDa7P/2Zp5EPHY/MLsCOzdkLgc1O/9lmllxcT20uRFUZSj1rR+iqknkFG1o6fu3j7YM9FHIBvUMJN13QyKyms/CfbyG3bT2aD8lt34Tf+Q4zp53FohkFegdjCjnHux097Ovuw4YWP4rOjJ54GGFdezfHh1OcESIrPHL5ueAVranDff0BuVdfxO3eAjV14D0PX3YOEwKLERiIPevau/52/JjTe0LAK98f7Qegu7/M9dMbmDO1Hl9OMrtyAaZjDxiHEfDlhEun1HHDeY1098cAfHe0H1LFjLrkDigi0oiqKiqI8NjcKRw6PkRtYFmxoAk9tRyqENaA/jWp1SvL50/nQHGQ3qGYx+dOBSP4RLEimbWoFkWfvuc9QreQcpKOrAXgDH8MxARWiCKHxp6KTqTZN+VyynDqqc0HEJ88TEroLOVki8H7l0j1xC9TAB+nTIwckTP4akIjd1ITT+iE2pzDl9NTmgAlVfD+JSMrN+2gnLRQV+NAFSU1IllRq29Rp60nqllJjYiiZPtgXY2jnLTIyk07jDY3W1m1cRmlwRYCC5GzSObf49QZtd2MDMHIWQILpcEWWbXxlL3xf9qI/wR88Td4qQTjowAAAABJRU5ErkJggg==",
         32: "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",
         36: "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",
         45: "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",
         54: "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",
         72: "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"}


IDIOMA = "pt"
EM_INGLES = {
    "Melhor das duas": "Best of both", "Desligada": "Off", "P": "S", "G": "L",
    "Automático": "Automation", "Runa automática": "Auto runes", "Aceitar partida": "Auto accept",
    "Sugerir counter": "Suggest counter", "Feitiço mais usado": "Most used spells",
    "Dados": "Data", "Fechar dados": "Hide data", "Vale para todos os campeões.":
        "Applies to every champion.",
    "Tamanho da janela": "Window size",
    "Auto se ajusta ao seu monitor. P, M e G fixam o tamanho, sem passar da tela.":
        "Auto fits your monitor. S, M and L fix the size without going off screen.",
    "Cria a página de runas no LoL assim que você confirma o campeão. Melhor das duas usa a de "
    "maior chance quando há bastante jogo; senão, a mais usada.":
        "Creates the rune page in LoL as soon as you lock in. Best of both uses the best odds when "
        "there are plenty of games, otherwise the most used.",
    "Quando a fila encontra partida, apita, espera 3 segundos e aceita. Dá tempo de recusar.":
        "When a match is found, it beeps, waits 3 seconds and accepts. You have time to decline.",
    "Antes de você confirmar o campeão, mostra quem mais vence o provável inimigo da sua lane.":
        "Before you lock in, shows who beats your likely lane opponent most.",
    "Coloca sozinho os feitiços mais comuns do campeão que você escolher. O Flash fica na sua "
    "tecla de sempre.": "Sets the most common spells for the champion you pick. Flash stays on "
        "your usual key.",
    "Para guardar um par só para um campeão, troque durante a seleção.":
        "To save a pair for one champion only, change it in champion select.",
    "Desligado": "Off", "Ligado": "On", "Mais usada": "Most used", "Maior chance": "Best odds",
    "Automática": "Automatic", "Maior chance de vitória": "Best win chance",
    "Mais usada e maior chance de vitória": "Most used and best win chance",
    "Segunda opção": "Second option", "Segunda mais usada": "Second most used",
    "Topo": "Top", "Selva": "Jungle", "Meio": "Mid", "Atirador": "Bot", "Suporte": "Support",
    "Incendiar": "Ignite", "Teleporte": "Teleport", "Fantasma": "Ghost", "Curar": "Heal",
    "Barreira": "Barrier", "Exaustão": "Exhaust", "Purificar": "Cleanse", "Golpear": "Smite",
    "Vida por nível": "Scaling health", "Vel. de ataque": "Attack speed",
    "Aceleração": "Ability haste", "Força adaptativa": "Adaptive force",
    "Vel. de movimento": "Move speed", "Vida": "Health", "Tenacidade": "Tenacity",
    "Ganha vida conforme sobe de nível.": "Grants health as you level up.",
    "Ataca mais rápido.": "You attack faster.",
    "Habilidades recarregam mais rápido.": "Your abilities come back sooner.",
    "Dá dano de ataque ou poder de habilidade, o que combinar com seu campeão.":
        "Grants attack damage or ability power, whichever suits your champion.",
    "Anda mais rápido.": "You move faster.",
    "Vida extra desde o começo da partida.": "Extra health from the start of the game.",
    "Reduz o tempo de atordoamentos e lentidões em você.":
        "Shortens stuns and slows on you.",
    "LoL fechado": "LoL closed", "Sem resposta": "No response", "LoL conectado": "LoL connected",
    "Em partida": "In game", "Carregando": "Loading", "Você": "You", "Oponente": "Opponent",
    "Runa que o alezyn.gg colocou": "Runes set by alezyn.gg",
    "Boa sorte! Quando a partida acabar, eu mostro como você foi.":
        "Good luck! When the match ends, I'll show how you did.",
    "Escolha seu campeão": "Pick your champion",
    "Assim que você marcar um, as duas runas aparecem aqui.":
        "As soon as you hover one, both rune options show up here.",
    "Abra o LoL quando quiser jogar": "Open LoL when you want to play",
    "Pode deixar o alezyn.gg aberto. Ele percebe sozinho quando a seleção começa.":
        "Leave alezyn.gg open. It notices when champion select starts.",
    "O LoL não respondeu direito": "LoL didn't answer properly",
    "Continuo tentando. Se demorar, reinicie o LoL.":
        "Still trying. If it takes long, restart LoL.",
    "Partida encontrada!": "Match found!",
    "Aceitei por você. Esperando os outros jogadores.":
        "Accepted for you. Waiting for the other players.",
    "Vou aceitar em 3 segundos. Se não quiser, recuse no LoL.":
        "Accepting in 3 seconds. Decline in LoL if you don't want it.",
    "Corre para aceitar no LoL.": "Go accept it in LoL.",
    "Tudo pronto": "All set",
    "Entre numa fila. Quando a seleção começar, eu pulo na sua tela.":
        "Join a queue. When champion select starts, I'll pop up.",
    "Colocar a runa sozinho": "Set runes automatically",
    "Aceitar a partida sozinho": "Accept match automatically",
    "Feitiços": "Summoner spells", "Não mexer": "Don't change", "Usar o padrão": "Use default",
    "só neste campeão": "this champion only", "padrão": "default",
    "Vale para todos. Para um campeão só, troque durante a seleção.":
        "Applies to every champion. To set one only, change it in champion select.",
    "Chave da Riot": "Riot key", "Funcionando": "Working", "Trocar": "Change",
    "Cancelar": "Cancel", "Colocar": "Add", "Usar sem chave": "Skip key",
    "Sem chave: uso as partidas já baixadas": "No key: using matches already downloaded",
    "Ainda não tenho runas aqui. Baixo sozinho quando a base for publicada, ou cole sua chave.":
        "No runes here yet. I'll download them once they're published, or paste your key.",
    "Gerar base para publicar": "Create data pack", "Gerando a base...": "Creating the pack...",
    "Não consegui gerar a base.": "Couldn't create the pack.",
    "Cole sua chave da Riot": "Paste your Riot key", "Pegar chave no site": "Get key on site",
    "Salvar chave": "Save key",
    "Gere uma nova no site e cole aqui. Eu guardo na pasta do app.":
        "Generate a new one on the site and paste it here. I'll save it.",
    "Isso não parece a chave. Ela começa com RGAPI- e tem 42 caracteres.":
        "That doesn't look like the key. It starts with RGAPI- and has 42 characters.",
    "Entre no site com sua conta, copie a chave e cole aqui.":
        "Sign in on the site, copy your key and paste it here.",
    "Sua chave da Riot expirou ou foi recusada. Gere outra no site e cole aqui.":
        "Your Riot key expired or was refused. Generate another and paste it here.",
    "Testando a chave nova...": "Testing the new key...",
    "Preparando a coleta...": "Getting ready to collect...",
    "Conectando com a Riot...": "Connecting to Riot...",
    "Coleta em dia. Procuro partidas novas daqui a pouco.":
        "All caught up. I'll look for new matches soon.",
    "A Riot recusou a chave. Chave nova pode demorar um pouco, tentando de novo...":
        "Riot refused the key. New keys can take a moment, trying again...",
    "Ver dados da coleta": "Show match data", "Esconder dados da coleta": "Hide match data",
    "partidas analisadas": "matches analysed",
    "campeões com boa amostra": "well-sampled champions",
    "Chave da Riot: funcionando": "Riot key: working", "Chave da Riot: colocar": "Riot key: add",
    "Cancelar troca": "Cancel change",
    "Chave da Riot": "Riot key",
    "Partidas e runas": "Matches and runes", "Atualização": "Updates",
    "Aviso de uso": "Usage notice", "Antes de começar": "Before you start",
    "Leia o aviso de uso. Ele só aparece esta vez.":
        "Read the usage notice. It only appears this once.",
    "Aceito": "Accept", "Recusar": "Decline",
    "Para usar o app, você precisa aceitar. Se recusar, ele fecha.":
        "To use the app, you need to accept. If you decline, it closes.",
    "Para que serve": "What it is for", "Use com responsabilidade": "Use it responsibly",
    "O alezyn.gg é para uso pessoal: consultar estatísticas e montar sua página de runas antes da "
    "partida.": "alezyn.gg is for personal use: checking statistics and setting up your rune page "
        "before the match.",
    "Os números são estimativas de partidas já jogadas. Eles ajudam, mas a escolha é sua.":
        "The numbers are estimates from matches already played. They help, but the choice is yours.",
    "Usar versões modificadas, combinar o app com trapaças ou descumprir as regras da Riot pode levar "
    "à suspensão ou ao banimento da sua conta.": "Using modified versions, combining the app with "
        "cheats or breaking Riot's rules can get your account suspended or banned.",
    "Quem decide isso é a Riot. O uso é por sua conta e risco, e o projeto não se responsabiliza por "
    "punições.": "That decision is Riot's. You use the app at your own risk, and the project is not "
        "responsible for penalties.",
    "Opções": "Options", "Voltar": "Back", "Chave da Riot (opcional)": "Riot key (optional)",
    "Você está sem chave, e não precisa de uma: as runas chegam prontas. Com chave, este PC também "
    "coleta partidas.": "You have no key, and you don't need one: runes arrive ready. With a key, "
        "this PC also collects matches.",
    "Chave pessoal salva. Este PC está coletando partidas.":
        "Personal key saved. This PC is collecting matches.",
    "Chave salva. Este PC está coletando partidas.": "Key saved. This PC is collecting matches.",
    "Partidas": "Matches", "Runas coletadas neste PC.": "Runes collected on this PC.",
    "Runas prontas, baixadas do alezyn.gg.": "Ready-made runes, downloaded from alezyn.gg.",
    "Procurar atualização": "Check for updates", "Procurando...": "Checking...",
    "Não encontrei versão mais nova.": "No newer version found.",
    "Encontrei uma versão nova. Volte ao início para atualizar.":
        "Found a new version. Go back to the start screen to update.",
    "Ainda não tenho runas aqui. Elas chegam sozinhas quando forem publicadas.":
        "No runes here yet. They'll arrive by themselves once published.",
    "Tipo da chave": "Key type", "24 horas": "24 hours", "Pessoal": "Personal",
    "Chave da Riot: pessoal": "Riot key: personal",
    "24 horas é a que aparece na página inicial do site. Pessoal é a do produto que a Riot "
    "aprovou, e não vence todo dia.": "24 hours is the one on the site's home page. Personal is the "
        "one from your approved product, and it doesn't expire daily.",
    "Itens": "Items", "Runas": "Runes", "Itens e habilidades": "Items and skills", "Habilidades": "Skills",
    "Mais feitos": "Most built", "Mais vencem": "Win most", "Seus itens": "Your items",
    "Vitória": "Victory", "Derrota": "Defeat", "Seu desempenho": "Your performance",
    "Voltar ao início": "Back to start", "Média": "Average", "Farm por minuto": "CS per minute",
    "KDA": "KDA", "Farm": "CS", "Ouro": "Gold",
    "Dano causado": "Damage dealt", "Dano sofrido": "Damage taken", "Visão": "Vision score",
    "A média aparece quando eu juntar pelo menos 5 partidas com esses dados.":
        "The average appears once I have at least 5 matches with this data.",
    "Primeira partida registrada com esse campeão.": "First match recorded with this champion.", "Usar": "Use",
    "Usar os mais comuns do campeão": "Use the champion's most common",
    "Quem está ganhando fecha mais itens. Use como ideia, não como regra.":
        "Winning players finish more items. Treat this as an idea, not a rule.",
    "Ainda não juntei partidas com os itens desse campeão nessa lane.":
        "I haven't collected item data for this champion in this lane yet.",
    "Ainda não juntei a ordem de habilidades desse campeão nessa lane.":
        "I haven't collected skill orders for this champion in this lane yet.",
    "Sugerir counter provável": "Suggest likely counters",
    "Counter provável": "Likely counters",
    "Espero o inimigo da sua lane escolher. Se já souber quem é, escolha em Contra.":
        "Waiting for your lane opponent to pick. If you know who it is, choose it above.",
    "Ainda não tenho jogos suficientes desse confronto.":
        "I don't have enough games of this matchup yet.",
    "Atualizar": "Update", "Abrir página": "Open page", "Tentar de novo": "Try again",
    "Conferindo e reiniciando...": "Checking and restarting...",
    "Atualização pronta. Entra quando você sair da partida.":
        "Update ready. It will be applied after your game.",
    "Não consegui atualizar. Seu app continua como estava.":
        "Couldn't update. Your app is unchanged.",
    "contra": "vs", "Ainda não sei": "Not known yet", "Qualquer um": "Anyone",
    "Agora não": "Not now", "Apagar e trocar": "Delete and replace",
    "Ainda sem partidas aqui": "No matches here yet",
    "Só achei uma runa para esse campeão por enquanto. A segunda aparece com mais partidas.":
        "Only one rune page found for this champion so far. More matches will bring a second.",
    "Runa automática: ponho a mais usada quando você confirmar o campeão.":
        "Automatic runes: I'll set the most used when you lock in.",
    "Runa automática: ponho a de maior chance quando você confirmar o campeão.":
        "Automatic runes: I'll set the best odds when you lock in.",
    "Runa automática: ponho a melhor das duas quando você confirmar o campeão.":
        "Automatic runes: I'll set the better of the two when you lock in.",
    "chance de vitória": "win chance", "Usar esta runa": "Use these runes",
    "Página criada no LoL": "Page created in LoL", "Criando a página...": "Creating the page...",
    "Amostra pequena, use como palpite.": "Small sample, treat it as a guess.",
    "Não achei o LoL aberto.": "I couldn't find LoL open.",
    "Suas páginas de runa estão cheias. No LoL, selecione uma página sua que possa ser trocada "
    "e clique de novo.": "Your rune pages are full. In LoL, select one of your own pages that "
    "can be replaced and click again.",
    "O alezyn.gg já está aberto.": "alezyn.gg is already open.",
    "alezyn.gg não é endossado pela Riot Games e não reflete as opiniões da Riot Games nem de "
    "ninguém envolvido na produção ou gestão de suas propriedades. Riot Games e suas "
    "propriedades são marcas da Riot Games, Inc.": "alezyn.gg is not endorsed by Riot Games and "
    "does not reflect the views or opinions of Riot Games or anyone officially involved in "
    "producing or managing Riot Games properties. Riot Games and all associated properties are "
    "trademarks or registered trademarks of Riot Games, Inc.",
}
# frases com nomes ou numeros no meio
EM_INGLES_PARTES = [(re.compile(p), e) for p, e in (
    (r"Sua chave da Riot vence em cerca de (.+?)( minutos?)?\.", r"Your Riot key expires in about \1\2."),
    (r"Chave da Riot: (\d+h\d+|\d+ minutos?)", r"Riot key: \1"),
    (r"Não coletei (.+) nessa lane\. Tente outra lane acima\.",
     r"No \1 matches in this lane. Try another lane above."),
    (r"Usada em (.+) das partidas\. (.+) jogos, (.+) contra (.+)\.",
     r"Used in \1 of matches. \2 games, \3 vs \4."),
    (r"Usada em (.+) das partidas\. (.+) jogos\.", r"Used in \1 of matches. \2 games."),
    (r'Suas páginas de runa estão cheias\. Posso apagar a sua página "(.+)" e pôr esta no lugar\?',
     r'Your rune pages are full. Delete your page "\1" and put this one in its place?'),
    (r"O LoL recusou: (.*)", r"LoL refused: \1"),
    (r"O LoL não aceitou os feitiços: (.*)", r"LoL refused the spells: \1"),
    (r"Guardei os feitiços de (.+)\.", r"Saved the spells for \1."),
    (r"Escolha o feitiço do (.)", r"Pick the spell for \1"),
    (r"Coletando partidas: (.+) novas desde que abriu\.",
     r"Collecting matches: \1 new since you opened."),
    (r"Limite da Riot atingido, volto em (.+)s\.", r"Riot limit reached, back in \1s."),
    (r"A coleta tropeçou e volta em 1 minuto\. (.*)", r"Collecting hit a snag, back in 1 minute. \1"),
    (r"Média de quem joga (.+) contra (.+), ajustada para a duração da sua partida\. (.+) jogos\.",
     r"Average of \1 players vs \2, adjusted to your match length. \3 games."),
    (r"Média de quem joga (.+), ajustada para a duração da sua partida\. (.+) jogos\.",
     r"Average of \1 players, adjusted to your match length. \2 games."),
    (r"Suas partidas de (.+)", r"Your \1 matches"),
    (r"Partidas anteriores: (.+)\. Vitórias: (.+)\. Farm por minuto: (.+)\.",
     r"Previous matches: \1. Wins: \2. CS per minute: \3."),
    (r"Itens contra (.+)", r"Items vs \1"), (r"Itens de (.+)", r"Items for \1"),
    (r"Começo: (.+)", r"Start: \1"),
    (r"Mais usados: (.+)", r"Most used: \1"),
    (r"(.+) dos (.+) jogos", r"\1 of \2 games"),
    (r"Usado em (.+)\. Chance (.+)\. (.*)", r"Used in \1. Win chance \2. \3"),
    (r"Quem mais vence (.+) nessa lane", r"Who beats \1 most in this lane"),
    (r"(\d+) jogos", r"\1 games"),
    (r"Versão ([\d.]+) disponível\. O app fecha e abre de novo sozinho\.",
     r"Version \1 is available. The app will close and reopen by itself."),
    (r"Versão ([\d.]+) disponível\.", r"Version \1 is available."),
    (r"Baixando as runas: (\d+)%", r"Downloading runes: \1%"),
    (r"Pronto: base_runas\.zip, com (.+) partidas e (.+) MB\.",
     r"Done: base_runas.zip, \1 matches, \2 MB."),
    (r"Baixando a versão ([\d.]+): (\d+)%", r"Downloading version \1: \2%"),
    (r"Chave salva, vence em cerca de (.+?)( minutos?)?\. Este PC está coletando partidas\.",
     r"Key saved, expires in about \1\2. This PC is collecting matches."),
    (r"Versão ([\d.]+)", r"Version \1"),
    (r"Campeão (\d+)", r"Champion \1"),
)]


def tr(t):
    """Texto no idioma escolhido. O codigo escreve em portugues; aqui vira ingles."""
    if IDIOMA == "pt" or not t:
        return t
    if t in EM_INGLES:
        return EM_INGLES[t]
    for padrao, ingles in EM_INGLES_PARTES:
        m = padrao.fullmatch(t)
        if m:
            return m.expand(ingles).replace("minuto", "minute")
    return t


AUTO = {"": "Desligada", "usada": "Mais usada", "chance": "Maior chance",
        "melhor": "Melhor das duas"}
BASTANTE = 100          # jogos para a "Automática" confiar na chance de vitoria
VALIDADE = 24 * 3600    # chave de desenvolvimento da Riot
FLASH, GOLPEAR = 4, 11
FEITICOS = {4: "Flash", 14: "Incendiar", 12: "Teleporte", 6: "Fantasma", 7: "Curar",
            21: "Barreira", 3: "Exaustão", 1: "Purificar", 11: "Golpear"}
ARTE_FRAGMENTO = {5001: "HealthPlus", 5005: "AttackSpeed", 5007: "CDRScaling",
                  5008: "AdaptiveForce", 5010: "MovementSpeed", 5011: "HealthScaling",
                  5013: "Tenacity"}
FAZ_FRAGMENTO = {
    5001: "Ganha vida conforme sobe de nível.", 5005: "Ataca mais rápido.",
    5007: "Habilidades recarregam mais rápido.",
    5008: "Dá dano de ataque ou poder de habilidade, o que combinar com seu campeão.",
    5010: "Anda mais rápido.", 5011: "Vida extra desde o começo da partida.",
    5013: "Reduz o tempo de atordoamentos e lentidões em você."}
ARTE_FEITICO = {4: "Flash", 14: "Dot", 12: "Teleport", 6: "Haste", 7: "Heal", 21: "Barrier",
                3: "Exhaust", 1: "Boost", 11: "Smite"}


# ================================================================ aparencia
FUNDO, CARTAO, CARTAO2 = "#1a1425", "#271e37", "#352a49"
TEXTO, SUAVE, CORAL, MENTA, AMARELO = "#f6f1fb", "#a99dbd", "#ff7d5c", "#7fdcc0", "#ffc96b"
LARG = 440             # largura de uma coluna, com as margens
PASSO_COL = 412        # distancia entre uma coluna e a seguinte
ALTURA = 640           # altura da tela mais alta, a da selecao
TAMANHOS = (("auto", "Auto"), ("p", "P"), ("m", "M"), ("g", "G"))
MENU = (("riot", "Chave da Riot"),
        ("partidas", "Partidas e runas"), ("versao", "Procurar atualização"),
        ("aviso", "Aviso de uso"))
AVISO_LEGAL = ("alezyn.gg não é endossado pela Riot Games e não reflete as opiniões da Riot Games "
               "nem de ninguém envolvido na produção ou gestão de suas propriedades. Riot Games e "
               "suas propriedades são marcas da Riot Games, Inc.")


def pct(x, casas=0):
    t = f"{x * 100:.{casas}f}%"
    return t.replace(".", ",") if IDIOMA == "pt" else t


def milhar(n):
    return f"{n:,}".replace(",", ".") if IDIOMA == "pt" else f"{n:,}"


def simples(t):
    """Sem acento, espaco ou apostrofo: 'Cho'Gath' -> 'chogath'."""
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(ch for ch in t if ch.isalnum())


def em_png(img, compressao=6):
    saida = io.BytesIO()
    img.save(saida, "PNG", compress_level=compressao)
    return saida.getvalue()


def cantos(img, raio):
    """Arredonda os cantos, com borda suave."""
    grande = Image.new("L", (img.width * 4, img.height * 4), 0)
    ImageDraw.Draw(grande).rounded_rectangle((0, 0, grande.width - 1, grande.height - 1),
                                             raio * 4, fill=255)
    img = img.convert("RGBA")
    img.putalpha(grande.resize(img.size, Image.LANCZOS))
    return img


def ajustar(bruto, tam, raio):
    img = Image.open(io.BytesIO(bruto)).convert("RGBA").resize((tam, tam), Image.LANCZOS)
    return em_png(cantos(img, raio) if raio else img)


def compor_arte(artes, larg, alt, raio):
    """Uma arte de cada lado, escurecendo no meio e embaixo para o texto aparecer."""
    base = Image.new("RGB", (larg, alt), CARTAO)
    cada = larg // len(artes) + (larg % len(artes) > 0)
    for n, bruto in enumerate(artes):
        img = Image.open(io.BytesIO(bruto)).convert("RGB")
        k = max(cada / img.width, alt * 1.15 / img.height)
        img = img.resize((math.ceil(img.width * k), math.ceil(img.height * k)), Image.LANCZOS)
        x = max(0, (img.width - cada) // 2)
        base.paste(img.crop((x, 0, x + cada, alt)), (n * cada, 0))
    sombra = Image.new("L", (64, 64))
    for y in range(64):
        for x in range(64):
            centro = max(0, 1 - abs(x - 31.5) / 20) if len(artes) == 2 else \
                max(0, 1 - abs(x - 31.5) / 20) * max(0, 1 - y / 26)
            baixo = max(0, (y - 26) / 30)
            sombra.putpixel((x, y), round(255 * min(0.94, 0.18 + 0.72 * centro + 0.8 * baixo)))
    sombra = sombra.resize((larg, alt), Image.BICUBIC)
    base = Image.composite(Image.new("RGB", base.size, CARTAO), base, sombra)
    return em_png(cantos(base, raio))


def compor_topo(artes, larg, alt):
    """Topo da selecao: as artes de ponta a ponta, sumindo no fundo do app."""
    base = Image.new("RGB", (larg, alt), FUNDO)
    cada = -(-larg // len(artes))
    for n, bruto in enumerate(artes):
        img = Image.open(io.BytesIO(bruto)).convert("RGB")
        k = max(cada / img.width, alt / img.height) * (1.35 if len(artes) == 2 else 1)
        img = img.resize((math.ceil(img.width * k), math.ceil(img.height * k)), Image.LANCZOS)
        x, y = (img.width - cada) // 2, (img.height - alt) // 5
        base.paste(img.crop((x, y, x + cada, y + alt)), (n * cada, 0))
    sombra = Image.new("L", (64, 64))
    for y in range(64):
        for x in range(64):
            meio = max(0, 1 - abs(x - 31.5) / 12) if len(artes) == 2 else 0
            sombra.putpixel((x, y), round(255 * min(1, max(
                (y - 34) / 27, 0.28 + 0.5 * meio + 0.4 * max(0, 1 - y / 22)))))
    sombra = sombra.resize((larg, alt), Image.BICUBIC)
    return em_png(Image.composite(Image.new("RGB", base.size, FUNDO), base, sombra))


def compor_capa(bruto, larg, alt):
    """Arte larga que escurece atras do texto e some no fundo do app."""
    img = Image.open(io.BytesIO(bruto)).convert("RGB")
    k = max(larg / img.width, alt / img.height)
    img = img.resize((math.ceil(img.width * k), math.ceil(img.height * k)), Image.LANCZOS)
    x = (img.width - larg) // 2
    img = img.crop((x, 0, x + larg, alt))
    sombra = Image.new("L", (64, 64))
    for y in range(64):
        for x in range(64):
            lado = ((x - 31.5) / 34) ** 2 + ((y - 36) / 24) ** 2
            centro, baixo, topo = max(0, 1 - lado), max(0, (y - 36) / 26), max(0, 1 - y / 14)
            sombra.putpixel((x, y), round(255 * min(1, max(
                baixo, 0.22 + 0.42 * centro + 0.35 * topo))))
    sombra = sombra.resize((larg, alt), Image.BICUBIC)
    return Image.composite(Image.new("RGB", img.size, FUNDO), img, sombra)


def duracao(s):
    h, m = divmod(max(1, round(s / 60)), 60)
    if not h:
        return "1 minuto" if m == 1 else f"{m} minutos"
    return f"{h}h{m:02d}"


def mistura(a, b, t):
    """Cor entre a e b, com t de 0 a 1."""
    canais = ((int(a[i:i + 2], 16), int(b[i:i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in canais)


def ler_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cor_da_janela(raiz):
    """Pinta a barra e a borda do Windows 11 com as cores do app (no 10, so escurece)."""
    try:
        import ctypes
        janela = ctypes.windll.user32.GetParent(raiz.winfo_id())

        def ajuste(qual, valor):
            v = ctypes.c_int(valor)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(janela, qual, ctypes.byref(v), 4)

        def bgr(cor):
            return int(cor[5:7] + cor[3:5] + cor[1:3], 16)
        ajuste(20, 1)                              # botoes claros sobre barra escura
        ajuste(33, 2)                              # cantos arredondados
        ajuste(35, bgr(FUNDO))                     # barra
        ajuste(36, bgr(TEXTO))                     # titulo
        ajuste(34, bgr(CORAL))                     # moldura
    except (ImportError, AttributeError, OSError):
        pass                                       # fora do Windows, ou versao antiga


def chave_recusada(app):
    """Tinha chave e ela parou de valer. Quem nunca pos chave nao recebe pedido nenhum."""
    return app.coleta == "chave" and ARQ_CHAVE.exists() and not app.cfg.get("sem_chave")


def largura(colunas):
    return colunas * PASSO_COL + LARG - PASSO_COL


class App:
    def __init__(self, raiz, cliente, ouvir=True):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.raiz, self.cliente = tk, raiz, cliente
        self.cfg = ler_config()
        self.esc, self.larg, self.col = 1.0, LARG, 0
        self.medida = None                      # largura e altura da ultima vez que desenhei
        self.eventos = queue.Queue()
        self.nomes = {"versao": "", "campeoes": {}, "ids": {}, "runas": dict(FRAGMENTOS),
                      "icones": {}}
        self.imgs, self.pedidas = {}, set()
        self.dados = None
        self.sessao, self.lol = None, "sem_cliente"
        self.manual = self.lane_manual = None
        self.escolhida, self.aviso = None, ""
        self.passo = 0
        self.partida = self.ultima = self.op_usada = self.op_pedida = None
        self.inicio_jogo, self.animando, self.passo = None, False, 0
        global IDIOMA
        IDIOMA = "en" if self.cfg.get("idioma") == "en" else "pt"
        self.base_pct = None                    # baixando as runas prontas
        self.base_nova = None                   # base conferida, esperando a hora de trocar
        self.pacote_txt = ""
        self.nova = None                        # atualizacao encontrada no GitHub
        self.nova_estado, self.nova_pct, self.nova_pronta = "", 0, None
        self.balao = None                       # explicacao da runa sob o mouse
        self.opcoes, self.msg_chave = "", ""    # parte das opcoes aberta, uma de MENU
        self.menu = False                       # menu da engrenagem aberto
        self.resumo = self.fim_de = None        # fim de partida na tela e o confronto dela
        self.procura_txt = ""
        self.fila = None                        # "achou" ou "aceitei" enquanto espera
        self.feitos = None                      # feiticos ja colocados nesta selecao
        self.auto = self.cfg.get("auto", "")    # "", "usada" ou "chance"
        self.auto_feito, self.usou_mao = None, False
        self.cheio = None           # (nome, opcao, chave, pagina atual) sem espaco no LoL
        self.coleta, self.coleta_txt = "inicio", "Preparando a coleta..."
        self.total = self.campeoes_ok = 0

        raiz.title("alezyn.gg")
        raiz.configure(bg=FUNDO)
        raiz.resizable(False, False)
        self.capa_img = self.capa_pil = None    # arte do topo da tela inicial
        self.capa_fila, self.capa_ocupada, self.capa_viva = [], False, False
        self.capas = []
        self.icone = tk.PhotoImage(data=LOGOS[max(LOGOS)])
        raiz.iconphoto(True, self.icone)

        est = ttk.Style(raiz)
        est.theme_use("clam")
        est.configure("A.TCombobox", fieldbackground=CARTAO2, background=CARTAO2,
                      foreground=TEXTO, insertcolor=TEXTO, arrowcolor=TEXTO, bordercolor=CARTAO2,
                      lightcolor=CARTAO2, darkcolor=CARTAO2, padding=5)
        est.map("A.TCombobox", fieldbackground=[("readonly", CARTAO2)],
                foreground=[("readonly", TEXTO)], selectbackground=[("readonly", CARTAO2)],
                selectforeground=[("readonly", TEXTO)], bordercolor=[("focus", CORAL)])
        for op, v in (("background", CARTAO2), ("foreground", TEXTO),
                      ("selectBackground", CORAL), ("selectForeground", FUNDO)):
            raiz.option_add(f"*TCombobox*Listbox.{op}", v)

        self.c = tk.Canvas(raiz, width=self.p(LARG), height=self.p(420), bg=FUNDO,
                           highlightthickness=0)
        self.c.pack()
        self.cb_lane = ttk.Combobox(self.c, state="readonly", style="A.TCombobox",
                                    values=[NOME_LANE[l] for l in LANES],
                                    font=self.f(10))
        # aceita digitar: "gar" + Enter escolhe o Garen
        self.cb_rival = ttk.Combobox(self.c, style="A.TCombobox", font=self.f(10))
        self.digitando = False
        self.cb_rival.bind("<KeyRelease>", self.digitou_rival)
        self.cb_rival.bind("<Return>", self.mudou_rival)
        self.cb_rival.bind("<FocusIn>", lambda _: self.cb_rival.selection_range(0, "end"))
        self.cb_auto = ttk.Combobox(self.c, state="readonly", style="A.TCombobox",
                                    values=list(AUTO.values()), font=self.f(10))
        self.cb_auto.bind("<<ComboboxSelected>>", lambda _: (
            self.raiz.focus_set(), self.mudar_auto(list(AUTO)[self.cb_auto.current()])))
        self.escolhendo = ""                    # "D" ou "F" com a fileira de feiticos aberta
        self.cb_lane.bind("<<ComboboxSelected>>", self.mudou_lane)
        self.cb_rival.bind("<<ComboboxSelected>>", self.mudou_rival)
        self.entrada = tk.Entry(self.c, show="•", bg=CARTAO2, fg=TEXTO, relief="flat",
                                highlightthickness=0, bd=0, insertbackground=TEXTO, font=self.f(11))
        self.entrada.bind("<Return>", lambda _: self.salvar_chave())
        self.c.bind("<Button-1>", self.clicou_fora)
        raiz.bind("<Escape>", lambda _: self.fechar_menu())

        self.livres = None                      # campeoes que ainda dao para escolher
        self.recarregar_dados()
        self.trocar_escala(self.escala())
        self.desenhar()
        raiz.update_idletasks()
        cor_da_janela(raiz)
        self.raiz.after(30000, self.passar_tempo)
        if ouvir:
            self.coletor = Coletor(self.eventos)
            for alvo in (self.vigiar, self.coletor.rodar, self.buscar_nomes,
                         self.vigiar_versao):
                threading.Thread(target=alvo, daemon=True).start()
        self.atender()

    # ------------------------------------------------------------ desenho base
    def p(self, v):
        return round(v * self.esc)

    def f(self, tam, negrito=False):
        """Letra em pixels (numero negativo), para acompanhar o tamanho escolhido."""
        return ("Segoe UI", -max(8, round(tam * self.esc * 96 / 72)),
                "bold" if negrito else "normal")

    def area(self):
        """Parte util do monitor onde a janela esta, sem a barra de tarefas."""
        try:
            import ctypes
            from ctypes import wintypes

            class Info(ctypes.Structure):
                _fields_ = [("tam", wintypes.DWORD), ("tudo", wintypes.RECT),
                            ("util", wintypes.RECT), ("marca", wintypes.DWORD)]
            u, info = ctypes.windll.user32, Info()
            info.tam = ctypes.sizeof(Info)
            u.MonitorFromWindow.restype = ctypes.c_void_p
            u.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            monitor = u.MonitorFromWindow(u.GetParent(self.raiz.winfo_id()), 2)
            if u.GetMonitorInfoW(monitor, ctypes.byref(info)):
                r = info.util
                return r.left, r.top, r.right, r.bottom
        except (ImportError, AttributeError, OSError, ValueError):
            pass
        return 0, 0, self.raiz.winfo_screenwidth(), self.raiz.winfo_screenheight() - 48

    def cabe(self):
        """Maior largura e altura de conteudo, descontando barra de titulo e bordas."""
        x1, y1, x2, y2 = self.area()
        return x2 - x1 - 18, y2 - y1 - 46

    def escala(self):
        larg, alt = self.cabe()
        maximo = min(larg / largura(3), alt / ALTURA)
        windows = self.raiz.winfo_fpixels("1i") / 96   # ampliacao que voce usa no Windows
        fixo = {"p": 0.85, "m": 1.1, "g": 1.4}.get(self.cfg.get("tamanho"))
        # no automatico, cresce em monitor grande sem tomar a tela inteira
        quer = fixo * windows if fixo else max(windows, min(0.62 * larg / largura(3),
                                                            0.78 * alt / ALTURA))
        return max(0.6, min(maximo, quer))

    def trocar_escala(self, esc):
        self.esc = esc
        for nome, tam in (("logo", 36), ("logo_grande", 54)):
            perto = min(LOGOS, key=lambda t: abs(t - tam * esc))
            setattr(self, nome, self.tk.PhotoImage(data=LOGOS[perto]))
        self.imgs, self.pedidas = {}, set()        # refaz as imagens no tamanho certo
        self.capa_img = self.capa_pil = None
        self.capa_fila, self.capa_ocupada = [], False
        for lista in (self.cb_lane, self.cb_rival, self.cb_auto):
            lista.configure(font=self.f(10))
            aberta = self.raiz.tk.call("ttk::combobox::PopdownWindow", lista)
            self.raiz.tk.call(f"{aberta}.f.l", "configure", "-font", self.f(10))
        self.entrada.configure(font=self.f(11))

    def ajustar_tamanho(self):
        nova = self.escala()
        if abs(nova - self.esc) > 0.02:
            self.trocar_escala(nova)

    def mudar_tamanho(self, tam):
        self.cfg["tamanho"] = tam
        self.salvar_cfg()
        self.ajustar_tamanho()
        self.desenhar()

    def encaixar(self, alt):
        """Aplica largura e altura, mantendo o centro e sem sair do monitor."""
        medida = self.p(self.larg), self.p(alt)
        if medida == self.medida:
            return
        antes, self.medida = self.medida, medida
        self.c.configure(width=medida[0], height=medida[1])
        if not antes:
            return
        x1, y1, x2, y2 = self.area()
        x = self.raiz.winfo_x() + (antes[0] - medida[0]) // 2
        x = max(x1, min(x, x2 - medida[0] - 16))
        y = max(y1, min(self.raiz.winfo_y(), y2 - medida[1] - 42))
        self.raiz.geometry(f"+{x}+{y}")

    def coluna(self, n, y, desenho):
        """Desenha como se fosse a primeira coluna e depois empurra para o lugar."""
        marca = self.c.create_line(0, 0, 0, 0)
        self.col = n
        fim = desenho(y)
        for item in self.c.find_all():
            if item > marca:
                self.c.move(item, self.p(n * PASSO_COL), 0)
        self.c.delete(marca)
        self.col = 0
        return fim

    def texto(self, x, y, t, tam=10, cor=TEXTO, negrito=False, ancora="nw", larg=None, **k):
        item = self.c.create_text(self.p(x), self.p(y), text=tr(t), fill=cor, anchor=ancora,
                                  width=self.p(larg) if larg else 0,
                                  font=self.f(tam, negrito), **k)
        return self.c.bbox(item)[3] / self.esc           # onde o texto termina

    def caixa(self, x1, y1, x2, y2, cor, r=12, **k):
        x1, y1, x2, y2, r = map(self.p, (x1, y1, x2, y2, r))
        pts = (x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
               x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1)
        return self.c.create_polygon(pts, smooth=True, fill=cor, outline="", **k)

    def botao(self, x1, y1, x2, y2, t, acao, cor=CORAL, cor_txt=FUNDO, tam=10):
        tag = f"b{self.col}_{int(x1)}_{int(y1)}"
        claro = "#ff9a80" if cor == CORAL else "#473a5f"
        corpo = self.caixa(x1, y1, x2, y2, cor, 10, tags=tag)
        self.texto((x1 + x2) / 2, (y1 + y2) / 2, t, tam, cor_txt, True, "center", tags=tag)
        self.c.tag_bind(tag, "<Button-1>", lambda _: acao())
        self.c.tag_bind(tag, "<Enter>", lambda _: (self.c.itemconfig(corpo, fill=claro),
                                                   self.c.configure(cursor="hand2")))
        self.c.tag_bind(tag, "<Leave>", lambda _: (self.c.itemconfig(corpo, fill=cor),
                                                   self.c.configure(cursor="")))

    def imagem(self, x, y, tam, url, reserva):
        """Desenha a imagem centralizada; enquanto nao chega, mostra a inicial."""
        img = self.imgs.get((url, tam)) if url else None
        if img:
            self.c.create_image(self.p(x), self.p(y), image=img)
            return
        m = tam / 2
        self.caixa(x - m, y - m, x + m, y + m, CARTAO2, 10)
        self.texto(x, y, reserva, int(tam / 3), SUAVE, True, "center")
        if url and (url, tam) not in self.pedidas:
            self.pedidas.add((url, tam))
            threading.Thread(target=self.baixar_imagem, args=(url, tam), daemon=True).start()

    def bandeiras(self, x, y):
        """Brasil e Estados Unidos; a do idioma em uso fica com moldura."""
        def brasil(x):
            self.c.create_rectangle(*map(self.p, (x, y, x + 26, y + 18)), fill="#1f9d55", outline="")
            self.c.create_polygon(*map(self.p, (x + 13, y + 2, x + 24, y + 9, x + 13, y + 16,
                                                x + 2, y + 9)), fill="#ffd23f", outline="")
            self.c.create_oval(*map(self.p, (x + 9, y + 5, x + 17, y + 13)), fill="#2446a8",
                               outline="")

        def eua(x):
            for n in range(6):
                self.c.create_rectangle(*map(self.p, (x, y + n * 3, x + 26, y + n * 3 + 3)),
                                        fill="#ffffff" if n % 2 else "#c8364a", outline="")
            self.c.create_rectangle(*map(self.p, (x, y, x + 12, y + 9)), fill="#2b3f7e", outline="")
        for lingua, px, arte, dica in (("pt", x, brasil, "Português"), ("en", x + 32, eua, "English")):
            if IDIOMA == lingua:
                self.c.create_rectangle(*map(self.p, (px - 3, y - 3, px + 29, y + 21)),
                                        outline=CORAL, width=self.p(2))
            self.grupo(f"idioma_{lingua}", lambda l=lingua: self.mudar_idioma(l),
                       lambda a=arte, px=px: a(px), (dica, ""))

    def mudar_idioma(self, lingua):
        global IDIOMA
        if lingua == IDIOMA:
            return
        IDIOMA = self.cfg["idioma"] = lingua
        self.salvar_cfg()
        self.digitando, self.aviso, self.msg_chave = False, "", ""
        self.desenhar()
        threading.Thread(target=self.buscar_nomes, daemon=True).start()

    def abrir_balao(self, titulo, texto):
        self.fechar_balao()
        b = self.balao = self.tk.Toplevel(self.raiz, bg=CORAL, padx=1, pady=1)
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        dentro = self.tk.Frame(b, bg=CARTAO2, padx=self.p(10), pady=self.p(7))
        dentro.pack()
        for t, cor, peso in ((titulo, TEXTO, "bold"), (tr(texto), "#d8cfe6", "normal")):
            if t:
                self.tk.Label(dentro, text=t, bg=CARTAO2, fg=cor, justify="left",
                              wraplength=self.p(290), font=self.f(9, peso == "bold")).pack(anchor="w")
        b.update_idletasks()
        x, y = self.raiz.winfo_pointerxy()
        y += self.p(18)
        fim = self.raiz.winfo_rooty() + self.raiz.winfo_height()
        if y + b.winfo_reqheight() > fim:          # sem espaco embaixo: abre em cima
            y -= b.winfo_reqheight() + self.p(36)
        x = min(x, self.raiz.winfo_rootx() + self.raiz.winfo_width() - b.winfo_reqwidth())
        b.geometry(f"+{x}+{y}")

    def fechar_balao(self):
        if self.balao:
            self.balao.destroy()
            self.balao = None

    # ------------------------------------------------------------ telas
    def desenhar(self):
        self.fechar_balao()
        self.c.delete("all")
        self.c.configure(cursor="")
        travado = self.falta_ler()
        em_selecao = bool(self.sessao and self.sessao[0]) and not travado
        self.larg = largura(3 if em_selecao else 2)
        fim = self.resumo and not (travado or em_selecao or self.partida)
        inicio = travado or not (em_selecao or self.partida or fim)
        y = self.capa() if inicio else 74
        if em_selecao:
            campeao, _, rival = self.confronto()
            arte = self.arte_confronto(campeao, rival, True)
            if arte:
                self.c.create_image(0, 0, image=arte, anchor="nw")
        if not inicio:
            self.opcoes, self.menu = "", False
        self.cabecalho(inicio)
        y = (self.tela_selecao(y) if em_selecao else self.tela_partida(y) if self.partida
             else self.tela_fim(y) if fim
             else self.tela_aviso(y) if self.opcoes == "aviso" or self.falta_ler()
             else self.tela_opcoes(y) if self.opcoes else self.tela_espera(y))
        y = self.texto(20, y + 2, AVISO_LEGAL, 7, "#8579a0", larg=self.larg - 40) + 2
        y = self.texto(20, y, f"Versão {VERSAO}", 7, "#8579a0") + 12
        alt = self.cabe()[1]
        if self.p(y) > alt and self.esc > 0.6:     # nunca passa da barra de tarefas
            self.trocar_escala(max(0.6, self.esc * alt / self.p(y) - 0.005))
            return self.desenhar()
        self.encaixar(y)
        if self.menu:
            self.desenhar_menu()

    def cabecalho(self, inicio):
        larg = self.larg
        if not inicio:
            self.c.create_image(self.p(20), self.p(18), image=self.logo, anchor="nw")
            x = self.c.bbox(self.c.create_text(self.p(66), self.p(36), text="alezyn", anchor="w",
                            fill=TEXTO, font=self.f(17, True)))[2]
            self.c.create_text(x, self.p(36), text=".gg", anchor="w", fill=CORAL,
                               font=self.f(17, True))
        self.bandeiras(larg - 78, 27)
        if inicio and not self.falta_ler():
            aceso = self.menu or self.opcoes
            self.grupo("engrenagem", self.abrir_menu, lambda: (
                self.caixa(larg - 268, 23, larg - 236, 49, CORAL if aceso else CARTAO2, 7),
                self.engrenagem(larg - 252, 36, FUNDO if aceso else TEXTO,
                                CORAL if aceso else CARTAO2)))
        x, dica = larg - 226, ("Tamanho da janela", "Auto se ajusta ao seu monitor. P, M e G fixam o "
                               "tamanho, sem passar da tela.")
        for tam, nome in TAMANHOS:
            aqui = self.cfg.get("tamanho", "auto") == tam
            fim = x + (40 if tam == "auto" else 26)
            self.grupo(f"tam_{tam}", lambda t=tam: self.mudar_tamanho(t),
                       lambda x=x, fim=fim, nome=nome, aqui=aqui: (
                           self.caixa(x, 25, fim, 47, CORAL if aqui else CARTAO2, 7),
                           self.texto((x + fim) / 2, 36, nome, 8, FUNDO if aqui else TEXTO, True,
                                      "center")), (tr(dica[0]), dica[1]))
            x = fim + 4
        cor, t = {"sem_cliente": (SUAVE, "LoL fechado"), "erro": (AMARELO, "Sem resposta")}.get(
            self.lol, (MENTA, "Em partida" if self.partida else "LoL conectado"))
        if inicio:                                 # na capa o estado fica a esquerda
            bx = 26
            self.texto(38, 36, t, 9, TEXTO, ancora="w")
        else:
            item = self.c.create_text(self.p(larg - 240), self.p(36), text=tr(t), anchor="e",
                                      fill=TEXTO, font=self.f(9))
            bx = self.c.bbox(item)[0] / self.esc - 10
        self.c.create_oval(*map(self.p, (bx - 4, 32, bx + 4, 40)), fill=cor, outline="")

    def avisos(self, y):
        """Atualizacao, runas chegando e chave. So fora da selecao, para nao atrapalhar."""
        pedir_chave = chave_recusada(self)
        if self.nova and not self.partida:
            y = self.faixa_atualizacao(y)
        if self.base_pct is not None and not self.partida:
            self.caixa(20, y, LARG - 20, y + 50, CARTAO, 16)
            self.texto(40, y + 9, f"Baixando as runas: {self.base_pct}%", 10, MENTA, True)
            self.caixa(40, y + 35, LARG - 40, y + 41, CARTAO2, 3)
            self.caixa(40, y + 35, 40 + max(6, (LARG - 80) * self.base_pct / 100), y + 41, MENTA, 3)
            y += 62
        falta = self.falta_chave()
        if not pedir_chave and falta is not None and falta <= 1800:
            self.caixa(20, y, LARG - 20, y + 60, "#4a3a2c", 16)
            self.texto(40, y + 30, f"Sua chave da Riot vence em cerca de {duracao(falta)}.", 10,
                       AMARELO, True, "w", larg=230)
            self.botao(LARG - 136, y + 14, LARG - 40, y + 46, "Trocar",
                       lambda: self.abrir_opcao("riot"))
            y += 72
        if pedir_chave:
            y = self.painel_chave(y) + 12
        return y

    def capa(self):
        """Topo da tela inicial: arte de campeao, logo e o que esta acontecendo."""
        meio = self.larg / 2
        self.c.create_image(0, 0, image=self.capa_img or "", anchor="nw", tags="capa")
        alto = self.logo_grande.height() / self.esc
        texto = self.c.create_text(0, 0, text="alezyn", anchor="w", fill=TEXTO,
                                   font=self.f(27, True))
        ponto = self.c.create_text(0, 0, text=".gg", anchor="w", fill=CORAL,
                                   font=self.f(27, True))
        l1, l2 = (self.c.bbox(i)[2] - self.c.bbox(i)[0] for i in (texto, ponto))
        x = self.p(meio) - (self.logo_grande.width() + self.p(12) + l1 + l2) / 2
        self.c.create_image(x, self.p(92), image=self.logo_grande, anchor="w")
        x += self.logo_grande.width() + self.p(12)
        self.c.coords(texto, x, self.p(91))
        self.c.coords(ponto, x + l1, self.p(91))
        if self.falta_ler():
            t, s = "Antes de começar", "Leia o aviso de uso. Ele só aparece esta vez."
        elif self.sessao:
            t, s = "Escolha seu campeão", "Assim que você marcar um, as duas runas aparecem aqui."
        elif self.lol == "sem_cliente":
            t, s = "Abra o LoL quando quiser jogar", ("Pode deixar o alezyn.gg aberto. Ele percebe "
                                                      "sozinho quando a seleção começa.")
        elif self.lol == "erro":
            t, s = "O LoL não respondeu direito", "Continuo tentando. Se demorar, reinicie o LoL."
        elif self.fila:
            t = "Partida encontrada!"
            s = ("Aceitei por você. Esperando os outros jogadores." if self.fila == "aceitei" else
                 "Vou aceitar em 3 segundos. Se não quiser, recuse no LoL." if
                 self.cfg.get("aceitar") else "Corre para aceitar no LoL.")
        else:
            t, s = "Tudo pronto", "Entre numa fila. Quando a seleção começar, eu pulo na sua tela."
        self.texto(meio, 92 + alto / 2 + 12, t, 13, MENTA if self.fila else TEXTO, True, "n")
        self.texto(meio, 92 + alto / 2 + 36, s, 9, "#d8cfe6", ancora="n", larg=620,
                   justify="center")
        for n in range(3):
            x = meio - 16 + n * 16
            self.c.create_oval(*map(self.p, (x - 3, 195, x + 3, 201)), fill=CARTAO2, outline="",
                               tags=f"espera_{n}")
        if not self.capa_viva:
            self.capa_viva = True
            self.animar_capa()
        return 216

    def animar_capa(self):
        """Pontinhos pulsando e a troca suave da arte. Para fora da tela inicial."""
        if self.partida or (self.sessao and self.sessao[0]):
            self.capa_viva = False
            return
        if self.raiz.state() != "iconic":
            self.passo += 1
            for n in range(3):
                onda = (1 + math.sin(self.passo * 0.3 - n * 0.9)) / 2
                self.c.itemconfig(f"espera_{n}", fill=mistura(CARTAO2, CORAL, onda))
            if self.capa_fila:
                self.capa_img = self.capa_fila.pop(0)
                self.c.itemconfig("capa", image=self.capa_img)
            elif self.passo % 120 == 0 or not self.capa_img:   # a cada 14 segundos
                self.proxima_capa()
        self.raiz.after(60 if self.capa_fila else 120, self.animar_capa)

    def proxima_capa(self):
        """Sorteia poucos campeoes por vez que abre, para nao baixar todas as artes."""
        if not Image or self.capa_ocupada or not self.nomes["ids"]:
            return
        if not self.capas:
            todos = sorted(set(self.nomes["ids"].values()))
            self.capas = random.sample(todos, min(12, len(todos)))
        ident = self.capas.pop(0)
        self.capas.append(ident)
        self.capa_ocupada = True
        antes, tam, esc = self.capa_pil, (self.p(self.larg), self.p(216)), self.esc

        def montar():
            quadros, nova = [], antes
            try:
                nova = compor_capa(self.trazer(f"{DDRAGON}/cdn/img/champion/splash/{ident}_0.jpg"),
                                   *tam)
                passos = 12 if antes else 6
                fundo = antes or Image.new("RGB", tam, FUNDO)
                quadros = [em_png(Image.blend(fundo, nova, n / passos), 1)
                           for n in range(1, passos + 1)]
            except (OSError, ValueError):
                time.sleep(20)                     # sem internet: tenta mais tarde
            self.eventos.put(("capa", (quadros, nova, esc)))
        threading.Thread(target=montar, daemon=True).start()

    def opcao(self, y, titulo, dica, ligado, acao):
        """Nome curto na tela; a explicacao aparece ao passar o mouse."""
        self.grupo(f"op{self.col}_{int(y)}", None,
                   lambda: self.texto(40, y, titulo, 11, TEXTO, True, "w"), (tr(titulo), dica))
        if acao:
            self.botao(LARG - 136, y - 16, LARG - 40, y + 16, "Ligado" if ligado else "Desligado",
                       acao, CORAL if ligado else CARTAO2, FUNDO if ligado else TEXTO)

    def tela_espera(self, y):
        a = self.coluna(0, y, self.inicio_feiticos)
        b = self.coluna(1, y, self.inicio_opcoes)
        return max(a, b)

    def inicio_feiticos(self, y):
        y = self.avisos(y)
        if self.cfg.get("counter") and self.sessao:   # voce ainda nao marcou ninguem
            _, lane, rival = self.confronto()
            y = self.painel_counter(y, lane, rival, True)
        fundo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16)
        self.grupo("tit_feiticos", None, lambda: self.texto(40, y + 12, "Feitiços", 13, TEXTO, True),
                   (tr("Feitiços"), "Para guardar um par só para um campeão, troque durante a "
                    "seleção."))
        self.texto(LARG - 40, y + 17, "Vale para todos os campeões.", 9, SUAVE, ancora="ne")
        f = self.linha_feiticos(y + 44)
        self.c.create_line(*map(self.p, (40, f + 4, LARG - 40, f + 4)), fill=CARTAO2)
        self.opcao(f + 30, "Feitiço mais usado", "Coloca sozinho os feitiços mais comuns do campeão "
                   "que você escolher. O Flash fica na sua tecla de sempre.", self.cfg.get("comuns"),
                   self.mudar_comuns)
        self.c.tag_lower(self.caixa(20, y, LARG - 20, f + 56, CARTAO, 16))
        self.c.delete(fundo)
        return f + 68

    def inicio_opcoes(self, y):
        self.caixa(20, y, LARG - 20, y + 170, CARTAO, 16)
        self.opcao(y + 32, "Runa automática", "Cria a página de runas no LoL assim que você confirma "
                   "o campeão. Melhor das duas usa a de maior chance quando há bastante jogo; senão, "
                   "a mais usada.", False, None)
        self.cb_auto["values"] = [tr(v) for v in AUTO.values()]
        self.cb_auto.set(tr(AUTO.get(self.auto, AUTO[""])))
        self.c.create_window(self.p(LARG - 40), self.p(y + 32), window=self.cb_auto, anchor="e",
                             width=self.p(150))
        self.c.create_line(*map(self.p, (40, y + 58, LARG - 40, y + 58)), fill=CARTAO2)
        self.opcao(y + 85, "Aceitar partida", "Quando a fila encontra partida, apita, espera 3 "
                   "segundos e aceita. Dá tempo de recusar.", self.cfg.get("aceitar"),
                   self.mudar_aceitar)
        self.c.create_line(*map(self.p, (40, y + 112, LARG - 40, y + 112)), fill=CARTAO2)
        self.opcao(y + 139, "Sugerir counter", "Antes de você confirmar o campeão, mostra quem mais "
                   "vence o provável inimigo da sua lane.", self.cfg.get("counter"),
                   self.mudar_counter)
        y += 182
        if not self.total and (self.coleta == "chave" or not ARQ_CHAVE.exists()):
            y = self.texto(20, y, "Ainda não tenho runas aqui. Elas chegam sozinhas quando forem "
                           "publicadas.", 9, AMARELO, larg=LARG - 40) + 8
        return y

    # ------------------------------------------------------------ opcoes
    def engrenagem(self, x, y, cor, fundo):
        pts = []
        for i in range(32):                        # oito dentes, quatro pontos em cada
            raio, a = (9 if i % 4 in (1, 2) else 6.6), math.radians(i * 11.25 - 16.9)
            pts += [self.p(x + raio * math.cos(a)), self.p(y + raio * math.sin(a))]
        self.c.create_polygon(pts, fill=cor, outline="")
        self.c.create_oval(*map(self.p, (x - 3, y - 3, x + 3, y + 3)), fill=fundo, outline="")

    def area_menu(self):
        x2 = self.larg - 236
        return x2 - 210, 54, x2, 54 + 12 + 32 * len(MENU)

    def desenhar_menu(self):
        x1, y1, x2, y2 = self.area_menu()
        self.caixa(x1 - 1, y1 - 1, x2 + 1, y2 + 1, "#5b4a7a", 11)
        self.caixa(x1, y1, x2, y2, CARTAO, 10)
        for n, (qual, nome) in enumerate(MENU):
            y, tag = y1 + 6 + n * 32, f"menu_{qual}"
            corpo = self.caixa(x1 + 6, y, x2 - 6, y + 32, CARTAO, 7, tags=tag)
            self.texto(x1 + 18, y + 16, nome, 10, TEXTO, True, "w", tags=tag)
            self.c.tag_bind(tag, "<Button-1>", lambda _, q=qual: self.abrir_opcao(q))
            self.c.tag_bind(tag, "<Enter>", lambda _, i=corpo: (
                self.c.itemconfig(i, fill="#473a5f"), self.c.configure(cursor="hand2")))
            self.c.tag_bind(tag, "<Leave>", lambda _, i=corpo: (
                self.c.itemconfig(i, fill=CARTAO), self.c.configure(cursor="")))

    def abrir_menu(self):
        self.menu = not self.menu
        self.desenhar()

    def fechar_menu(self):
        if self.menu:
            self.menu = False
            self.desenhar()

    def clicou_fora(self, ev):
        """Clique em qualquer outro lugar fecha o menu."""
        if not self.menu:
            return
        x1, y1, x2, y2 = self.area_menu()
        x, y = ev.x / self.esc, ev.y / self.esc
        na_engrenagem = self.larg - 268 <= x <= self.larg - 236 and 23 <= y <= 49
        if not na_engrenagem and not (x1 <= x <= x2 and y1 <= y <= y2):
            self.fechar_menu()

    def abrir_opcao(self, qual=""):
        """Abre uma parte das opcoes; vazio volta para o inicio."""
        self.opcoes, self.menu = qual, False
        self.msg_chave = self.procura_txt = self.escolhendo = ""
        self.raiz.focus_set()
        self.desenhar()
        if qual == "versao":
            self.procurar_versao()

    def tela_opcoes(self, y):
        painel = {"riot": self.painel_chave, "partidas": self.painel_dados, "versao": self.painel_versao}[self.opcoes]
        fim = self.coluna(0.5, y, painel) + 12
        meio = self.larg / 2
        self.botao(meio - 90, fim, meio + 90, fim + 36, "Voltar", self.abrir_opcao, CARTAO2, TEXTO)
        return fim + 48

    # aviso de uso: aparece na primeira abertura e depois fica nas opcoes
    def falta_ler(self):
        """Sem o aceite, o app so mostra o aviso e nao mexe em nada no LoL."""
        return not self.cfg.get("aceitou")

    def aceitar_aviso(self):
        self.cfg["aceitou"] = True                 # fica salvo: nao pergunta de novo
        self.salvar_cfg()
        self.abrir_opcao()
        self.automatico()                          # aceitou no meio de uma selecao
        self.por_feiticos()

    def recusar_aviso(self):
        self.raiz.after(50, self.raiz.destroy)     # fecha depois que o clique terminar

    def tela_aviso(self, y):
        def quadro(titulo, cor, textos):
            def desenho(y):
                self.texto(40, y + 14, titulo, 13, cor, True)
                fim = y + 46
                for t in textos:
                    fim = self.texto(40, fim, t, 10, TEXTO, larg=LARG - 80) + 10
                return fim + 6
            return desenho
        marca = self.c.create_line(0, 0, 0, 0)
        fim = max(
            self.coluna(0, y, quadro("Para que serve", MENTA, (
                "O alezyn.gg é para uso pessoal: consultar estatísticas e montar sua página de runas "
                "antes da partida.",
                "Os números são estimativas de partidas já jogadas. Eles ajudam, mas a escolha é "
                "sua."))),
            self.coluna(1, y, quadro("Use com responsabilidade", AMARELO, (
                "Usar versões modificadas, combinar o app com trapaças ou descumprir as regras da Riot "
                "pode levar à suspensão ou ao banimento da sua conta.",
                "Quem decide isso é a Riot. O uso é por sua conta e risco, e o projeto não se "
                "responsabiliza por punições."))))
        for x in (0, PASSO_COL):                   # os dois quadros com a mesma altura
            self.c.tag_lower(self.caixa(x + 20, y, x + LARG - 20, fim, CARTAO, 16), marca)
        self.c.delete(marca)
        meio = self.larg / 2
        if not self.falta_ler():
            self.botao(meio - 90, fim + 14, meio + 90, fim + 52, "Voltar", self.abrir_opcao,
                       CARTAO2, TEXTO)
            return fim + 66
        fim = self.texto(meio, fim + 12, "Para usar o app, você precisa aceitar. Se recusar, ele "
                         "fecha.", 10, SUAVE, ancora="n")
        self.botao(meio - 170, fim + 12, meio - 6, fim + 50, "Recusar", self.recusar_aviso,
                   CARTAO2, TEXTO)
        self.botao(meio + 6, fim + 12, meio + 170, fim + 50, "Aceito", self.aceitar_aviso)
        return fim + 64

    def procurar_versao(self):
        if self.procura_txt == "Procurando...":
            return
        self.procura_txt = "Procurando..."
        self.desenhar()

        def tarefa():
            nova = procurar_atualizacao()
            if nova:
                self.eventos.put(("nova", nova))
            self.eventos.put(("procura", "Encontrei uma versão nova. Volte ao início para "
                              "atualizar." if nova else "Não encontrei versão mais nova."))
        threading.Thread(target=tarefa, daemon=True).start()

    def painel_dados(self, y):
        topo, meio = y, LARG / 2
        fundo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16)
        self.texto(40, y + 14, "Partidas", 13, TEXTO, True)
        proprias = self.dados.caminho == BANCO
        y = self.texto(40, y + 42, "Runas coletadas neste PC." if proprias else
                       "Runas prontas, baixadas do alezyn.gg.", 9, SUAVE) + 8
        for x1, x2, n, leg in ((40, meio - 5, self.total, "partidas analisadas"),
                               (meio + 5, LARG - 40, self.campeoes_ok,
                                "campeões com boa amostra")):
            self.caixa(x1, y, x2, y + 72, CARTAO2, 12)
            self.texto(x1 + 14, y + 7, milhar(n), 19, CORAL if x1 == 40 else MENTA, True)
            self.texto(x1 + 14, y + 45, leg, 8, SUAVE)
        y += 82
        if ARQ_CHAVE.exists():                     # so quem coleta tem o que publicar
            self.c.create_oval(*map(self.p, (42, y + 5, 49, y + 12)), outline="", fill={
                "ok": MENTA, "inicio": SUAVE}.get(self.coleta, AMARELO))
            y = self.texto(57, y, self.coleta_txt, 9, SUAVE, larg=LARG - 100) + 8
            self.botao(40, y, LARG - 40, y + 32, "Gerar base para publicar", self.fazer_pacote,
                       CARTAO2, TEXTO)
            y += 40
            if self.pacote_txt:
                y = self.texto(40, y, self.pacote_txt, 9, MENTA, larg=LARG - 80) + 6
        self.c.tag_lower(self.caixa(20, topo, LARG - 20, y + 6, CARTAO, 16))
        self.c.delete(fundo)
        return y + 6

    def painel_versao(self, y):
        alto = 82 if self.procura_txt else 60
        self.caixa(20, y, LARG - 20, y + alto, CARTAO, 16)
        self.texto(40, y + 30, f"Versão {VERSAO}", 11, TEXTO, True, "w")
        self.botao(LARG - 210, y + 14, LARG - 40, y + 46, "Procurar atualização",
                   self.procurar_versao, CARTAO2, TEXTO)
        if self.procura_txt:
            self.texto(40, y + 54, self.procura_txt, 9, MENTA, larg=LARG - 80)
        return y + alto

    def usados(self, campeao, lane, rival):
        """Feiticos mais comuns, ja no lado certo: o Flash fica na tecla que voce usa."""
        u = self.dados.lembrar(self.dados.feiticos_usados, campeao, lane, rival)
        if not u or not all(i in FEITICOS for i in u["par"]):
            return None
        d, f = u["par"]
        if FLASH in (d, f):
            outro = d if f == FLASH else f
            d, f = (outro, FLASH) if self.feitico_salvo("F") == FLASH else (FLASH, outro)
        return dict(u, d=d, f=f)

    def linha_usados(self, y, campeao, lane, rival):
        u = self.usados(campeao, lane, rival)
        if not u:
            return y
        self.icone_feitico(52, y + 14, 26, u["d"])
        self.icone_feitico(82, y + 14, 26, u["f"])
        self.texto(104, y + 14, f"Mais usados: {pct(u['uso'])}", 9, SUAVE, ancora="w")
        self.botao(LARG - 116, y, LARG - 36, y + 28, "Usar",
                   lambda: self.usar_comuns(campeao, u["d"], u["f"]), CARTAO2, TEXTO)
        return y + 38

    def usar_comuns(self, campeao, d, f):
        self.cfg.setdefault("campeoes", {})[str(campeao)] = {"D": d, "F": f}
        self.salvar_cfg()
        self.aviso = f"Guardei os feitiços de {self.nomes['campeoes'].get(campeao, 'este campeão')}."
        self.desenhar()
        self.por_feiticos()

    def item(self, x, y, d):
        i, nomes = d["id"], self.nomes.get("itens", {})
        nome, faz = nomes.get(i, str(i)), self.nomes.get("faz", {}).get(i, "")
        if "uso" in d:
            faz = tr(f"Usado em {pct(d['uso'])}. Chance {pct(d['chance'])}. " + faz)
        url = f"{DDRAGON}/cdn/{self.nomes['versao']}/img/item/{i}.png" if self.nomes["versao"] else ""
        self.grupo(f"item_{self.col}_{int(x)}_{int(y)}", None,
                   lambda: self.imagem(x, y, 40, url, nome[:1]), (nome, faz))

    def fila_itens(self, x, y, titulo, lista):
        """Nome a esquerda e ate seis itens; a bota fica por ultimo, um pouco separada."""
        self.texto(x, y, titulo, 9, SUAVE, ancora="w")
        tipos = self.nomes.get("tipo", {})
        for n, d in enumerate(lista):
            bota = tipos.get(d["id"]) == "bota" and n == len(lista) - 1
            self.item(x + 102 + (5 * 46 + 6 if bota else n * 46), y, d)

    def painel_itens(self, y, campeao, lane, rival, largo=False):
        """Tudo de antes do jogo: nao muda conforme a partida. 'largo' ocupa duas colunas."""
        nomes, fim = self.nomes["campeoes"], LARG - 20 + (PASSO_COL if largo else 0)
        d = self.dados.lembrar(self._itens, campeao, lane, rival)
        fundo, topo = self.caixa(20, y, fim, y + 10, CARTAO, 16), y
        contra = d and rival and d["nm"] >= EXTRA_MINIMO
        self.texto(40, y + 12, f"Itens contra {nomes.get(rival, '')}" if contra else
                   f"Itens de {nomes[campeao]}" if campeao in nomes else "Itens", 11, CORAL, True)
        ideia = "Quem está ganhando fecha mais itens. Use como ideia, não como regra."
        if d and d["mais"]:
            jogos = f"{milhar(d['nm'] if contra else d['n'])} jogos"
            if largo:
                self.texto(40, y + 34, jogos, 9, SUAVE)
                self.texto(40, y + 54, ideia, 8, SUAVE, larg=300)
                x, linha, y = 420, y + 34, y + 104
            else:
                self.texto(LARG - 40, y + 14, jogos, 9, SUAVE, ancora="ne")
                x, linha = 40, y + 62
                y = self.texto(40, y + 134, ideia, 8, SUAVE, larg=LARG - 80) + 8
            self.fila_itens(x, linha, "Mais feitos", d["mais"])
            if d["vence"]:
                self.fila_itens(x, linha + 46, "Mais vencem", d["vence"])
        else:
            y = self.texto(40, y + 38, "Ainda não juntei partidas com os itens desse campeão nessa "
                           "lane.", 9, SUAVE, larg=fim - 60) + 10
        self.c.tag_lower(self.caixa(20, topo, fim, y, CARTAO, 16))
        self.c.delete(fundo)
        return y + 12

    # ------------------------------------------------------------ fim de partida
    def chegou_fim(self, fim):
        de, self.fim_de = self.fim_de or {}, None
        voce, nomes = fim["voce"], ("farm", "ouro", "dano", "sofrido", "visao")
        lane = voce["lane"] or de.get("lane") or self.dados.lane_principal(voce["campeao"])
        rival = fim["rival"]["campeao"] if fim["rival"] else de.get("rival")
        media = self.dados.medias(voce["campeao"], lane, rival) if lane else None
        antes = guardar_historico(fim)
        self.resumo = dict(fim, lane=lane, contra=rival, media=media, antes=antes, nomes=nomes)

    def fechar_fim(self):
        self.resumo = None
        self.desenhar()

    def tela_fim(self, y):
        f, nomes, meio = self.resumo, self.nomes["campeoes"], self.larg / 2
        voce, outro, minutos = f["voce"], f["rival"], f["segundos"] / 60
        self.caixa(20, y, self.larg - 20, y + 230, CARTAO, 16)
        arte = self.arte_confronto(voce["campeao"], f["contra"])
        if arte:
            self.c.create_image(self.p(20), self.p(y), image=arte, anchor="nw")
        cor = MENTA if f["venceu"] else CORAL
        self.texto(meio, y + 62, "Vitória" if f["venceu"] else "Derrota", 26, cor, True, "center")
        self.texto(meio, y + 100, f"{f['segundos'] // 60}:{f['segundos'] % 60:02}", 12, TEXTO, True,
                   "center")
        for x, i, moldura in ((130, voce["campeao"], cor), (self.larg - 130, f["contra"], CARTAO2)):
            if i:
                nome, url = nomes.get(i, ""), self.url_campeao(i)
                img = self.imgs.get((url, 72)) if url else None
                m = (img.width() / 2 / self.esc if img else 36) + 4
                self.caixa(x - m, y + 146 - m, x + m, y + 146 + m, moldura, 12)
                self.imagem(x, y + 146, 72, url, nome[:1] or "?")
                self.texto(x, y + 205, nome, 13, TEXTO, True, "center")
        if f["lane"]:
            self.texto(meio, y + 205, NOME_LANE[f["lane"]], 10, SUAVE, ancora="center")
        y += 242

        def virgula(v):
            return f"{v:.1f}".replace(".", "," if IDIOMA == "pt" else ".")

        def esquerda(y):
            topo, media = y, f["media"]
            self.texto(40, y + 12, "Seu desempenho", 11, CORAL, True)
            colunas = [(236, "Você", TEXTO)]
            if outro:
                colunas.append((318, nomes.get(outro["campeao"], ""), SUAVE))
            colunas.append((400, "Média", SUAVE))
            y += 42
            for x, t, c in colunas:
                self.texto(x, y, t, 8, c, True, "ne", larg=82, justify="right")
            y += 24
            tres = ("abates", "mortes", "assistencias")
            linhas = [("KDA", lambda d: " / ".join(str(d[t]) for t in tres),
                       lambda m: " / ".join(f"{m[t] * minutos:.0f}" for t in tres), None)]
            for titulo, t in (("Farm", "farm"), ("Farm por minuto", None), ("Ouro", "ouro"),
                              ("Dano causado", "dano"), ("Dano sofrido", "sofrido"),
                              ("Visão", "visao")):
                if t:
                    linhas.append((titulo, lambda d, t=t: milhar(d[t]),
                                   lambda m, t=t: milhar(round(m[t] * minutos)),
                                   None if t == "sofrido" else t))
                else:
                    linhas.append((titulo, lambda d: virgula(d["farm"] / minutos),
                                   lambda m: virgula(m["farm"]), "farm"))
            for n, (titulo, valor, da_media, melhor) in enumerate(linhas):
                if n:
                    self.c.create_line(*map(self.p, (40, y - 5, LARG - 40, y - 5)), fill=CARTAO2)
                self.texto(40, y + 8, titulo, 9, SUAVE, ancora="w", larg=120)
                acima = media and melhor and voce[melhor] >= media[melhor] * minutos
                self.texto(236, y + 8, valor(voce), 10, MENTA if acima else TEXTO, True, "e")
                if outro:
                    self.texto(318, y + 8, valor(outro), 9, SUAVE, ancora="e")
                self.texto(400, y + 8, da_media(media) if media else "-", 9, SUAVE, ancora="e")
                y += 26
            if media:
                quem = nomes.get(voce["campeao"], "")
                if media["contra"]:
                    quem += f" contra {nomes.get(f['contra'], '')}"
                t = (f"Média de quem joga {quem}, ajustada para a duração da sua partida. "
                     f"{milhar(media['n'])} jogos.")
            else:
                t = "A média aparece quando eu juntar pelo menos 5 partidas com esses dados."
            y = self.texto(40, y + 2, t, 8, SUAVE, larg=LARG - 80) + 10
            self.c.tag_lower(self.caixa(20, topo, LARG - 20, y, CARTAO, 16))
            return y + 12

        def direita(y):
            topo, tipos = y, self.nomes.get("tipo", {})
            d = f["lane"] and self.dados.lembrar(self._itens, voce["campeao"], f["lane"], f["contra"])
            meus = sorted(voce["itens"], key=lambda i: tipos.get(i) == "bota")
            if meus:
                self.fila_itens(40, y + 34, "Seus itens", [{"id": i} for i in meus])
                y += 46
            if d and d["mais"]:
                self.fila_itens(40, y + 34, "Mais feitos", d["mais"])
                y += 46
            if y > topo:
                self.c.tag_lower(self.caixa(20, topo, LARG - 20, y + 22, CARTAO, 16))
                y += 34
            topo, antes = y, f["antes"]
            self.texto(40, y + 12, f"Suas partidas de {nomes.get(voce['campeao'], '')}", 11, MENTA,
                       True)
            if antes:
                por_min = sum(p["farm"] for p in antes) / (sum(p["segundos"] for p in antes) / 60)
                t = (f"Partidas anteriores: {len(antes)}. Vitórias: {sum(p['venceu'] for p in antes)}. "
                     f"Farm por minuto: {virgula(por_min)}.")
            else:
                t = "Primeira partida registrada com esse campeão."
            y = self.texto(40, y + 38, t, 9, TEXTO, larg=LARG - 80) + 12
            self.c.tag_lower(self.caixa(20, topo, LARG - 20, y, CARTAO, 16))
            self.botao(20, y + 12, LARG - 20, y + 48, "Voltar ao início", self.fechar_fim)
            return y + 60
        return max(self.coluna(0, y, esquerda), self.coluna(1, y, direita))

    def painel_habilidades(self, y, campeao, lane):
        h = self.dados.lembrar(self.dados.habilidades, campeao, lane)
        fundo, topo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16), y
        self.texto(40, y + 12, "Habilidades", 11, MENTA, True)
        if h:
            letra = dict(zip("1234", "QWER"))
            self.texto(LARG - 40, y + 14, f"{pct(h['uso'])} dos {milhar(h['n'])} jogos", 9, SUAVE,
                       ancora="ne")
            for n, i in enumerate(h["ordem"]):
                x = 60 + n * 66
                self.caixa(x - 20, y + 40, x + 20, y + 80, mistura(CARTAO2, MENTA, 0.5 - n * 0.2), 10)
                self.texto(x, y + 60, letra[i], 15, TEXTO, True, "center")
                if n < 2:
                    self.texto(x + 33, y + 60, "›", 15, SUAVE, True, "center")
            self.texto(LARG - 40, y + 60, "Começo: " + ", ".join(letra.get(i, "?") for i in
                       h["inicio"]), 10, TEXTO, ancora="e")
            y += 94
        else:
            y = self.texto(40, y + 36, "Ainda não juntei a ordem de habilidades desse campeão nessa "
                           "lane.", 9, SUAVE, larg=LARG - 80) + 12
        self.c.tag_lower(self.caixa(20, topo, LARG - 20, y, CARTAO, 16))
        self.c.delete(fundo)
        return y + 12

    def _itens(self, campeao, lane, rival):
        return self.dados.itens(campeao, lane, rival, self.nomes.get("tipo", {}))

    def painel_counter(self, y, lane, rival, escolher=False):
        """Ate tres campeoes que mais vencem o rival. So sugere: quem escolhe e voce."""
        nomes = self.nomes["campeoes"]
        fundo, topo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16), y
        nome = nomes.get(rival, "") if rival else ""
        self.texto(40, y + 12, f"Quem mais vence {nome} nessa lane" if nome else
                   "Counter provável", 11, MENTA, True)
        y += 38
        if escolher:                               # sem campeao marcado, a lane pode faltar
            self.listas_confronto(y + 16, lane, nome)
            y += 42
        achados = self.dados.counters(rival, lane, self.livres) if rival else []
        for n, a in enumerate(achados):
            x = 36 + n * 124
            self.caixa(x, y, x + 120, y + 52, CARTAO2, 10)
            quem = nomes.get(a["campeao"], str(a["campeao"]))
            self.imagem(x + 26, y + 26, 38, self.url_campeao(a["campeao"]), quem[:1])
            self.texto(x + 50, y + 5, quem, 9 if len(quem) < 10 else 7, TEXTO, True)
            self.texto(x + 50, y + 20, pct(a["chance"]), 10, MENTA, True)
            self.texto(x + 50, y + 36, f"{a['n']} jogos", 7, SUAVE)
        if achados:
            y += 60
            if min(a["n"] for a in achados) < 20:
                y = self.texto(40, y, "Amostra pequena, use como palpite.", 9, AMARELO) + 4
        else:
            y = self.texto(40, y, "Ainda não tenho jogos suficientes desse confronto." if rival else
                           "Espero o inimigo da sua lane escolher. Se já souber quem é, escolha em "
                           "Contra.", 9, SUAVE, larg=LARG - 80) + 6
        self.c.tag_lower(self.caixa(20, topo, LARG - 20, y + 4, CARTAO, 16))
        self.c.delete(fundo)
        return y + 16

    def listas_confronto(self, y, lane, nome_rival):
        meio = LARG / 2
        self.cb_lane["values"] = [tr(NOME_LANE[l]) for l in LANES]
        self.cb_lane.current(LANES.index(lane))
        if not self.digitando:
            self.cb_rival["values"] = self.lista_rivais()
            self.cb_rival.set(nome_rival or tr("Qualquer um"))
        for x, lista in ((36, self.cb_lane), (meio + 6, self.cb_rival)):
            self.c.create_window(self.p(x), self.p(y), window=lista, anchor="w",
                                 width=self.p(meio - 42))

    def tela_partida(self, y):
        pt, nomes = self.partida, self.nomes["campeoes"]
        larg, meio = self.larg, self.larg / 2
        self.caixa(20, y, larg - 20, y + 230, CARTAO, 16)
        arte = self.arte_confronto(pt["campeao"], pt["rival"])
        if arte:
            self.c.create_image(self.p(20), self.p(y), image=arte, anchor="nw")
        self.texto(meio, y + 30, "Em partida", 10, MENTA, True, "center")
        self.texto(meio, y + 62, self.relogio(), 26, TEXTO, True, "center", tags="relogio")
        for lado, x, i in (("esq", 130, pt["campeao"]), ("dir", larg - 130, pt["rival"])):
            nome = nomes.get(i, "") if i else ""
            url = self.url_campeao(i)
            img = self.imgs.get((url, 72)) if url else None
            m = (img.width() / 2 / self.esc if img else 36) + 4
            self.caixa(x - m, y + 146 - m, x + m, y + 146 + m, CARTAO2, 12, tags=f"moldura_{lado}")
            self.imagem(x, y + 146, 72, url, nome[:1] or "?")
            self.texto(x, y + 205, nome or ("Você" if lado == "esq" else "Oponente"), 13,
                       TEXTO, True, "center")
        for n in range(5):
            x = meio - 56 + n * 28
            self.c.create_oval(*map(self.p, (x - 4, y + 142, x + 4, y + 150)), fill=CARTAO2,
                               outline="", tags=f"ponto_{n}")
        if pt["lane"]:
            self.texto(meio, y + 205, NOME_LANE[pt["lane"]], 10, SUAVE, ancora="center")
        y += 242

        def esquerda(y):
            y = self.avisos(y)
            if pt["op"]:
                essencial, topo = pt["op"]["runas"][0], y
                fundo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16)
                self.texto(40, y + 12, "Runa que o alezyn.gg colocou", 9, CORAL, True)
                self.runa(64, y + 58, 46, essencial)
                self.texto(98, y + 58, self.nome_runa(essencial), 13, TEXTO, True, "w", LARG - 140)
                y = self.pagina_runas(y + 92, pt["op"]) + 8
                self.c.tag_lower(self.caixa(20, topo, LARG - 20, y, CARTAO, 16))
                self.c.delete(fundo)
                y += 12
            elif pt["campeao"] and pt["lane"]:
                y = self.painel_habilidades(y, pt["campeao"], pt["lane"])
            return self.texto(20, y, "Boa sorte! Quando a partida acabar, eu mostro como você foi.",
                              9, SUAVE, larg=LARG - 40) + 8

        def direita(y):
            if pt["campeao"] and pt["lane"]:
                y = self.painel_itens(y, pt["campeao"], pt["lane"], pt["rival"])
                if pt["op"]:
                    y = self.painel_habilidades(y, pt["campeao"], pt["lane"])
            return y
        y = max(self.coluna(0, y, esquerda), self.coluna(1, y, direita))
        if not self.animando:
            self.animando = True
            self.animar()
        return y

    def arte_confronto(self, campeao, rival, topo=False):
        """As duas artes lado a lado. Precisa do pillow, porque vem em JPG."""
        ids = [self.nomes["ids"].get(i) for i in (campeao, rival) if i]
        ids = tuple(i for i in ids if i)
        if not Image or not ids:
            return None
        chave = ("topo" if topo else "arte", ids)
        if chave not in self.pedidas:
            self.pedidas.add(chave)
            esc, larg = self.esc, self.larg

            def montar():
                try:
                    artes = [self.trazer(f"{DDRAGON}/cdn/img/champion/splash/{i}_0.jpg")
                             for i in ids]
                    p = lambda v: round(v * esc)
                    pronta = (compor_topo(artes, p(larg), p(160)) if topo else
                              compor_arte(artes, p(larg - 40), p(230), p(16)))
                    self.eventos.put(("pronta", (chave, pronta, esc)))
                except (OSError, ValueError):
                    pass                           # fica o cartao liso
            threading.Thread(target=montar, daemon=True).start()
        return self.imgs.get(chave)

    def relogio(self):
        if self.inicio_jogo is None:
            return "Carregando"
        s = max(0, int(time.monotonic() - self.inicio_jogo))
        return f"{s // 60:02d}:{s % 60:02d}"

    def animar(self):
        """So troca cores de poucos itens, e descansa com a janela minimizada."""
        if not self.partida:
            self.animando = False
            return
        if self.raiz.state() != "iconic":
            self.passo += 1
            onda = lambda fase: (1 + math.sin(self.passo * 0.32 - fase)) / 2
            self.c.itemconfig("relogio", text=tr(self.relogio()))
            self.c.itemconfig("moldura_esq", fill=mistura(CARTAO2, CORAL, onda(0)))
            self.c.itemconfig("moldura_dir", fill=mistura(CARTAO2, MENTA, onda(math.pi)))
            for n in range(5):
                self.c.itemconfig(f"ponto_{n}", fill=mistura(
                    CARTAO2, mistura(CORAL, MENTA, n / 4), onda(n * 0.8)))
        self.raiz.after(120, self.animar)

    def faixa_atualizacao(self, y):
        v, pode = self.nova["versao"], bool(self.nova["arquivo"] and getattr(sys, "frozen", False))
        t = {"baixando": f"Baixando a versão {v}: {self.nova_pct}%",
             "trocando": "Conferindo e reiniciando...",
             "espera": "Atualização pronta. Entra quando você sair da partida.",
             "erro": "Não consegui atualizar. Seu app continua como estava."}.get(
                 self.nova_estado, f"Versão {v} disponível." +
                 (" O app fecha e abre de novo sozinho." if pode else ""))
        self.caixa(20, y, LARG - 20, y + 60, "#23423d", 16)
        ocupado = self.nova_estado in ("baixando", "trocando", "espera")
        self.texto(40, y + 30, t, 10, MENTA, True, "w", larg=360 if ocupado else 210)
        if self.nova_estado == "baixando":
            tot = LARG - 80
            self.caixa(40, y + 46, 40 + tot, y + 52, CARTAO2, 3)
            self.caixa(40, y + 46, 40 + max(6, tot * self.nova_pct / 100), y + 52, MENTA, 3)
        if not ocupado:
            self.botao(LARG - 156, y + 14, LARG - 40, y + 46,
                       ("Tentar de novo" if self.nova_estado == "erro" else "Atualizar") if pode
                       else "Abrir página", self.atualizar if pode else
                       lambda: webbrowser.open(self.nova["pagina"]))
        return y + 72

    def painel_chave(self, y):
        self.caixa(20, y, LARG - 20, y + 212, CARTAO, 16)
        recusada, falta = chave_recusada(self), self.falta_chave()
        self.texto(40, y + 14, "Cole sua chave da Riot" if recusada else
                   "Chave da Riot (opcional)", 13, TEXTO, True)
        if recusada:
            self.botao(LARG - 160, y + 10, LARG - 40, y + 36, "Usar sem chave", self.sem_chave,
                       CARTAO2, TEXTO)
        if self.msg_chave or recusada:
            t = self.msg_chave or self.coleta_txt
        elif not ARQ_CHAVE.exists() or self.coleta == "chave":
            t = ("Você está sem chave, e não precisa de uma: as runas chegam prontas. Com chave, "
                 "este PC também coleta partidas.")
        elif self.coleta in ("inicio", "espera"):
            t = self.coleta_txt
        elif self.cfg.get("chave_fixa"):
            t = "Chave pessoal salva. Este PC está coletando partidas."
        elif falta is None:
            t = "Chave salva. Este PC está coletando partidas."
        else:
            t = f"Chave salva, vence em cerca de {duracao(falta)}. Este PC está coletando partidas."
        self.texto(40, y + 42, t, 9, AMARELO if self.msg_chave else SUAVE, larg=LARG - 80)
        self.grupo("tipo_chave", None, lambda: self.texto(40, y + 97, "Tipo da chave", 10, TEXTO,
                                                          True, "w"),
                   (tr("Tipo da chave"), "24 horas é a que aparece na página inicial do site. "
                    "Pessoal é a do produto que a Riot aprovou, e não vence todo dia."))
        for x1, x2, fixa, nome in ((LARG - 230, LARG - 138, False, "24 horas"),
                                   (LARG - 132, LARG - 40, True, "Pessoal")):
            aqui = bool(self.cfg.get("chave_fixa")) == fixa
            self.botao(x1, y + 83, x2, y + 111, nome, lambda f=fixa: self.mudar_tipo(f),
                       CORAL if aqui else CARTAO2, FUNDO if aqui else TEXTO)
        self.caixa(40, y + 122, LARG - 40, y + 156, CARTAO2, 10)
        self.c.create_window(self.p(52), self.p(y + 139), window=self.entrada, anchor="w",
                             width=self.p(LARG - 104))
        meio = LARG / 2
        self.botao(40, y + 166, meio - 5, y + 198, "Pegar chave no site",
                   lambda: webbrowser.open("https://developer.riotgames.com/"), CARTAO2, TEXTO)
        self.botao(meio + 5, y + 166, LARG - 40, y + 198, "Salvar chave", self.salvar_chave)
        return y + 212

    def mudar_tipo(self, fixa):
        """Vale na hora, tambem para a chave que ja esta salva."""
        self.cfg["chave_fixa"] = fixa
        self.salvar_cfg()
        self.desenhar()

    def confronto(self):
        campeao, lane, inimigos, _ = self.sessao
        lane = self.lane_manual or lane or self.dados.lane_principal(campeao) or "TOP"
        rival = (self.manual or None) if self.manual is not None else \
            self.dados.adivinhar_oponente(inimigos, lane)
        return campeao, lane, rival

    def tela_selecao(self, y):
        campeao, lane, rival = self.confronto()
        nomes, larg = self.nomes["campeoes"], self.larg
        nome = nomes.get(campeao, f"Campeão {campeao}")
        nome_rival = nomes.get(rival, str(rival)) if rival else ""
        for x, i, inicial, cor in ((54, campeao, nome[:1], CORAL),
                                   (larg - 54, rival, nome_rival[:1] or "?", MENTA)):
            self.caixa(x - 33, y + 11, x + 33, y + 77, cor, 13)
            self.imagem(x, y + 44, 60, self.url_campeao(i), inicial)
        for dx, cor in ((1, "#0b0811"), (0, TEXTO)):   # sombra, para ler sobre a arte
            self.texto(100 + dx, y + 44 + dx, nome, 17, cor, True, "w")
            self.texto(larg - 100 + dx, y + 44 + dx, nome_rival or "Ainda não sei", 17, cor, True,
                       "e")
        self.texto(larg / 2, y + 44, "contra", 10, "#d8cfe6", ancora="center")
        y += 90
        opcoes = self.dados.recomendar(campeao, lane, rival)

        def runa(n):
            def desenho(y):
                if n < len(opcoes):
                    return self.cartao(y, opcoes[n], nome, rival, nome_rival,
                                       MENTA if n else CORAL) + 12
                self.caixa(20, y, LARG - 20, y + 84, CARTAO, 16)
                if opcoes:
                    self.texto(40, y + 20, "Só achei uma runa para esse campeão por enquanto. A "
                               "segunda aparece com mais partidas.", 10, SUAVE, larg=LARG - 80)
                else:
                    self.texto(40, y + 16, "Ainda sem partidas aqui", 12, TEXTO, True)
                    self.texto(40, y + 42, f"Não coletei {nome} nessa lane. Tente outra lane acima.",
                               9, SUAVE, larg=LARG - 80)
                return y + 96
            return desenho
        a = self.coluna(0, y, lambda y: self.selecao_escolhas(y, campeao, lane, rival, nome_rival))
        b = self.coluna(1, y, runa(0))
        if opcoes:
            b = max(b, self.coluna(2, y, runa(1)))
        b = self.coluna(1, b, lambda y: self.painel_itens(y, campeao, lane, rival, True))
        return max(a, b)

    def selecao_escolhas(self, y, campeao, lane, rival, nome_rival):
        """Primeira coluna: lane, inimigo, feiticos, habilidades e counters."""
        topo = y
        fundo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16)
        self.listas_confronto(y + 28, lane, nome_rival)
        f = self.linha_feiticos(y + 54, campeao)
        f = self.linha_usados(f, campeao, lane, rival)
        self.c.tag_lower(self.caixa(20, topo, LARG - 20, f + 4, CARTAO, 16))
        self.c.delete(fundo)
        y = f + 16
        if self.cheio:
            n, op, chave, pag = self.cheio
            topo = y
            f = self.texto(40, y + 14, "Suas páginas de runa estão cheias. Posso apagar a sua "
                           f"página \"{pag['name']}\" e pôr esta no lugar?", 10, AMARELO,
                           larg=LARG - 80)
            meio = LARG / 2
            self.botao(40, f + 10, meio - 5, f + 42, "Agora não", self.desistir, CARTAO2, TEXTO)
            self.botao(meio + 5, f + 10, LARG - 40, f + 42, "Apagar e trocar",
                       lambda: self.usar(n, op, chave, pag))
            self.c.tag_lower(self.caixa(20, topo, LARG - 20, f + 56, CARTAO, 16))
            y = f + 68
        if self.aviso:
            y = self.texto(20, y, self.aviso, 10, AMARELO, larg=LARG - 40) + 10
        if self.cfg.get("counter") and not self.sessao[3]:
            y = self.painel_counter(y, lane, rival)
        y = self.painel_habilidades(y, campeao, lane)
        if self.auto and not self.usou_mao:
            qual = {"usada": "a mais usada", "chance": "a de maior chance"}.get(
                self.auto, "a melhor das duas")
            y = self.texto(20, y, f"Runa automática: ponho {qual} quando você confirmar o "
                           "campeão.", 9, MENTA, larg=LARG - 40) + 8
        return y

    def nome_runa(self, i):
        return tr(self.nomes["runas"].get(i, str(i)))

    def runa(self, x, y, tam, i, com_nome=0):
        """Icone da runa, com nome ao lado se couber em com_nome, e o que ela faz no mouse."""
        nome = self.nome_runa(i)
        icone = self.nomes["icones"].get(i)
        if i in ARTE_FRAGMENTO:
            icone = f"perk-images/StatMods/StatMods{ARTE_FRAGMENTO[i]}Icon.png"
        faz = FAZ_FRAGMENTO.get(i) or self.nomes.get("descr", {}).get(i, "")

        def arte():
            self.imagem(x, y, tam, icone and f"{DDRAGON}/cdn/img/{icone}", nome[:1])
            if com_nome:
                self.texto(x + tam / 2 + 6, y, nome, 9 if len(nome) < 23 else 8, TEXTO,
                           ancora="w", larg=com_nome)
        self.grupo(f"runa_{self.col}_{int(x)}_{int(y)}", None, arte, (nome, faz))

    def pagina_runas(self, y, op):
        """As runas menores na ordem da pagina do LoL. Devolve onde termina."""
        ids, slot, meio = op["runas"], self.nomes.get("slot", {}), LARG / 2
        segunda = sorted(ids[4:6], key=lambda i: slot.get(i, 0))
        for x, estilo, lista in ((40, op["e1"], ids[1:4]), (meio + 6, op["e2"], segunda)):
            self.texto(x, y, self.nome_runa(estilo), 9, SUAVE, True)
            for n, i in enumerate(lista):
                self.runa(x + 12, y + 32 + n * 28, 24, i, 142)
        for n, i in enumerate(ids[6:]):
            self.runa(meio + 18 + n * 30, y + 32 + 2 * 28, 20, i)
        return y + 32 + 2 * 28 + 16

    def cartao(self, y, op, nome, rival, nome_rival, cor):
        fundo = self.caixa(20, y, LARG - 20, y + 10, CARTAO, 16)
        self.texto(40, y + 12, op["titulo"], 9, cor, True)
        self.runa(64, y + 58, 46, op["runas"][0])
        essencial = self.nome_runa(op["runas"][0])
        f = self.texto(98, y + 34, essencial, 13 if len(essencial) < 20 else 11, TEXTO, True,
                       larg=195)
        jogos = f"Usada em {pct(op['uso'])} das partidas. {milhar(op['n'])} jogos"
        if rival:
            jogos += f", {milhar(op['nm'])} contra {nome_rival}"
        f = self.texto(98, f + 1, jogos + ".", 8, SUAVE, larg=205)
        self.texto(LARG - 40, y + 30, pct(op["chance"], 1), 17, cor, True, "ne")
        self.texto(LARG - 40, y + 61, "chance de vitória", 8, SUAVE, ancora="ne")
        # barra de 0 a 100%, com um risco nos 50%
        b, tot = max(f + 8, y + 92), LARG - 80
        self.caixa(40, b, 40 + tot, b + 8, CARTAO2, 4)
        self.caixa(40, b, 40 + max(8, tot * op["chance"]), b + 8, cor, 4)
        self.c.create_rectangle(*map(self.p, (LARG / 2 - 1, b - 3, LARG / 2 + 1, b + 11)),
                                fill=TEXTO, outline="")
        f = self.pagina_runas(b + 18, op)
        if op["n"] < 30:
            f = self.texto(40, f + 2, "Amostra pequena, use como palpite.", 9, AMARELO)
        chave = (nome, tuple(op["runas"]))
        if self.escolhida == chave:
            self.botao(40, f + 8, LARG - 40, f + 40, "Página criada no LoL", lambda: None,
                       CARTAO2, MENTA)
        else:
            self.botao(40, f + 8, LARG - 40, f + 40, "Usar esta runa",
                       lambda: self.usar(nome, op, chave), cor if cor == CORAL else CARTAO2,
                       FUNDO if cor == CORAL else TEXTO)
        tom = mistura(CARTAO, cor, 0.13)
        self.c.tag_lower(self.c.create_rectangle(*map(self.p, (20, y + 40, LARG - 20, b - 6)),
                                                 fill=tom, outline=""))
        self.c.tag_lower(self.caixa(20, y, LARG - 20, b - 6, tom, 16))
        self.c.tag_lower(self.caixa(20, y, LARG - 20, f + 52, CARTAO, 16))
        self.c.delete(fundo)
        return f + 52

    # ------------------------------------------------------------ acoes
    def mudou_lane(self, _):
        self.lane_manual, self.manual = LANES[self.cb_lane.current()], None
        self.desenhar()
        self.automatico()
        self.por_feiticos()

    def lista_rivais(self):
        """Primeiro os inimigos que o LoL mostrou, depois todos os campeoes."""
        nomes = self.nomes["campeoes"]
        vistos = sorted({nomes[i] for i in self.sessao[2] if i in nomes})
        return [tr("Qualquer um")] + vistos + sorted(set(nomes.values()) - set(vistos), key=simples)

    def filtrar(self, t):
        t = simples(t)
        lista = self.lista_rivais()
        return ([n for n in lista if simples(n).startswith(t)]
                + [n for n in lista if t in simples(n) and not simples(n).startswith(t)])

    def digitou_rival(self, ev):
        if ev.keysym in ("Return", "Tab", "Up", "Down", "Escape") or not self.sessao:
            return
        self.digitando = True
        self.cb_rival["values"] = self.filtrar(self.cb_rival.get())

    def mudou_rival(self, _):
        if not self.sessao:
            return
        achados = self.filtrar(self.cb_rival.get())
        self.digitando = False
        if achados:
            inverso = {v: k for k, v in self.nomes["campeoes"].items()}
            self.manual = inverso.get(achados[0], 0)
        self.raiz.focus_set()
        self.desenhar()
        self.automatico()

    def desistir(self):
        self.cheio = None
        self.desenhar()

    def salvar_chave(self):
        chave = self.entrada.get().strip()
        if not FORMATO_CHAVE.fullmatch(chave):
            self.msg_chave = "Isso não parece a chave. Ela começa com RGAPI- e tem 42 caracteres."
        else:
            ARQ_CHAVE.write_text(chave, encoding="utf-8")
            self.entrada.delete(0, "end")
            self.raiz.focus_set()
            self.msg_chave = ""
            self.cfg["sem_chave"] = False
            self.salvar_cfg()
            self.coleta, self.coleta_txt = "inicio", "Testando a chave nova..."
            self.coletor.nova.set()
        self.desenhar()

    def sem_chave(self):
        """So para de coletar: as runas saem do runas.db que ja esta na pasta."""
        self.cfg["sem_chave"], self.msg_chave = True, ""
        self.salvar_cfg()
        self.desenhar()
        threading.Thread(target=self.vigiar_base, daemon=True).start()

    def falta_chave(self):
        """Segundos ate a chave vencer, contados de quando ela foi salva. None se nao da para
        saber: sem chave, ou passou de 24h e continua funcionando (chave que nao vence)."""
        if self.cfg.get("chave_fixa"):
            return None
        try:
            falta = ARQ_CHAVE.stat().st_mtime + VALIDADE - time.time()
        except OSError:
            return None
        return falta if falta > 0 and self.coleta != "chave" else None

    def passar_tempo(self):
        """Atualiza a contagem da chave de meio em meio minuto."""
        if not self.sessao and not self.ocupado():
            self.ajustar_tamanho()
            self.desenhar()
        self.raiz.after(30000, self.passar_tempo)

    def mudar_auto(self, valor):
        self.auto = valor
        self.cfg["auto"] = valor
        self.salvar_cfg()
        self.desenhar()

    def mudar_comuns(self):
        self.cfg["comuns"] = not self.cfg.get("comuns")
        self.salvar_cfg()
        self.desenhar()

    def mudar_counter(self):
        self.cfg["counter"] = not self.cfg.get("counter")
        self.salvar_cfg()
        self.desenhar()

    def mudar_aceitar(self):
        self.cfg["aceitar"] = not self.cfg.get("aceitar")
        self.salvar_cfg()
        self.desenhar()

    def salvar_cfg(self):
        CONFIG.write_text(json.dumps(self.cfg, indent=1), encoding="utf-8")

    # feiticos: o par guardado para o campeao vale mais que o padrao
    def feitico_salvo(self, tecla, campeao=None):
        base = self.cfg.get("campeoes", {}).get(str(campeao), {}) if campeao else \
            self.cfg.get("feiticos", {})
        return base.get(tecla, 0)

    def par_feiticos(self, campeao):
        d, f = (self.feitico_salvo(t, campeao) or self.feitico_salvo(t) for t in "DF")
        if d and d == f:                           # campeao pediu no D o que o padrao tem no F
            if self.feitico_salvo("D", campeao):
                f = self.feitico_salvo("D") if self.feitico_salvo("D") != d else 0
            else:
                d = self.feitico_salvo("F") if self.feitico_salvo("F") != f else 0
        return d, f

    def url_feitico(self, i):
        v = self.nomes["versao"]
        return v and i and f"{DDRAGON}/cdn/{v}/img/spell/Summoner{ARTE_FEITICO[i]}.png"

    def grupo(self, tag, acao, desenhar, dica=None):
        """Junta tudo que 'desenhar' criar em um item, clicavel e/ou com explicacao."""
        marca = self.c.create_line(0, 0, 0, 0)
        desenhar()
        for item in self.c.find_all():
            if item > marca:
                self.c.addtag_withtag(tag, item)
        self.c.delete(marca)
        if acao:
            self.c.tag_bind(tag, "<Button-1>", lambda _: acao())
        self.c.tag_bind(tag, "<Enter>", lambda _: (
            self.c.configure(cursor="hand2" if acao else "question_arrow"),
            dica and self.abrir_balao(*dica)))
        self.c.tag_bind(tag, "<Leave>", lambda _: (self.c.configure(cursor=""),
                                                   self.fechar_balao()))

    def linha_feiticos(self, y, campeao=None):
        """Os dois quadros D e F e, se um estiver aberto, a fileira. Devolve onde termina."""
        meio = LARG / 2
        for tecla, x in (("D", 36), ("F", meio + 6)):
            salvo = self.feitico_salvo(tecla, campeao)
            vale = salvo or self.feitico_salvo(tecla)

            def quadro(tecla=tecla, x=x, salvo=salvo, vale=vale):
                x2 = x + meio - 42
                if self.escolhendo == tecla:
                    self.caixa(x - 2, y - 2, x2 + 2, y + 50, CORAL, 12)
                self.caixa(x, y, x2, y + 48, CARTAO2, 10)
                self.texto(x + 14, y + 24, tecla, 12, CORAL, True, "center")
                self.icone_feitico(x + 46, y + 24, 36, vale)
                nome = FEITICOS.get(vale, "Não mexer")
                if campeao:
                    self.texto(x + 72, y + 7, nome, 10, TEXTO, True)
                    self.texto(x + 72, y + 26, "só neste campeão" if salvo else "padrão", 8, SUAVE)
                else:
                    self.texto(x + 72, y + 24, nome, 10, TEXTO, True, "w")
            self.grupo(f"slot_{tecla}", lambda t=tecla: self.abrir_feiticos(t), quadro)
        y += 58
        if self.escolhendo:
            vazio = "Usar o padrão" if campeao else "Não mexer"
            for n, i in enumerate([0] + list(FEITICOS)):
                x, tag = 53 + n * 37, f"op_{i}"
                self.grupo(tag, lambda i=i: self.mudou_feitico(self.escolhendo, i),
                           lambda x=x, i=i: self.icone_feitico(x, y + 17, 34, i))
                self.c.tag_bind(tag, "<Enter>", lambda _, i=i: (
                    self.c.configure(cursor="hand2"),
                    self.c.itemconfig("dica", text=tr(FEITICOS.get(i, vazio)))))
            self.texto(meio, y + 46, f"Escolha o feitiço do {self.escolhendo}", 9, AMARELO,
                       ancora="center", tags="dica")
            y += 60
        return y

    def icone_feitico(self, x, y, tam, i):
        self.imagem(x, y, tam, self.url_feitico(i), FEITICOS[i][:2] if i else "–")

    def abrir_feiticos(self, tecla):
        self.escolhendo = "" if self.escolhendo == tecla else tecla
        self.desenhar()

    def mudou_feitico(self, tecla, novo):
        campeao = self.sessao[0] if self.sessao and self.sessao[0] else None
        if campeao:
            base = self.cfg.setdefault("campeoes", {}).setdefault(str(campeao), {})
        else:
            base = self.cfg.setdefault("feiticos", {})
        outra = "F" if tecla == "D" else "D"
        if novo and base.get(outra) == novo:       # escolheu o que estava na outra: troca
            base[outra] = base.get(tecla, 0)
        base[tecla] = novo
        self.salvar_cfg()
        self.escolhendo = ""
        if campeao:
            self.aviso = (f"Guardei os feitiços de "
                          f"{self.nomes['campeoes'].get(campeao, 'este campeão')}.")
        self.desenhar()
        self.por_feiticos()

    def por_feiticos(self):
        """Depois que voce confirma o campeao; se mudar no LoL depois, eu nao desfaco."""
        if self.falta_ler():
            return
        if not (self.sessao and self.sessao[0] and self.sessao[3]):
            return
        lane = self.lane_manual or self.sessao[1]
        d, f = self.par_feiticos(self.sessao[0])
        proprio = any(self.feitico_salvo(t, self.sessao[0]) for t in "DF")
        if self.cfg.get("comuns") and not proprio:     # o que voce guardou para ele vale mais
            u = self.usados(*self.confronto())
            if u:
                d, f = u["d"], u["f"]
        pedido = (self.sessao[0], lane, d, f)
        if not (d or f) or pedido == self.feitos:
            return
        self.feitos = pedido

        def tarefa():
            try:
                self.cliente.por_feiticos(d, f, lane)
            except SemCliente:
                pass
            except Exception as e:
                self.eventos.put(("aviso", f"O LoL não aceitou os feitiços: {e}"))
        threading.Thread(target=tarefa, daemon=True).start()

    def automatico(self):
        """Com a chave ligada, cria a pagina depois que o campeao foi confirmado."""
        if self.falta_ler():
            return
        if not (self.auto and self.sessao and self.sessao[0] and self.sessao[3]) \
                or self.usou_mao or not self.nomes["campeoes"]:
            return
        campeao, lane, rival = self.confronto()
        opcoes = self.dados.recomendar(campeao, lane, rival)
        if not opcoes:
            return
        op = max(opcoes, key=lambda o: o["chance"])
        # "Automática": maior chance se houver bastante jogo; senao, a mais usada
        if self.auto == "usada" or (self.auto == "melhor" and op["n"] < BASTANTE):
            op = opcoes[0]
        nome = self.nomes["campeoes"].get(campeao, str(campeao))
        chave = (nome, tuple(op["runas"]))
        if chave != self.auto_feito:               # so refaz se a sugestao mudar
            self.auto_feito = chave
            self.usar(nome, op, chave, mao=False)

    def usar(self, nome, op, chave, trocar=None, mao=True):
        self.usou_mao = self.usou_mao or mao       # seu clique vale mais que o automatico
        self.aviso, self.cheio, self.op_pedida = "Criando a página...", None, (chave, op)
        self.desenhar()

        def tarefa():
            try:
                self.cliente.aplicar(nome, op, trocar)
                self.eventos.put(("aplicada", chave))
            except SemCliente:
                self.eventos.put(("aviso", "Não achei o LoL aberto."))
            except Exception as e:
                atual = None
                if "max" in str(e).lower():
                    try:
                        atual = self.cliente.pagina_atual()
                    except (SemCliente, ErroCliente):
                        pass
                    if atual:
                        self.eventos.put(("cheio", (nome, op, chave, atual)))
                    else:
                        self.eventos.put(("aviso", "Suas páginas de runa estão cheias. No LoL, "
                                          "selecione uma página sua que possa ser trocada e "
                                          "clique de novo."))
                else:
                    self.eventos.put(("aviso", f"O LoL recusou: {e}"))
        threading.Thread(target=tarefa, daemon=True).start()

    def vigiar_versao(self):
        while True:
            nova = procurar_atualizacao()
            if nova:
                self.eventos.put(("nova", nova))
            self.vigiar_base()
            time.sleep(6 * 3600)

    def vigiar_base(self):
        """Quem nao tem chave recebe as runas prontas. A antiga so sai depois da nova conferida."""
        if ARQ_CHAVE.exists() and not self.cfg.get("sem_chave"):
            return
        arquivo = arquivo_publicado(perguntar_github(ULTIMA_BASE), ".zip")
        if not arquivo or (arquivo["sha256"] == self.cfg.get("base") and BASE.exists()):
            return
        zipado, novo = PASTA / "base_baixando.tmp", PASTA / "base_nova.tmp"
        visto = [-10]

        def progresso(p):
            if p >= visto[0] + 5:
                visto[0] = p
                self.eventos.put(("base_pct", p))
        try:
            baixar_atualizacao(arquivo, zipado, progresso)
            abrir_pacote(zipado, novo)
            self.eventos.put(("base_nova", (novo, arquivo["sha256"])))
        except ErroAtualizacao:
            pass                                   # segue com a base que ja tinha
        finally:
            zipado.unlink(missing_ok=True)
            self.eventos.put(("base_pct", None))

    def trocar_base(self):
        if not self.base_nova or self.sessao or self.partida:
            return
        (novo, digital), self.base_nova = self.base_nova, None
        self.dados.con.close()                     # o Windows nao troca arquivo aberto
        try:
            novo.replace(BASE)                     # entra a nova, some a antiga
            self.cfg["base"] = digital
            self.salvar_cfg()
        except OSError:
            novo.unlink(missing_ok=True)
        self.dados = None
        self.recarregar_dados()
        self.desenhar()

    def fazer_pacote(self):
        if self.pacote_txt == "Gerando a base...":
            return
        self.pacote_txt = "Gerando a base..."
        self.desenhar()

        def tarefa():
            try:
                n, tam = gerar_pacote()
                mb = f"{tam / 1048576:.1f}"
                t = (f"Pronto: base_runas.zip, com {milhar(n)} partidas e "
                     f"{mb.replace('.', ',') if IDIOMA == 'pt' else mb} MB.")
            except (OSError, sqlite3.Error):
                t = "Não consegui gerar a base."
            self.eventos.put(("pacote", t))
        threading.Thread(target=tarefa, daemon=True).start()

    def atualizar(self):
        """So comeca com o seu clique. Baixa, confere e troca."""
        if self.nova_estado in ("baixando", "trocando", "espera"):
            return
        self.nova_estado, self.nova_pct = "baixando", 0
        self.desenhar()
        arquivo, destino = self.nova["arquivo"], PASTA / "alezyn_gg_baixando.tmp"

        def tarefa():
            visto = [0]

            def progresso(p):
                if p >= visto[0] + 4:
                    visto[0] = p
                    self.eventos.put(("nova_pct", p))
            try:
                baixar_atualizacao(arquivo, destino, progresso)
                self.eventos.put(("nova_pronta", destino))
            except ErroAtualizacao:
                self.eventos.put(("nova_erro", None))
        threading.Thread(target=tarefa, daemon=True).start()

    def aplicar_atualizacao(self):
        """Nunca no meio da fila encontrada, da selecao ou da partida."""
        if not self.nova_pronta or self.sessao or self.partida or self.fila:
            return
        novo, self.nova_pronta, self.nova_estado = self.nova_pronta, None, "trocando"
        self.desenhar()
        self.raiz.update_idletasks()
        try:
            trocar_programa(novo)
        except ErroAtualizacao:
            self.nova_estado = "erro"
            self.desenhar()
            return
        self.raiz.destroy()

    def recarregar_dados(self):
        if self.dados:
            self.dados.con.close()
        self.dados = Dados(melhor_banco())
        self.total = contar(self.dados.con)
        self.campeoes_ok = sum(max(c.values()) >= 100 for c in self.dados.freq.values())

    # ------------------------------------------------------------ segundo plano
    def buscar_nomes(self):
        nomes = carregar_nomes(IDIOMA)
        aprender_pares(melhor_banco(), nomes.get("tipo", {}))
        self.eventos.put(("nomes", nomes))

    def trazer(self, url):
        PASTA_IMG.mkdir(exist_ok=True)
        arq = PASTA_IMG / re.sub(r"[^A-Za-z0-9.]+", "_", url.split("/cdn/")[-1])
        if not arq.exists():
            with urllib.request.urlopen(url, timeout=8) as r:
                arq.write_bytes(r.read())
        return arq.read_bytes()

    def baixar_imagem(self, url, tam):
        esc = self.esc
        try:
            bruto = self.trazer(url)
            if Image:
                redondo = any(p in url for p in ("/img/champion/", "/img/spell/", "/img/item/"))
                bruto = ajustar(bruto, round(tam * esc), round(tam * esc / 6) if redondo else 0)
            self.eventos.put(("imagem", (url, tam, bruto, esc)))
        except (OSError, ValueError):
            pass                                   # fica a inicial no lugar

    def url_campeao(self, i):
        ident = self.nomes["ids"].get(i)
        return ident and f"{DDRAGON}/cdn/{self.nomes['versao']}/img/champion/{ident}.png"

    def vigiar(self):
        achou = None                           # quando a partida foi encontrada
        ultimo, visto = None, 0.0              # visto: ultima vez que vi a partida rodando
        mostrado = None                        # ultimo fim de partida que ja mandei para a tela
        while True:
            tempo = fim = None
            try:
                s = self.cliente.selecao()
                atual = ("selecao", s)
                fase = self.cliente.fase() if s is None else ""
                if fase in ("GameStart", "InProgress", "Reconnect"):
                    atual, tempo = ("partida", None), self.cliente.tempo_jogo()
                if fase in ("PreEndOfGame", "EndOfGame"):
                    fim = self.cliente.fim_de_jogo()
                if fase != "ReadyCheck":
                    if achou is not None:
                        self.eventos.put(("fim_fila", None))
                    achou = None
                elif achou is None:                # 3s para voce recusar, se quiser
                    achou = time.monotonic()
                    self.eventos.put(("achou", None))
                elif (self.cfg.get("aceitar") and not self.falta_ler()
                      and time.monotonic() - achou >= 3):
                    if self.cliente.aceitar():
                        self.eventos.put(("aceitei", None))
            except SemCliente:
                # ha quem configure o LoL para fechar o cliente durante o jogo
                tempo = self.cliente.tempo_jogo()
                no_jogo = tempo is not None or (ultimo and ultimo[0] == "partida"
                                                and time.monotonic() - visto < 60)
                atual = ("partida" if no_jogo else "sem_cliente", None)
            except Exception as e:
                atual = ("erro", str(e))
            if atual[0] == "partida" and (tempo is not None or atual != ultimo):
                visto = time.monotonic()
            if atual[0] == "selecao" and atual[1] and not atual[1][3] and self.cfg.get("counter"):
                try:
                    livres = self.cliente.disponiveis()
                    if livres != self.livres:
                        self.eventos.put(("livres", livres))
                except (SemCliente, ErroCliente):
                    pass
            if atual != ultimo:
                self.eventos.put(atual)
                ultimo = atual
            if fim and fim["jogo"] != mostrado:
                mostrado = fim["jogo"]
                self.eventos.put(("fim", fim))
            if tempo is not None:
                self.eventos.put(("tempo", time.monotonic() - tempo))
            time.sleep(3 if atual[0] == "partida" else 1)

    def atender(self):
        mudou = False
        while True:
            try:
                tipo, v = self.eventos.get_nowait()
            except queue.Empty:
                break
            if tipo == "capa":                     # so a arte do topo, sem redesenhar
                if v[2] != self.esc:               # mudou o tamanho enquanto montava
                    continue
                quadros, self.capa_pil = v[:2]
                self.capa_fila = [self.tk.PhotoImage(data=base64.b64encode(q)) for q in quadros]
                self.capa_ocupada = False
                continue
            if tipo == "tempo":                    # so acerta o relogio
                self.inicio_jogo = v
                continue
            # contador da coleta nao redesenha a escolha: fecharia a lista aberta
            mudou = mudou or not (tipo in ("coleta", "total") and (self.sessao or
                                                                   self.ocupado()))
            if tipo == "nomes":
                if v["campeoes"] or not self.nomes["campeoes"]:
                    self.nomes = v
            elif tipo == "imagem":
                url, tam, bruto, esc = v
                if esc != self.esc:
                    continue
                try:
                    img = self.tk.PhotoImage(data=base64.b64encode(bruto))
                    fator = max(1, round(img.width() / self.p(tam)))
                    self.imgs[url, tam] = img.subsample(fator) if fator > 1 else img
                except self.tk.TclError:
                    pass
            elif tipo == "pronta":
                if v[2] == self.esc:
                    self.imgs[v[0]] = self.tk.PhotoImage(data=base64.b64encode(v[1]))
            elif tipo == "coleta":
                mudou = mudou or (v[0] == "chave" and not self.sessao)   # sempre mostra
                self.coleta, self.coleta_txt = v
            elif tipo == "total":
                self.total = max(v, self.total)
            elif tipo == "livres":
                self.livres = v
            elif tipo == "base_pct":
                self.base_pct = v
            elif tipo == "base_nova":
                self.base_nova = v
            elif tipo == "procura":
                self.procura_txt = v
            elif tipo == "pacote":
                self.pacote_txt = v
            elif tipo == "fim":
                self.chegou_fim(v)
            elif tipo == "nova":
                if not self.nova_estado or self.nova_estado == "erro":
                    self.nova = v
            elif tipo == "nova_pct":
                self.nova_pct = v
            elif tipo == "nova_pronta":
                self.nova_pronta, self.nova_estado = v, "espera"
            elif tipo == "nova_erro":
                self.nova_estado = "erro"
            elif tipo == "aviso":
                self.aviso = v
            elif tipo == "fim_fila":
                self.fila = None
            elif tipo in ("achou", "aceitei"):
                self.fila = tipo
                self.raiz.bell()                   # avisa mesmo com voce longe da tela
            elif tipo == "cheio":
                self.cheio, self.aviso = v, ""
            elif tipo == "aplicada":
                self.escolhida, self.aviso = v, ""
                if self.op_pedida and self.op_pedida[0] == v:
                    self.op_usada = self.op_pedida[1]
            else:
                self.mudou_lol(tipo, v)
        if mudou:
            self.desenhar()
            self.automatico()
            self.por_feiticos()
        if self.base_nova:
            self.trocar_base()
        if self.nova_pronta:
            self.aplicar_atualizacao()
            if self.nova_estado == "trocando":     # ja fechou para abrir a nova
                return
        self.raiz.after(150, self.atender)

    def ocupado(self):
        """Lista aberta ou chave sendo colada: redesenhar agora atrapalharia."""
        foco = str(self.raiz.tk.call("focus"))
        return "popdown" in foco or foco == str(self.entrada)

    def mudou_lol(self, tipo, v):
        antes, self.lol = self.sessao, tipo
        self.fila = None
        if bool(antes) != (tipo == "selecao" and bool(v)):
            self.escolhendo = ""
        nova = v if tipo == "selecao" else None
        if antes and not nova and antes[0]:        # guarda o confronto para a tela de partida
            campeao, lane, rival = self.confronto()
            self.ultima = (time.monotonic(), dict(campeao=campeao, lane=lane, rival=rival,
                                                  op=self.op_usada))
        self.sessao = nova
        if nova or tipo == "partida":
            self.resumo = None                     # comecou outra: sai o fim da anterior
        if tipo == "partida":
            if not self.partida:
                recente = self.ultima and time.monotonic() - self.ultima[0] < 120
                self.partida = self.ultima[1] if recente else dict(
                    campeao=None, lane="", rival=None, op=None)
                self.inicio_jogo = None
        elif tipo != "erro":                       # uma falha passageira nao encerra a partida
            if self.partida:
                self.fim_de, self.partida, self.ultima = self.partida, None, None
                self.recarregar_dados()
        if nova and not antes:                     # comecou uma selecao
            self.op_usada = self.op_pedida = self.feitos = None
            self.recarregar_dados()
            self.ajustar_tamanho()                 # pode ter mudado de monitor
            self.raiz.deiconify()
            self.raiz.attributes("-topmost", True)
            cor_da_janela(self.raiz)               # o Tk pode recriar a moldura aqui
            self.raiz.lift()
        elif antes and not nova:
            self.raiz.attributes("-topmost", False)
            cor_da_janela(self.raiz)
            self.recarregar_dados()
            self.manual = self.lane_manual = self.escolhida = None
            self.aviso, self.digitando, self.cheio = "", False, None
            self.auto_feito, self.usou_mao = None, False


def main():
    ap = argparse.ArgumentParser(description="alezyn.gg")
    ap.add_argument("--pasta", help="pasta onde o League of Legends esta instalado")
    ap.add_argument("--atualizado", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)    # texto nitido
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("alezyn.gg")
    except (ImportError, AttributeError, OSError):
        pass
    import tkinter as tk
    from tkinter import messagebox
    raiz = tk.Tk()
    trava = socket.socket()                    # impede duas copias coletando juntas
    livre, prazo = False, time.monotonic() + (20 if args.atualizado else 0)
    while not livre:                           # apos atualizar, espera a antiga fechar
        try:
            trava.bind(("127.0.0.1", 47653))
            livre = True
        except OSError:
            if time.monotonic() >= prazo:
                break
            time.sleep(0.5)
    if not livre:
        raiz.withdraw()
        messagebox.showinfo("alezyn.gg", tr("O alezyn.gg já está aberto."))
        return
    con = abrir_banco()
    con.close()
    App(raiz, Cliente(args.pasta))
    raiz.mainloop()
    try:                                       # junta tudo no runas.db, para poder copiar
        con = sqlite3.connect(BANCO, timeout=3)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
    except sqlite3.Error:
        pass


if __name__ == "__main__":
    main()
