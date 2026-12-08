"""Cliente comum do leitor instalado. O Windows controla o consentimento."""
import _winapi
import ctypes as c
from ctypes import wintypes as w
import json
from multiprocessing.connection import PipeConnection
import os
from pathlib import Path
import subprocess
from time import monotonic
from uuid import uuid4

from canal_leitor import limite_resposta, nome_canal, pid_do_canal


VERSAO_LEITOR = 10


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


def consulta_autorizada(request, cancel, on_progress=None):
    pasta, versao = leitor_instalado()
    if versao != VERSAO_LEITOR:
        raise ValueError(f'Leitor autorizado v{versao} instalado. Atualize para v{VERSAO_LEITOR} '
                         'para conferir as quantidades com dupla leitura do F7.')
    leitor = f'Leitor autorizado v{versao}'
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
            on_progress(f'Iniciando o leitor do Intersig · {leitor}…')
        handle = iniciar_leitor(identifier, pasta)
        deadline = monotonic() + 120
        aceitar_leitor(pipe, handle, cancel, deadline)
        channel = PipeConnection(pipe)
        pipe = None  # O canal passa a fechar o handle.
        with channel:
            if pid_do_canal(channel, 'Client') != kernel.GetProcessId(handle):
                raise ValueError('O Windows não confirmou a identidade do leitor iniciado.')
            if on_progress:
                on_progress(f'Buscando pedidos no Intersig · {leitor}…')
            channel.send_bytes(json.dumps(request, ensure_ascii=True).encode('ascii'))
            while monotonic() < deadline:
                if cancel and cancel.is_set():
                    raise ValueError('Consulta cancelada.')
                if channel.poll(.15):
                    response = json.loads(channel.recv_bytes(limite_resposta))
                    if 'error' in response:
                        raise ValueError(f"{response['error']} ({leitor})")
                    return {**response['source'], 'reader_notice': leitor}
            raise ValueError('Tempo limite atingido na consulta autorizada ao Intersig.')
    except (EOFError, BrokenPipeError) as error:
        raise ValueError('O leitor autorizado foi fechado durante a consulta.') from error
    finally:
        if pipe is not None:
            _winapi.CloseHandle(pipe)
        if handle:
            kernel.CloseHandle(handle)
