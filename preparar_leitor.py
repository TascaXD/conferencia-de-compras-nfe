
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


def incluir_pasta(arquivo, pasta, destino):
    for path in sorted(pasta.rglob('*')):
        relative = path.relative_to(pasta)
        if path.is_file() and not IGNORAR.intersection(relative.parts):
            arquivo.write(path, destino / relative)


def preparar(destino):
    with ZipFile(destino, 'x', compression=ZIP_DEFLATED) as arquivo:
        for nome in ('python.exe', 'pythonw.exe', 'python3.dll', 'python314.dll',
                     'vcruntime140_1.dll', 'vcruntime140.dll', 'LICENSE.txt'):
            arquivo.write(PYTHON / nome, nome)
        arquivo.writestr('python314._pth', '.\nLib\nDLLs\nbibliotecas\n')
        incluir_pasta(arquivo, PYTHON / 'Lib', Path('Lib'))
        incluir_pasta(arquivo, PYTHON / 'DLLs', Path('DLLs'))
        incluir_pasta(arquivo, PROJETO / 'bibliotecas' / 'winrt', Path('bibliotecas/winrt'))
        incluir_pasta(arquivo, Path(PIL.__file__).resolve().parent, Path('bibliotecas/PIL'))
        arquivo.write(PROJETO / 'bibliotecas' / 'typing_extensions.py', 'bibliotecas/typing_extensions.py')
        for nome in ARQUIVOS:
            arquivo.write(PROJETO / nome, nome)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--comparar':
        status = verificar_destino_instalado(Path(sys.argv[2]), Path(sys.argv[3]))
        raise SystemExit({'ausente': 0, 'igual': 22, 'diferente': 25}[status])
    preparar(Path(sys.argv[1]))
