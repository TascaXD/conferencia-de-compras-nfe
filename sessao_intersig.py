"""Diagnóstico somente leitura da janela do Intersig no Windows."""
import ctypes as c
from ctypes import wintypes as w
from enum import Enum
import os
import re


class EstadoSessao(Enum):
    MINIMIZADO = 'O Intersig está minimizado. Restaure a janela. Ela pode ficar atrás do app.'
    LOGIN = 'O Intersig está na tela de login. Entre com seu usuário e tente novamente.'
    BLOQUEADO = 'Há uma janela adicional ou um aviso aberto no Intersig. Resolva-o e tente novamente.'
    SEPARACAO = ('A tela de separação do F7 está aberta no Intersig. Termine a operação ou volte à '
                 'lista de pedidos e clique em Continuar.')
    DESCONHECIDO = 'O Intersig está aberto, mas o app não reconheceu o menu nem a tela de login.'
    PRIVILEGIOS = ('O Intersig está aberto, mas o Windows bloqueou o controle da janela. '
                   'O Intersig está rodando como administrador e o leitor em modo normal.')
    PRONTO = ''


def classificar_janelas(janelas, tem_login):
    """Cada janela é (classe, minimizada, habilitada). O retorno descreve o estado observado."""
    menus = [janela for janela in janelas if janela[0] == 'TForm_Menu']
    if any(j[1] for j in menus):
        return EstadoSessao.MINIMIZADO
    if tem_login:
        return EstadoSessao.LOGIN
    if not menus and any(j[0] == 'TApplication' and j[1] for j in janelas):
        return EstadoSessao.MINIMIZADO
    if len(menus) != 1:
        return EstadoSessao.DESCONHECIDO
    if not menus[0][2] or any(j[0] not in ('TApplication', 'TForm_Menu') for j in janelas):
        return EstadoSessao.BLOQUEADO
    return EstadoSessao.PRONTO


def visualizacao_retomavel(janelas):
    """Identifica uma visualização de pedido isolada entre as janelas do Intersig."""
    extras = [(handle, kind, title) for handle, (kind, title) in janelas.items()
              if kind not in ('TApplication', 'TForm_Menu')]
    if len(extras) != 1:
        return None
    handle, kind, title = extras[0]
    if kind != 'TForm_Rel':
        return None
    match = re.fullmatch(
        r'(?:Pedido|Orçamento|Ordem de Compra)\s+N\.?[º°o]?\.?\s+([0-9]+)', title.strip(), re.I)
    return (handle, match[1]) if match else None


def janela_de_login(window, descendants, info, user32):
    """Reconhece janela de login por título ou por campo de senha, sem ler o campo."""
    window_class, title = info(window)
    label = (window_class + ' ' + title).casefold()
    if any(word in label for word in ('login', 'logon', 'autenticação')):
        return True
    for child in descendants(window):
        # O estilo do controle é suficiente. Nunca solicite texto de campos de senha.
        if user32.IsWindowVisible(child) and user32.GetWindowLongW(child, -16) & 0x20:
            buffer = c.create_unicode_buffer(100)
            user32.GetClassNameW(child, buffer, len(buffer))
            if buffer.value.casefold() in ('tedit', 'edit', 'tmaskedit', 'tdbedit'):
                return True
    return False


def nivel_integridade(pid):
    """Lê apenas o nível de integridade do token. Retorna None se indisponível."""
    kernel = c.windll.kernel32
    security = c.windll.advapi32
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    security.OpenProcessToken.argtypes = (w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
    security.GetTokenInformation.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD))
    security.GetSidSubAuthorityCount.argtypes = (c.c_void_p,)
    security.GetSidSubAuthorityCount.restype = c.POINTER(w.BYTE)
    security.GetSidSubAuthority.argtypes = (c.c_void_p, w.DWORD)
    security.GetSidSubAuthority.restype = c.POINTER(w.DWORD)

    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    token = w.HANDLE()
    try:
        if not security.OpenProcessToken(process, 0x0008, c.byref(token)):  # TOKEN_QUERY
            return None
        size = w.DWORD()
        token_integrity_level = 25
        security.GetTokenInformation(token, token_integrity_level, None, 0, c.byref(size))
        if not size.value:
            return None
        data = c.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, token_integrity_level, data, size, c.byref(size)):
            return None
        # TOKEN_MANDATORY_LABEL begins with SID_AND_ATTRIBUTES, whose first field is the SID pointer.
        sid = c.cast(data, c.POINTER(c.c_void_p))[0]
        count = security.GetSidSubAuthorityCount(sid).contents.value
        return security.GetSidSubAuthority(sid, count - 1).contents.value if count else None
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(process)


def integridade_da_sessao(pid):
    return nivel_integridade(pid), nivel_integridade(os.getpid())
