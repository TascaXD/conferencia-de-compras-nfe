"""Baixa uma versão publicada e abre o conferidor a partir do disco local."""
import os
from pathlib import Path
import re
from shutil import copyfile
from subprocess import Popen
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ORIGEM = Path(r'\\tsclient\C\Users\Master\Documents\Codex\ConferenciaCompras-Atualizacoes')
COPIA_INICIAL = Path(__file__).resolve().parent


def versao_em(pasta):
    versao = (pasta / 'atual.txt').read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-f]{12}', versao):
        raise ValueError('Identificador da versão inválido.')
    return versao


def versao_completa(pasta):
    return all((pasta / caminho).is_file() for caminho in (
        'python/pythonw.exe', 'python/python314._pth', 'conferencia.py', 'consultar_intersig.py',
    ))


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
            try:
                app.rename(destino)
            except OSError:
                if not versao_completa(destino):
                    raise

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
