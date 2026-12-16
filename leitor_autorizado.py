"""Entrada protegida do leitor. Recebe apenas os campos fiscais da busca."""
import ctypes as c
from ctypes import wintypes as w
import json
from multiprocessing.connection import Client
import os
from pathlib import Path
import re
import sys
import threading

from canal_leitor import limite_resposta, limite_solicitacao, nome_canal, pid_do_canal
import consultar_intersig as reader


CAMINHO_VENDAS = Path(r'C:/Intersig/VENDAS.exe')


def tem_janela_intersig(pid):
    user32 = c.windll.user32
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user32.EnumWindows.argtypes = (callback, w.LPARAM)
    user32.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user32.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user32.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
    encontrada = False

    @callback
    def visitar(handle, _):
        nonlocal encontrada
        janela_pid = w.DWORD()
        user32.GetWindowThreadProcessId(handle, c.byref(janela_pid))
        if janela_pid.value != pid:
            return True
        classe = c.create_unicode_buffer(64)
        user32.GetClassNameW(handle, classe, len(classe))
        if classe.value not in ('TForm_Menu', 'TApplication'):
            return True
        titulo = c.create_unicode_buffer(256)
        user32.GetWindowTextW(handle, titulo, len(titulo))
        if 'INTERSIG' in titulo.value.upper():
            encontrada = True
            return False
        return True

    user32.EnumWindows(visitar, 0)
    return encontrada


def diagnosticar_vendas(pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        return 'O identificador do processo do Intersig na solicitação é inválido.'
    kernel = c.windll.kernel32
    kernel.ProcessIdToSessionId.argtypes = (w.DWORD, c.POINTER(w.DWORD))
    current, target = w.DWORD(), w.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), c.byref(current)) or not kernel.ProcessIdToSessionId(pid, c.byref(target)):
        return 'Não foi possível confirmar a sessão do Windows do processo do Intersig.'
    if current.value != target.value:
        return (f'O processo do Intersig está na sessão {target.value} do Windows, '
                f'diferente da sessão {current.value} do leitor.')
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    kernel.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
    process = kernel.OpenProcess(0x1000, False, pid)
    if not process:
        return 'Não foi possível abrir o processo do Intersig para confirmar o executável.'
    try:
        path = c.create_unicode_buffer(1024)
        size = w.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(process, 0, path, c.byref(size)):
            return 'Não foi possível consultar o caminho do executável do Intersig.'
        encontrado = Path(path.value)
        if encontrado.name.casefold() != 'vendas.exe' and not tem_janela_intersig(pid):
            return (f'O executável encontrado ({encontrado}) não corresponde ao INTERSIG Vendas '
                    'nesta sessão do Windows.')
        if encontrado != CAMINHO_VENDAS:
            try:
                from diagnostico import registrar_evento
                registrar_evento('leitor_executavel', nivel='INFO', motivo=f'Executável detectado: {encontrado}')
            except Exception:
                pass
        return ''
    finally:
        kernel.CloseHandle(process)


def confirmar_vendas(pid):
    return diagnosticar_vendas(pid) == ''


def consulta(request):
    pid = request['pid']
    invoice = request['invoice']
    erro_vendas = diagnosticar_vendas(pid)
    if erro_vendas:
        raise ValueError(erro_vendas)
    fantasy = invoice.get('fantasy', '')
    if (not re.fullmatch('[0-9]{14}', invoice['cnpj'])
            or not re.fullmatch('[0-9]{44}', invoice['key'])
            or not 0 < len(invoice['supplier']) <= 120
            or not isinstance(fantasy, str)
            or len(fantasy) > 120):
        raise ValueError('Os dados da NF-e na solicitação (CNPJ, chave ou fornecedor) são inválidos.')
    reader.PROCESS = pid
    return reader.query_invoice(invoice)


def main(identifier, parent_pid):
    with Client(nome_canal(identifier), family='AF_PIPE') as connection:
        if pid_do_canal(connection, 'Server') != parent_pid:
            return
        try:
            request = json.loads(connection.recv_bytes(limite_solicitacao))
        except (OSError, ValueError, EOFError):
            return

        def monitorar():
            # A consulta só existe enquanto o app mantém o canal aberto.
            try:
                connection.recv_bytes(1)
            except (OSError, EOFError):
                pass
            os._exit(0)

        threading.Thread(target=monitorar, daemon=True).start()
        try:
            response = {'source': consulta(request)}
        except Exception as error:
            response = {'error': str(error) or type(error).__name__}
        data = json.dumps(response, ensure_ascii=True, default=str).encode('ascii')
        if len(data) > limite_resposta:
            data = b'{"error":"A resposta do Intersig excedeu o limite do leitor."}'
        connection.send_bytes(data)


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]))
