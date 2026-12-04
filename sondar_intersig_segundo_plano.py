"""Sonda de leitura do Intersig em segundo plano. Não navega nem altera o ERP."""
import argparse
import csv
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import threading

import consultar_intersig as windows
from conferencia import read_invoice


def find_vendas():
    tasklist = subprocess.run(
        ['tasklist.exe', '/FI', 'IMAGENAME eq VENDAS.exe', '/FO', 'CSV', '/NH'],
        stdout=subprocess.PIPE, text=True, errors='replace', check=True, timeout=5,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    matches = [int(row[1]) for row in csv.reader(tasklist.stdout.splitlines())
               if len(row) > 1 and row[0].casefold() == 'vendas.exe' and row[1].isdigit()]
    if len(matches) != 1:
        raise ValueError('A sonda precisa de exatamente uma sessão do Vendas aberta.')
    return matches[0]


def candidate_rows(rows, supplier):
    # Names returned by OCR only locate candidates. They do not prove the CNPJ.
    key = windows.clean(supplier)
    if not key:
        raise ValueError('NF-e sem razão social do emitente.')
    words = key.split()
    probe = ' '.join(words[:2]) if len(words) >= 2 else words[0]
    return [row for row in rows if re.search(r'\b'+re.escape(probe)+r'\b', windows.clean(' '.join(row)))]


def inspect_grid(vendas, supplier, get_foreground=None, capture_rows=None, timeout=15):
    def capture_purchase_rows():
        windows.PROCESS = vendas
        forms = set(windows.forms('TForm_ORCA_PED_COMPRA'))
        if len(forms) != 1:
            raise ValueError('Deixe Compra → Orçamentos/Pedidos aberta no Intersig. A sonda só lê a tela já aberta.')
        grids = windows.children(forms.pop(), 'TDBGrid')
        if len(grids) != 1:
            raise ValueError('Não foi possível identificar uma única grade de compras.')
        image = windows.capture(grids[0])
        return windows.lines(windows.words(image))

    get_foreground = get_foreground or windows.u.GetForegroundWindow
    capture_rows = capture_rows or capture_purchase_rows
    start = get_foreground()
    if not start or windows.pid(start) == vendas:
        raise ValueError('Deixe outro aplicativo em primeiro plano para testar a leitura em segundo plano.')
    outcome = Queue(1)

    def work():
        try:
            outcome.put((capture_rows(), None))
        except Exception as error:
            outcome.put((None, error))

    from time import monotonic
    deadline = monotonic() + timeout
    threading.Thread(target=work, daemon=True).start()
    while True:
        current = get_foreground()
        if current != start:
            raise ValueError('A janela em primeiro plano mudou. Resultado descartado para o teste de foco.')
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ValueError('A leitura não terminou dentro do prazo.')
        try:
            rows, error = outcome.get(timeout=min(.025, remaining))
        except Empty:
            continue
        if get_foreground() != start:
            raise ValueError('A janela em primeiro plano mudou. Resultado descartado para o teste de foco.')
        if error:
            raise error
        if not any(rows):
            raise ValueError('A captura não retornou texto legível.')
        return candidate_rows(rows, supplier)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xml', type=Path)
    args = parser.parse_args()
    try:
        invoice = read_invoice(args.xml)
        rows = inspect_grid(find_vendas(), invoice['supplier'])
    except (ValueError, OSError, subprocess.SubprocessError, windows.ConsultaIncompleta) as error:
        parser.exit(1, f'Sonda inconclusiva: {error}\n')
    if not rows:
        parser.exit(1, 'Sonda inconclusiva: fornecedor não localizado na área visível da grade.\n')
    print(f'Leitura de grade isolada: {len(rows)} linha(s) candidata(s).')
    print('O foco amostrado permaneceu na janela inicial. CNPJ, itens e total da grade ainda precisam de verificação.')


if __name__ == '__main__':
    main()

