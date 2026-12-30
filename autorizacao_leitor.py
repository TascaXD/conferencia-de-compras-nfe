"""Cliente comum do leitor instalado. O Windows controla o consentimento."""
import _winapi
import ctypes as c
from ctypes import wintypes as w
import json
from multiprocessing.connection import PipeConnection
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import monotonic
from uuid import uuid4

from canal_leitor import limite_resposta, nome_canal, pid_do_canal


VERSAO_LEITOR = 52


class ExecucaoElevada(c.Structure):
    _fields_ = [
        ('cbSize', w.DWORD), ('fMask', w.DWORD), ('hwnd', w.HWND),
        ('lpVerb', w.LPCWSTR), ('lpFile', w.LPCWSTR), ('lpParameters', w.LPCWSTR),
        ('lpDirectory', w.LPCWSTR), ('nShow', c.c_int), ('hInstApp', w.HINSTANCE),
        ('lpIDList', c.c_void_p), ('lpClass', w.LPCWSTR), ('hkeyClass', w.HKEY),
        ('dwHotKey', w.DWORD), ('hIcon', w.HANDLE), ('hProcess', w.HANDLE),
    ]


def leitor_instalado():
    folder = c.create_unicode_buffer(260)
    if c.windll.shell32.SHGetFolderPathW(None, 0x0026, None, 0, folder):
        raise ValueError('O Windows não localizou a pasta Arquivos de Programas.')
    base = Path(folder.value)
    for versao in range(VERSAO_LEITOR, 6, -1):
        pasta = base / f'ConferenciaComprasLeitor-v{versao}'
        if (pasta / 'pythonw.exe').is_file():
            return pasta, versao
    raise ValueError('O leitor autorizado do Intersig ainda precisa ser instalado neste computador.')


def iniciar_leitor(canal, pasta):
    executavel = pasta / 'pythonw.exe'
    if not executavel.is_file():
        raise ValueError('O leitor autorizado do Intersig ainda precisa ser instalado neste computador.')

    executar = c.WinDLL('shell32', use_last_error=True).ShellExecuteExW
    executar.argtypes = (c.POINTER(ExecucaoElevada),)
    executar.restype = w.BOOL
    chamada = ExecucaoElevada(cbSize=c.sizeof(ExecucaoElevada), fMask=0x00000140,
                             lpVerb='runas', lpFile=str(executavel), lpDirectory=str(pasta),
                             lpParameters=subprocess.list2cmdline(['-I', '-B', '-S', '-m',
                                          'leitor_autorizado', canal, str(os.getpid())]), nShow=0)
    if not executar(c.byref(chamada)):
        if c.get_last_error() == 1223:
            raise ValueError('A autorização do Windows foi cancelada. Clique em Continuar para tentar novamente.')
        raise ValueError(f'O Windows não iniciou o leitor autorizado (erro {c.get_last_error()}).')
    return chamada.hProcess


def aceitar_leitor(pipe, process, cancel, deadline):
    pending = _winapi.ConnectNamedPipe(pipe, overlapped=True)
    try:
        while monotonic() < deadline:
            if cancel and cancel.is_set():
                raise ValueError('Consulta cancelada.')
            ready = _winapi.WaitForMultipleObjects([pending.event, process], False, 150)
            if ready == _winapi.WAIT_OBJECT_0:
                _, error = pending.GetOverlappedResult(False)
                if error:
                    raise ValueError(f'O Windows não conectou o leitor autorizado (erro {error}).')
                return
            if ready == _winapi.WAIT_OBJECT_0 + 1:
                raise ValueError('O leitor autorizado encerrou antes de iniciar a consulta.')
        raise ValueError('O leitor autorizado não iniciou dentro do prazo.')
    finally:
        pending.cancel()
        pending.GetOverlappedResult(True)


