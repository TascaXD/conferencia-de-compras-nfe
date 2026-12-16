
"""Monta em arquivo ZIP a versão que será instalada em Arquivos de Programas."""
import hashlib
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile
import PIL

PROJETO = Path(__file__).resolve().parent
PYTHON = Path(sys.base_prefix)
ARQUIVOS = ('canal_leitor.py', 'leitor_autorizado.py', 'consultar_intersig.py',
            'sessao_intersig.py', 'importar_pedidos.py', 'identidade_produto.py', 'diagnostico.py')
IGNORAR = {'__pycache__', 'site-packages', 'test', 'tests', 'idlelib', 'tkinter', 'ensurepip'}


def _sha256_bytes(stream):
    digest = hashlib.sha256()
    while chunk := stream.read(65536):
        digest.update(chunk)
    return digest.hexdigest()


def hashes_pacote(pacote_zip):
    """Retorna {caminho_relativo: sha256} dos arquivos contidos no ZIP do leitor."""
    hashes = {}
    with ZipFile(pacote_zip, 'r') as arquivo:
        for info in arquivo.infolist():
            if info.is_dir():
                continue
            with arquivo.open(info, 'r') as entrada:
                hashes[info.filename.replace('\\', '/')] = _sha256_bytes(entrada)
    return hashes


def hashes_pasta(pasta):
    """Retorna {caminho_relativo: sha256} dos arquivos instalados na pasta."""
    hashes = {}
    for path in sorted(pasta.rglob('*')):
        relative = path.relative_to(pasta)
        if path.is_file() and '__pycache__' not in relative.parts:
            with path.open('rb') as entrada:
                hashes[relative.as_posix()] = _sha256_bytes(entrada)
    return hashes


def verificar_destino_instalado(destino, pacote_zip):
    """Compara o diretório instalado com o ZIP e retorna 'ausente', 'igual' ou 'diferente'."""
    destino = Path(destino)
    if not destino.exists():
        return 'ausente'
    if not destino.is_dir():
        return 'diferente'
    return 'igual' if hashes_pasta(destino) == hashes_pacote(Path(pacote_zip)) else 'diferente'


def listar_pasta(pasta, destino):
    itens = []
    for path in sorted(pasta.rglob('*')):
        relative = path.relative_to(pasta)
        if path.is_file() and not IGNORAR.intersection(relative.parts):
            itens.append((path, (destino / relative).as_posix()))
    return itens


def incluir_pasta(arquivo, pasta, destino):
    for path, destino_arquivo in listar_pasta(pasta, destino):
        arquivo.write(path, destino_arquivo)


def preparar(destino):
    entradas = [
        (PYTHON / nome, nome)
        for nome in ('python.exe', 'pythonw.exe', 'python3.dll', 'python314.dll',
                     'vcruntime140_1.dll', 'vcruntime140.dll', 'LICENSE.txt')
    ]
    entradas.extend(listar_pasta(PYTHON / 'Lib', Path('Lib')))
    entradas.extend(listar_pasta(PYTHON / 'DLLs', Path('DLLs')))
    entradas.extend(listar_pasta(PROJETO / 'bibliotecas' / 'winrt', Path('bibliotecas/winrt')))
    entradas.extend(listar_pasta(Path(PIL.__file__).resolve().parent, Path('bibliotecas/PIL')))
    entradas.append((PROJETO / 'bibliotecas' / 'typing_extensions.py', 'bibliotecas/typing_extensions.py'))
    entradas.extend((PROJETO / nome, nome) for nome in ARQUIVOS)

    total = len(entradas)
    ultimo_pct = -1
    with ZipFile(destino, 'x', compression=ZIP_DEFLATED) as arquivo:
        arquivo.writestr('python314._pth', '.\nLib\nDLLs\nbibliotecas\n')
        for indice, (origem, destino_arquivo) in enumerate(entradas, 1):
            arquivo.write(origem, destino_arquivo)
            pct = 15 + int(indice * 50 / max(1, total))
            if pct >= ultimo_pct + 3 or indice == total:
                ultimo_pct = pct
                print(f'PROGRESSO:{pct}:Preparando pacote do leitor…', flush=True)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--comparar':
        status = verificar_destino_instalado(Path(sys.argv[2]), Path(sys.argv[3]))
        raise SystemExit({'ausente': 0, 'igual': 22, 'diferente': 25}[status])
    preparar(Path(sys.argv[1]))
