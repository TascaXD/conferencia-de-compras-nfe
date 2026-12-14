
"""Monta em arquivo ZIP a versão que será instalada em Arquivos de Programas."""
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile
import PIL

PROJETO = Path(__file__).resolve().parent
PYTHON = Path(sys.base_prefix)
ARQUIVOS = ('canal_leitor.py', 'leitor_autorizado.py', 'consultar_intersig.py',
            'sessao_intersig.py', 'importar_pedidos.py', 'identidade_produto.py')
IGNORAR = {'__pycache__', 'site-packages', 'test', 'tests', 'idlelib', 'tkinter', 'ensurepip'}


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
    preparar(Path(sys.argv[1]))
