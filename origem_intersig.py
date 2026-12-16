"""Identifica onde o Vendas está aberto antes de iniciar o leitor."""
import ctypes as c
from ctypes import wintypes as w
import os
import re


REMOTE_APP = ('INTERSIG RemoteApp detectado. Para conferir esta NF-e, abra o Conferência de Compras '
              'na mesma sessão remota do Vendas. Se for usar o Vendas deste computador, '
              'feche o RemoteApp e clique em Continuar.')
REMOTE_DESKTOP = ('Há uma Área de Trabalho Remota aberta. Se o Vendas estiver nela, '
                  'abra o Conferência de Compras dentro dessa mesma sessão.')


def selecionar_vendas(janelas, listar_processos):
    if any(classe == 'RAIL_WINDOW' and 'INTERSIG' in titulo.upper()
           for classe, titulo in janelas):
        raise ValueError(REMOTE_APP)
    processos = listar_processos()
    if len(processos) == 1:
        return processos[0]
    if processos:
        raise ValueError('Há mais de uma sessão do Intersig. Deixe apenas a sessão da conferência aberta.')
    if any(classe == 'TscShellContainerClass' for classe, _ in janelas):
        raise ValueError(REMOTE_DESKTOP)
    raise ValueError('O Intersig está fechado nesta sessão do Windows. Abra-o, faça login e tente novamente.')


def janelas_da_sessao():
    user32 = c.windll.user32
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user32.EnumWindows.argtypes = (callback, w.LPARAM)
    user32.IsWindowVisible.argtypes = (w.HWND,)
    user32.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user32.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    janelas = []

    @callback
    def visitar(handle, _):
        classe = c.create_unicode_buffer(64)
        user32.GetClassNameW(handle, classe, len(classe))
        if classe.value in ('RAIL_WINDOW', 'TscShellContainerClass') and user32.IsWindowVisible(handle):
            titulo = c.create_unicode_buffer(256)
            user32.GetWindowTextW(handle, titulo, len(titulo))
            janelas.append((classe.value, titulo.value))
        return True

    if not user32.EnumWindows(visitar, 0):
        raise ValueError('O Windows não conseguiu verificar as janelas do Intersig.')
    return janelas


class ProcessoWTS(c.Structure):
    _fields_ = [('sessao', w.DWORD), ('pid', w.DWORD), ('nome', w.LPWSTR), ('sid', c.c_void_p)]


def pids_por_janela_intersig(sessao_atual):
    user32 = c.windll.user32
    kernel = c.windll.kernel32
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user32.EnumWindows.argtypes = (callback, w.LPARAM)
    user32.IsWindowVisible.argtypes = (w.HWND,)
    user32.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user32.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user32.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
    kernel.ProcessIdToSessionId.argtypes = (w.DWORD, c.POINTER(w.DWORD))
    pids = []

    @callback
    def visitar(handle, _):
        classe = c.create_unicode_buffer(64)
        user32.GetClassNameW(handle, classe, len(classe))
        if classe.value not in ('TForm_Menu', 'TApplication'):
            return True
        if classe.value == 'TForm_Menu' and not user32.IsWindowVisible(handle):
            return True
        titulo = c.create_unicode_buffer(256)
        user32.GetWindowTextW(handle, titulo, len(titulo))
        if 'INTERSIG' not in titulo.value.upper():
            return True
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(handle, c.byref(pid))
        sessao_janela = w.DWORD()
        if pid.value and kernel.ProcessIdToSessionId(pid.value, c.byref(sessao_janela)):
            if sessao_janela.value == sessao_atual and pid.value not in pids:
                pids.append(pid.value)
        return True

    user32.EnumWindows(visitar, 0)
    return pids


def processos_vendas_na_sessao():
    kernel = c.windll.kernel32
    wts = c.windll.wtsapi32
    kernel.ProcessIdToSessionId.argtypes = (w.DWORD, c.POINTER(w.DWORD))
    wts.WTSEnumerateProcessesW.argtypes = (w.HANDLE, w.DWORD, w.DWORD,
                                           c.POINTER(c.POINTER(ProcessoWTS)), c.POINTER(w.DWORD))
    wts.WTSFreeMemory.argtypes = (c.c_void_p,)
    wts.WTSFreeMemory.restype = None
    sessao = w.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), c.byref(sessao)):
        raise ValueError('O Windows não conseguiu identificar a sessão do Conferência de Compras.')
    processos = c.POINTER(ProcessoWTS)()
    total = w.DWORD()
    if not wts.WTSEnumerateProcessesW(None, 0, 1, c.byref(processos), c.byref(total)):
        raise ValueError('O Windows não conseguiu verificar se o Vendas está aberto nesta sessão.')
    try:
        encontrados = [p.pid for p in processos[:total.value] if p.sessao == sessao.value
                       and p.nome and p.nome.casefold() == 'vendas.exe']
    finally:
        wts.WTSFreeMemory(processos)
    return encontrados or pids_por_janela_intersig(sessao.value)


def identificar_vendas():
    return selecionar_vendas(janelas_da_sessao(), processos_vendas_na_sessao)
