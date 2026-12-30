"""Publica uma versão verificada para o atalho da sessão remota."""
import argparse
import json
import zlib
import os
from pathlib import Path
import re
from shutil import copyfile, make_archive
from subprocess import check_output, run
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from atualizar_conferencia import HASHES, MANIFESTO, mapa_sha256, validar_pacote, versao_completa


PROJETO = Path(__file__).resolve().parent
PUBLICACAO = PROJETO.parent / 'ConferenciaCompras-Atualizacoes'
BASE_PORTATIL = PROJETO.parent / 'Conferencia-de-Compras-cf42484.zip'
INSTALACAO_REMOTA = ('Atualizar e Abrir.cmd', 'atualizar_conferencia.py')
CODIGO = (
    'interface_compras.py', 'syma-logo.webp', 'identidade_produto.py', 'LEIA-ME.txt',
    'autorizacao_leitor.py', 'canal_leitor.py', 'conferencia.py', 'consultar_intersig.py', 'diagnostico.py',
    'importar_pedidos.py', 'Instalar Leitor.ps1', 'leitor_autorizado.py', 'origem_intersig.py', 'preparar_leitor.py',
    'sessao_intersig.py', 'verificar_conferencia.py', 'bibliotecas', *INSTALACAO_REMOTA,
)
ATALHO = r'''@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" >nul 2>&1 || goto indisponivel
set "ORIGEM=%CD%"
set "VERSAO="
for /f "delims=" %%V in ('findstr /r /x "[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]" atual.txt 2^>nul') do set "VERSAO=%%V"
if not defined VERSAO goto semversao
if not exist "versoes\%VERSAO%\python\python.exe" goto semversao
set "CONFERENCIA_ORIGEM_ATUALIZACAO=%ORIGEM%"
set "PYTHON_ATUALIZADOR=%LOCALAPPDATA%\ConferenciaCompras\versoes\%VERSAO%\python\python.exe"
if exist "%PYTHON_ATUALIZADOR%" (
    "%PYTHON_ATUALIZADOR%" -B -X utf8 "%~dp0atualizar_conferencia.py"
) else (
    "versoes\%VERSAO%\python\python.exe" -B -X utf8 "%~dp0atualizar_conferencia.py"
)
set "RESULTADO=%ERRORLEVEL%"
popd
exit /b %RESULTADO%

:semversao
popd
echo A pasta de atualizacoes nao contem uma versao completa.
pause
exit /b 1

:indisponivel
echo A pasta de atualizacoes esta indisponivel nesta sessao do Windows.
pause
exit /b 1
'''


def montar_versao(pasta, commit):
    with TemporaryDirectory(dir=pasta.parent) as temp:
        temporaria = Path(temp)
        with ZipFile(BASE_PORTATIL) as base:
            base.extractall(temporaria)
        app = temporaria / 'Conferencia de Compras'
        arquivo = temporaria / 'codigo.zip'
        run(['git', 'archive', '--format=zip', '-o', str(arquivo), commit, '--', *CODIGO],
            cwd=PROJETO, check=True)
        with ZipFile(arquivo) as codigo:
            codigo.extractall(app)
        instalador = app / 'Instalar Leitor.ps1'
        original = instalador.read_text(encoding='utf-8-sig')
        portatil = "$python = Join-Path $PSScriptRoot 'python\\python.exe'"
        if portatil not in original:
            procurar = "$python = Join-Path $env:LOCALAPPDATA 'Python\\pythoncore-3.14-64\\python.exe'"
            if procurar not in original:
                raise ValueError('A configuração de Python no instalador do leitor mudou.')
            instalador.write_text(original.replace(procurar, portatil), encoding='utf-8-sig')
        run([str(app / 'python' / 'python.exe'), '-B', '-X', 'utf8', 'verificar_conferencia.py'],
            cwd=app, check=True)
        for nome in ('ESTADO_E_PROXIMOS_PASSOS.md', 'ler-grade.ps1', 'sondar_intersig_segundo_plano.py',
                     'Verificar Conferencia.cmd', 'verificar_conferencia.py'):
            (app / nome).unlink(missing_ok=True)
        hashes = mapa_sha256(app)
        (app / HASHES).write_text(json.dumps(hashes, sort_keys=True), encoding='utf-8')
        sizes = {nome: (app / nome).stat().st_size for nome in (*hashes, HASHES)}
        (app / MANIFESTO).write_text(json.dumps(sizes, sort_keys=True), encoding='utf-8')
        app.rename(pasta)


def commit_atual():
    return check_output(['git', 'rev-parse', 'HEAD'], cwd=PROJETO, text=True).strip()


def publicar(destino):
    commit = commit_atual()
    if not re.fullmatch('[0-9a-f]{40,64}', commit):
        raise ValueError('O Git não retornou um identificador válido para o commit.')
    versao = commit[:12]
    pasta = destino / 'versoes' / versao
    pasta.parent.mkdir(parents=True, exist_ok=True)
    if not pasta.exists():
        montar_versao(pasta, commit)
    if not (pasta / MANIFESTO).is_file() or not versao_completa(pasta):
        raise ValueError('A versão preparada está incompleta. A versão ativa foi preservada.')

    with TemporaryDirectory(dir=destino) as temp:
        temporaria = Path(temp)
        pacote = destino / 'pacotes' / f'{versao}.zip'
        pacote.parent.mkdir(exist_ok=True)
        try:
            validar_pacote(pacote, pasta)
        except (OSError, ValueError, BadZipFile, zlib.error, KeyError):
            gerado = make_archive(str(temporaria / versao), 'zip', root_dir=pasta)
            validar_pacote(gerado, pasta)
            os.replace(gerado, pacote)
        for nome in INSTALACAO_REMOTA:
            arquivo = temporaria / nome
            copyfile(pasta / nome, arquivo)
            os.replace(arquivo, destino / nome)

        atalho = temporaria / 'Abrir Conferencia Remoto.cmd'
        atalho.write_text(ATALHO, encoding='ascii')
        entrada = destino / atalho.name
        if not entrada.exists() or entrada.read_bytes() != atalho.read_bytes():
            os.replace(atalho, entrada)
        ponteiro = temporaria / 'atual.txt'
        ponteiro.write_text(versao + '\n', encoding='ascii')
        if commit_atual() != commit:
            raise ValueError('Há um commit mais recente. A versão ativa foi preservada.')
        os.replace(ponteiro, destino / ponteiro.name)
    print(f'Conferência de Compras publicado · {versao} · {destino}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destino', type=Path, default=PUBLICACAO)
    publicar(parser.parse_args().destino.resolve())
