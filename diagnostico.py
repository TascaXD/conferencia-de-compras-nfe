"""Diagnóstico técnico estruturado, com rotação e isolamento por sessão/usuário."""
import ctypes as c
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re

VERSAO_APP = '44'
MAX_LOG_BYTES = 512 * 1024
BACKUP_COUNT = 3
MAX_RECORTES = 20
_CAMINHO_ATIVO = None


def ambiente_execucao():
    session = os.environ.get('SESSIONNAME', '').upper()
    if session.startswith('RDP-') or session.startswith('ICA-'):
        return 'TS'
    try:
        if c.windll.user32.GetSystemMetrics(0x1000):
            return 'TS'
    except Exception:
        pass
    return 'local'


def sessao_atual():
    return os.environ.get('SESSIONNAME', '').strip() or 'console'


def pasta_diagnostico():
    custom = os.environ.get('CONFERENCIA_PASTA_DIAGNOSTICO', '').strip()
    if custom:
        return Path(custom)
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    return base / 'ConferenciaCompras'


def configurar_logger(nome='conferencia'):
    global _CAMINHO_ATIVO
    logger = logging.getLogger(nome)
    log_path = pasta_diagnostico() / 'diagnostico.log'
    if any(
        isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == log_path
        for handler in logger.handlers
    ):
        _CAMINHO_ATIVO = log_path
        return logger
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_path, maxBytes=MAX_LOG_BYTES, backupCount=BACKUP_COUNT, encoding='utf-8'
        )
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        _CAMINHO_ATIVO = log_path
    except OSError:
        pass
    return logger


def _sanitizar(valor, limite=180):
    texto = ' '.join(str(valor).split())
    return texto[:limite] + ('…' if len(texto) > limite else '')


def registrar_evento(etapa, nivel='WARNING', logger_nome='conferencia', **dados):
    logger = configurar_logger(logger_nome)
    campos = [
        f'etapa={_sanitizar(etapa, 40)}',
        f'app=v{VERSAO_APP}',
        f'ambiente={ambiente_execucao()}',
        f'sessao={_sanitizar(sessao_atual(), 30)}',
        f'pid={os.getpid()}',
    ]
    ordem = (
        'versao_leitor', 'nfe', 'pedido', 'linha', 'coluna',
        'ocr_inicial', 'tentativas', 'motivo', 'duracao_ms', 'grade', 'escala',
    )
    vistos = set()
    for chave in (*ordem, *dados.keys()):
        if chave in vistos or chave not in dados:
            continue
        vistos.add(chave)
        valor = dados[chave]
        if valor in (None, '', [], ()):
            continue
        if isinstance(valor, (list, tuple)):
            texto = '; '.join(_sanitizar(item, 60) for item in valor[:6])
        else:
            texto = _sanitizar(valor)
        campos.append(f'{chave}={texto}')
    mensagem = ' | '.join(campos)
    log_fn = getattr(logger, str(nivel).lower(), logger.info)
    log_fn(mensagem)
    return mensagem


def salvar_recorte_diagnostico(imagem, pedido='', linha=0, coluna=''):
    if os.environ.get('CONFERENCIA_DIAGNOSTICO_RECORTES') != '1' or imagem is None:
        return None
    pasta = pasta_diagnostico() / 'recortes'
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        limpo = lambda texto: re.sub(r'[^A-Za-z0-9_-]+', '_', str(texto or 'sem_id')).strip('_') or 'sem_id'
        nome = f'ped_{limpo(pedido)}_l{int(linha or 0):03d}_{limpo(coluna)}_{os.getpid()}.png'
        destino = pasta / nome
        imagem.save(destino, 'PNG')
        arquivos = sorted(pasta.glob('*.png'), key=lambda p: p.stat().st_mtime, reverse=True)
        for antigo in arquivos[MAX_RECORTES:]:
            try:
                antigo.unlink()
            except OSError:
                pass
        return destino
    except OSError:
        return None
