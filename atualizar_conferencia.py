"""Baixa uma versão publicada e abre o conferidor a partir do disco local."""
from hashlib import file_digest, sha256
import json
import zlib
import os
from pathlib import Path
import re
from shutil import copyfile
from subprocess import Popen
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ORIGEM = Path(r'\\tsclient\C\Users\Master\Documents\Codex\ConferenciaCompras-Atualizacoes')
COPIA_INICIAL = Path(__file__).resolve().parent
MANIFESTO = 'manifesto_versao.json'
HASHES = 'hashes_versao.json'
ARQUIVOS_NOVOS = {'interface_compras.py', 'syma-logo.webp', 'identidade_produto.py'}
ARQUIVOS_MINIMOS = (
    'python/python.exe', 'python/pythonw.exe', 'python/python314._pth', 'python/python314.dll',
    'conferencia.py', 'consultar_intersig.py', 'diagnostico.py', 'importar_pedidos.py', 'origem_intersig.py',
    'autorizacao_leitor.py', 'sessao_intersig.py', 'canal_leitor.py',
)


def versao_em(pasta):
    versao = (pasta / 'atual.txt').read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-f]{12}', versao):
        raise ValueError('Identificador da versão inválido.')
    return versao


def mapa_sha256(pasta):
    arquivos = {}
    for caminho in pasta.rglob('*'):
        if caminho.is_file() and caminho not in (pasta / MANIFESTO, pasta / HASHES):
            with caminho.open('rb') as arquivo:
                arquivos[caminho.relative_to(pasta).as_posix()] = file_digest(arquivo, 'sha256').hexdigest()
    return arquivos


def nomes_validos(arquivos):
    return all(nome and all(parte not in ('', '.', '..') for parte in nome.split('/'))
               and '\\' not in nome and ':' not in nome for nome in arquivos)


def versao_completa(pasta, *, inicial_legada=False):
    if not all((pasta / caminho).is_file() for caminho in ARQUIVOS_MINIMOS):
        return False
    try:
        sizes = json.loads((pasta / MANIFESTO).read_text(encoding='utf-8'))
    except FileNotFoundError:
        # Só a instalação inicial anterior à interface nova dispensa manifesto.
        try:
            return inicial_legada and 'interface_compras' not in (
                pasta / 'conferencia.py').read_text(encoding='utf-8')
        except (OSError, ValueError):
            return False
    except (OSError, ValueError):
        return False
    if not isinstance(sizes, dict) or not nomes_validos(sizes) or not set(ARQUIVOS_MINIMOS) <= sizes.keys():
        return False
    try:
        if not all(type(size) is int and (pasta / nome).is_file()
                   and (pasta / nome).stat().st_size == size for nome, size in sizes.items()):
            return False
        modern = 'identidade_produto.py' in sizes or (pasta / 'identidade_produto.py').exists()
        if not modern and HASHES not in sizes:
            return True  # Manifesto histórico, validado por tamanho.
        hashes = json.loads((pasta / HASHES).read_text(encoding='utf-8'))
        if (not isinstance(hashes, dict) or not ARQUIVOS_NOVOS <= hashes.keys()
                or sizes.keys() - {HASHES} != hashes.keys()):
            return False
        for nome, esperado in hashes.items():
            with (pasta / nome).open('rb') as arquivo:
                if file_digest(arquivo, 'sha256').hexdigest() != esperado:
                    return False
        return True
    except (OSError, ValueError):
        return False


def validar_pacote(caminho, pasta):
    with ZipFile(caminho) as pacote:
        for nome in (MANIFESTO, HASHES):
            if pacote.read(nome) != (pasta / nome).read_bytes():
                raise ValueError(f'O arquivo {nome} no ZIP difere da versão preparada.')
        hashes = json.loads((pasta / HASHES).read_bytes())
        nomes = [info.filename for info in pacote.infolist() if not info.is_dir()]
        if sorted(nomes) != sorted([*hashes, MANIFESTO, HASHES]):
            raise ValueError('O ZIP contém arquivos ausentes, extras ou repetidos.')
        for nome, esperado in hashes.items():
            with pacote.open(nome) as arquivo:
                if file_digest(arquivo, 'sha256').hexdigest() != esperado:
                    raise ValueError(f'Conteúdo inválido no ZIP: {nome}.')


def substituir_copia(app, destino, temporaria):
    antiga = temporaria / 'copia_danificada'
    if destino.exists():
        if versao_completa(destino):
            return
        destino.rename(antiga)
    try:
        app.rename(destino)
    except OSError:
        if versao_completa(destino):
            return  # Outra abertura já concluiu a instalação.
        if antiga.exists() and not destino.exists():
            antiga.rename(destino)
        raise