def instalar_leitor_automatico(acao='Instalando', cancel=None, on_progress=None):
    instalador = Path(__file__).resolve().with_name('Instalar Leitor.ps1')
    if not instalador.is_file():
        raise ValueError('O instalador do leitor do Intersig não foi encontrado na pasta do aplicativo.')
    if on_progress:
        on_progress(f'{acao} o leitor do Intersig… 5% · Iniciando instalador…')
    powershell = (Path(os.environ.get('SystemRoot', r'C:\Windows'))
                  / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe')
    with tempfile.TemporaryDirectory() as directory:
        log_path = Path(directory) / 'instalacao.log'
        with log_path.open('wb') as log_file, subprocess.Popen(
            [str(powershell), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(instalador)],
            stdout=log_file, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        ) as worker:
            started = monotonic()
            last_pct = 5
            last_stage = 'Iniciando instalador…'
            last_tick = 0
            deadline = started + 120
            while True:
                try:
                    worker.wait(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    stopped = cancel is not None and cancel.is_set()
                    if stopped or monotonic() >= deadline:
                        worker.kill()
                        worker.wait()
                        raise ValueError(
                            'Consulta cancelada.' if stopped else
                            'Tempo limite atingido ao instalar o leitor do Intersig. '
                            'Clique em Continuar para tentar novamente.'
                        )
                    if on_progress:
                        try:
                            text = log_path.read_text(encoding='utf-8', errors='replace')
                        except OSError:
                            text = ''
                        matches = re.findall(r'^PROGRESSO:(\d+):(.+)$', text, flags=re.M)
                        if matches:
                            last_pct = min(100, int(matches[-1][0]))
                            last_stage = matches[-1][1].strip()
                        elapsed = int(monotonic() - started)
                        if matches or elapsed > last_tick:
                            last_tick = elapsed
                            suffix = f' ({elapsed}s)' if elapsed >= 2 and last_pct >= 80 else ''
                            on_progress(f'{acao} o leitor do Intersig… {last_pct}% · {last_stage}{suffix}')
        if worker.returncode != 0:
            raw = log_path.read_bytes()
            try:
                output = raw.decode('utf-8')
            except UnicodeDecodeError:
                output = raw.decode('cp1252', errors='replace')
            lower = output.lower()
            if ('cancelada pelo usuário' in lower or 'cancelada pelo usuario' in lower
                    or 'canceled by the user' in lower or '1223' in lower):
                raise ValueError('A autorização do Windows para instalar o leitor foi cancelada. '
                                 'Clique em Continuar para tentar novamente.')
            lines = [line.strip() for line in output.splitlines() if line.strip()]
            detail = (lines[-1][:200] + ' ') if lines else ''
            raise ValueError(f'Não foi possível instalar o leitor do Intersig automaticamente. '
                             f'{detail}Clique em Continuar para tentar novamente.')


def garantir_leitor_instalado(cancel=None, on_progress=None):
    try:
        pasta, versao = leitor_instalado()
    except ValueError as error:
        if 'Arquivos de Programas' in str(error):
            raise
        acao = 'Instalando'
    else:
        if versao == VERSAO_LEITOR:
            return pasta, versao
        acao = 'Atualizando'

    instalar_leitor_automatico(acao, cancel, on_progress)
    pasta, versao = leitor_instalado()
    if versao != VERSAO_LEITOR:
        raise ValueError('Não foi possível atualizar o leitor do Intersig automaticamente. '
                         'Execute Instalar Leitor.ps1 e clique em Continuar.')
    return pasta, versao


def consulta_autorizada(request, cancel, on_progress=None):
    pasta, _ = garantir_leitor_instalado(cancel, on_progress)
    identifier = uuid4().hex
    kernel = c.windll.kernel32
    kernel.GetProcessId.argtypes = (w.HANDLE,)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    pipe = _winapi.CreateNamedPipe(
        nome_canal(identifier),
        _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE,
        _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | _winapi.PIPE_WAIT | 0x08,  # apenas local
        1, 8192, 8192, 0, _winapi.NULL)
    handle = None
    try:
        if on_progress:
            on_progress('Iniciando consulta no Intersig…')
        handle = iniciar_leitor(identifier, pasta)
        deadline = monotonic() + 120
        aceitar_leitor(pipe, handle, cancel, deadline)
        channel = PipeConnection(pipe)
        pipe = None  # O canal passa a fechar o handle.
        with channel:
            if pid_do_canal(channel, 'Client') != kernel.GetProcessId(handle):
                raise ValueError('O Windows não confirmou a identidade do leitor iniciado.')
            if on_progress:
                on_progress('Buscando pedidos no Intersig…')
            channel.send_bytes(json.dumps(request, ensure_ascii=True).encode('ascii'))
            while monotonic() < deadline:
                if cancel and cancel.is_set():
                    raise ValueError('Consulta cancelada.')
                if channel.poll(.15):
                    response = json.loads(channel.recv_bytes(limite_resposta))
                    if 'error' in response:
                        raise ValueError(response['error'])
                    return response['source']
            raise ValueError('Tempo limite atingido na consulta autorizada ao Intersig.')
    except (EOFError, BrokenPipeError) as error:
        raise ValueError('O leitor autorizado foi fechado durante a consulta.') from error
    finally:
        if pipe is not None:
            _winapi.CloseHandle(pipe)
        if handle:
            kernel.CloseHandle(handle)
