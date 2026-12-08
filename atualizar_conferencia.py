"""Baixa uma versão publicada e abre o conferidor a partir do disco local."""
import json
import os
from pathlib import Path
import re
from shutil import copyfile
from subprocess import Popen
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ORIGEM = Path(r'\\tsclient\C\Users\Master\Documents\Codex\ConferenciaCompras-Atualizacoes')
COPIA_INICIAL = Path(__file__).resolve().parent
MANIFESTO = 'manifesto_versao.json'
ARQUIVOS_MINIMOS = (
    'python/python.exe', 'python/pythonw.exe', 'python/python314._pth', 'python/python314.dll',
    'conferencia.py', 'consultar_intersig.py', 'importar_pedidos.py', 'origem_intersig.py',
    'autorizacao_leitor.py', 'sessao_intersig.py', 'canal_leitor.py',
)


def versao_em(pasta):
    versao = (pasta / 'atual.txt').read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-f]{12}', versao):
        raise ValueError('Identificador da versão inválido.')
    return versao


def versao_completa(pasta):
    if not all((pasta / caminho).is_file() for caminho in ARQUIVOS_MINIMOS):
        return False
    try:
        manifesto = json.loads((pasta / MANIFESTO).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return True  # Cópias instaladas antes do manifesto.
    except (OSError, ValueError):
        return False
    if not isinstance(manifesto, dict) or not set(ARQUIVOS_MINIMOS) <= manifesto.keys():
        return False
    try:
        return all((pasta / nome).is_file() and (pasta / nome).stat().st_size == tamanho
                   for nome, tamanho in manifesto.items())
    except OSError:
        return False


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


def instalar_versao(origem, cache):
    versao = versao_em(origem)
    destino = cache / versao
    if not versao_completa(destino):
        cache.mkdir(parents=True, exist_ok=True)
        print(f'Copiando a versão {versao} para o computador remoto...', flush=True)
        with TemporaryDirectory(dir=cache) as temp:
            temporaria = Path(temp)
            pacote = temporaria / 'versao.zip'
            copyfile(origem / 'pacotes' / f'{versao}.zip', pacote)
            app = temporaria / 'app'
            with ZipFile(pacote) as arquivo:
                arquivo.extractall(app)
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
    except (OSError, BadZipFile, ValueError) as erro:
        motivo = str(erro)
    try:
        anterior = cache / versao_em(cache)
    except (OSError, ValueError):
        anterior = copia_inicial
    if versao_completa(anterior):
        return anterior, motivo
    if versao_completa(copia_inicial):
        return copia_inicial, motivo
    raise ValueError(f'Nenhuma cópia local pôde ser aberta. {motivo}')


def main():
    pasta = Path(os.environ['LOCALAPPDATA']) / 'ConferenciaCompras' / 'versoes'
    versao, motivo = escolher_versao(ORIGEM, pasta, COPIA_INICIAL)
    if motivo:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, f'A atualização não foi concluída. A versão local será aberta.\n\n{motivo}',
            'Conferência de Compras', 0x40,
        )
    Popen([str(versao / 'python' / 'pythonw.exe'), '-B', str(versao / 'conferencia.py')], cwd=versao)


if __name__ == '__main__':
    main()
