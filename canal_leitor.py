"""Identidade do canal do Windows, compartilhada entre o app e o leitor."""
import ctypes as c
from ctypes import wintypes as w
import re

limite_solicitacao = 65536
limite_resposta = 4 * 1024 * 1024


def nome_canal(identifier):
    if not re.fullmatch('[0-9a-f]{32}', identifier):
        raise ValueError('Identificador inválido para o canal do leitor.')
    return '\\\\.\\pipe\\ConferenciaCompras-' + identifier


def pid_do_canal(connection, side):
    function = getattr(c.windll.kernel32, 'GetNamedPipe' + side + 'ProcessId')
    function.argtypes = (w.HANDLE, c.POINTER(w.ULONG))
    pid = w.ULONG()
    return pid.value if function(connection.fileno(), c.byref(pid)) else None