def _copiar_com_progresso(origem_zip, destino_zip):
    total = origem_zip.stat().st_size
    copiado = 0
    tty = sys.stdout.isatty()
    with origem_zip.open('rb') as src, destino_zip.open('wb') as dst:
        while chunk := src.read(262144):
            dst.write(chunk)
            copiado += len(chunk)
            if tty and total > 0:
                pct = min(100, int(copiado * 100 / total))
                cheios = pct // 5
                barra = '#' * cheios + '.' * (20 - cheios)
                print(f'\rCopiando arquivos: [{barra}] {pct:3d}%', end='', flush=True)
    if tty and total > 0:
        print(flush=True)


def _extrair_com_progresso(arquivo, app):
    if not sys.stdout.isatty():
        arquivo.extractall(app)
        return
    itens = arquivo.infolist()
    total = len(itens)
    for indice, info in enumerate(itens, 1):
        arquivo.extract(info, app)
        if total > 0 and (indice == total or indice % 10 == 0):
            pct = min(100, int(indice * 100 / total))
            print(f'\rPreparando aplicativo: {pct:3d}%', end='', flush=True)
    if total > 0:
        print(flush=True)


def instalar_versao(origem, cache):
    versao = versao_em(origem)
    destino = cache / versao
    if not versao_completa(destino):
        cache.mkdir(parents=True, exist_ok=True)
        print(f'Copiando a versão {versao} para o computador remoto...', flush=True)
        with TemporaryDirectory(dir=cache) as temp:
            temporaria = Path(temp)
            pacote = temporaria / 'versao.zip'
            _copiar_com_progresso(origem / 'pacotes' / f'{versao}.zip', pacote)
            app = temporaria / 'app'
            with ZipFile(pacote) as arquivo:
                _extrair_com_progresso(arquivo, app)
            if not versao_completa(app):
                raise ValueError('O pacote da versão está incompleto.')
            substituir_copia(app, destino, temporaria)

    with TemporaryDirectory(dir=cache) as temp:
        ponteiro = Path(temp) / 'atual.txt'
        ponteiro.write_text(versao + '\n', encoding='ascii')
        os.replace(ponteiro, cache / ponteiro.name)
    return destino


def escolher_versao(origem, cache, copia_inicial):
    try:
        return instalar_versao(origem, cache), None
    except (OSError, BadZipFile, zlib.error, ValueError) as erro:
        motivo = str(erro)
    try:
        anterior = cache / versao_em(cache)
    except (OSError, ValueError):
        anterior = copia_inicial
    if versao_completa(anterior):
        return anterior, motivo
    if versao_completa(copia_inicial, inicial_legada=True):
        return copia_inicial, motivo
    raise ValueError(f'Nenhuma cópia local pôde ser aberta. {motivo}')


def origem_configurada(instalacao):
    env_origin = os.environ.get('CONFERENCIA_ORIGEM_ATUALIZACAO', '').strip()
    if env_origin:
        origin = Path(env_origin)
        if not origin.is_absolute():
            raise ValueError('Informe um caminho absoluto em CONFERENCIA_ORIGEM_ATUALIZACAO.')
        return origin
    config = instalacao / 'origem_atualizacao.txt'
    try:
        value = config.read_text(encoding='utf-8-sig').strip()
    except FileNotFoundError:
        return ORIGEM
    if not value:
        return None
    origin = Path(value)
    if not origin.is_absolute():
        raise ValueError('Informe um caminho absoluto em origem_atualizacao.txt.')
    return origin


def cache_da_origem(base, origem):
    if origem == ORIGEM:
        return base / 'versoes'
    channel = sha256(os.path.normcase(str(origem)).encode('utf-8')).hexdigest()[:24]
    return base / 'canais' / channel


def main():
    base = Path(os.environ['LOCALAPPDATA']) / 'ConferenciaCompras'
    origem = origem_configurada(COPIA_INICIAL)
    if origem is None:
        if not versao_completa(COPIA_INICIAL, inicial_legada=True):
            raise ValueError('A instalação local está incompleta.')
        versao, motivo = COPIA_INICIAL, None
    else:
        versao, motivo = escolher_versao(origem, cache_da_origem(base, origem), COPIA_INICIAL)
    if motivo:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, f'A atualização não foi concluída. A versão local será aberta.\n\n{motivo}',
            'Conferência de Compras', 0x40,
        )
    Popen([str(versao / 'python' / 'pythonw.exe'), '-B', str(versao / 'conferencia.py')], cwd=versao)


if __name__ == '__main__':
    main()
