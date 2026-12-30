"""Importação de ordens de compra exportadas do Intersig."""
import json
import re
from decimal import Decimal


DESTINATION_BRANCHES = {
    '04912543000136': 'MATRIZ',
    '04912543000217': 'CORPORATIVO',
    '04912543000306': 'FILIAL SC',
}


def destination_branch(value):
    return DESTINATION_BRANCHES.get(cnpj(value))


def cnpj(value):
    text = re.sub(r'[./\s-]', '', str(value or ''))
    return text if re.fullmatch(r'[0-9]{14}', text) else ''


def gtin(value):
    value = str(value or '').strip()
    if not re.fullmatch(r'[0-9]{8}|[0-9]{12,14}', value) or not int(value):
        return ''
    weighted = sum(int(digit) * (3 if i % 2 == 0 else 1)
                   for i, digit in enumerate(reversed(value[:-1])))
    return value.zfill(14) if (weighted + int(value[-1])) % 10 == 0 else ''


def supplier_relationship(invoice_cnpj, order_cnpj):
    invoice_identity = cnpj(invoice_cnpj)
    order_identity = cnpj(order_cnpj)
    if not invoice_identity or not order_identity:
        return 'unrelated'
    if invoice_identity == order_identity:
        return 'exact'
    return 'related' if invoice_identity[:8] == order_identity[:8] else 'unrelated'


def confirmed_description_reference(item):
    code = item['code'].strip().upper()
    if len(code) >= 4 and code in re.findall(r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*', item['name'].upper()):
        return code
    return ''


def numeric_supplier_reference(item):
    code = str(item.get('code') or '').strip().upper()
    if not re.fullmatch(r'[0-9]{4,14}', code) or int(code) < 100:
        return ''
    name = str(item.get('name') or '').upper()
    for token in re.findall(r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*', name):
        if code in token and token != code:
            return ''
    return code


def voltage_ranges(description):
    ranges = []
    upper = description.upper()
    number = r'\d{1,3}(?:[.,]\d+)?'
    pattern = rf'(?<![\w.,])((?:{number}\s*[/–-]\s*)*{number})\s*(?:VOLTS?|V(?:AC|DC)?)\b'
    for values in re.findall(pattern, upper):
        for value in values.split('/'):
            numbers = [Decimal(n.replace(',', '.')) for n in re.findall(number, value)]
            ranges.append((min(numbers), max(numbers)))
    if re.search(r'\bBIV(?:OLT)?\b', upper):
        ranges.append((Decimal(100), Decimal(240)))
    return ranges


def conflicting_attributes(invoice_name, order_name):
    invoice_name, order_name = invoice_name.upper(), order_name.upper()
    differences = []
    invoice_volts, order_volts = voltage_ranges(invoice_name), voltage_ranges(order_name)
    if (invoice_volts and order_volts and not any(
            low <= other_high and other_low <= high
            for low, high in invoice_volts for other_low, other_high in order_volts)):
        differences.append('tensão')
    fiber_count = r'\b([0-9]+)\s*(?:FIBRAS?|F)\b'
    invoice_fibers = {int(count) for count in re.findall(fiber_count, invoice_name)}
    order_fibers = {int(count) for count in re.findall(fiber_count, order_name)}
    if invoice_fibers and order_fibers and invoice_fibers.isdisjoint(order_fibers):
        differences.append('número de fibras')
    return differences


def read_order(path):
    data = path.read_bytes()
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    try:
        content = data.decode(encoding)
    except UnicodeDecodeError:
        content = data.decode('cp1252')
    return parse_order_text(content, path.name)


def _cnpj_valido(digits):
    if len(digits) != 14 or not digits.isdigit() or len(set(digits)) == 1:
        return False
    for size, weights in ((12, (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)),
                          (13, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))):
        remainder = sum(int(d) * w for d, w in zip(digits[:size], weights)) % 11
        expected = '0' if remainder < 2 else str(11 - remainder)
        if digits[size] != expected:
            return False
    return True


def _parse_cnpj_candidate(raw):
    raw = raw.replace(',', '.')
    exact = cnpj(raw)
    if exact:
        return exact
    normalized = cnpj(raw.translate(str.maketrans('OoIlSs', '001155')))
    return normalized if _cnpj_valido(normalized) else ''


def supplier_cnpj_from_report(content):
    """Lê o CNPJ no bloco do fornecedor da ordem, com espaços produzidos pelo OCR."""
    supplier_start = re.search(r'(?:^|[ \t])(?:Cliente|Fornecedor)[ \t]*:', content, re.M | re.I)
    if supplier_start is None:
        return ''
    supplier = content[supplier_start.end():]
    after_supplier = re.search(r'(?:^|[ \t])(?:Telefones?|Vendedor|Produto)\b', supplier, re.M | re.I)
    if after_supplier:
        supplier = supplier[:after_supplier.start()]
    formatted = (
        r'[0-9OoIlSs]{2}[ \t]*[.,][ \t]*[0-9OoIlSs]{3}[ \t]*[.,][ \t]*[0-9OoIlSs]{3}'
        r'[ \t]*/[ \t]*[0-9OoIlSs]{4}[ \t]*-[ \t]*[0-9OoIlSs]{2}'
    )
    labels = re.findall(r'(?:^|[ \t])(?:CPF(?:[ \t]*/[ \t]*CNPJ)?|CNPJ)[ \t]*[:.;•·]*[ \t]*([^\r\n]*)',
                        supplier, re.M | re.I)
    if len(labels) == 1:
        value = re.match(rf'({formatted}|[0-9]{{14}})(?![0-9./-])', labels[0])
        if value:
            return _parse_cnpj_candidate(value[1])
    if labels or re.search(r'\b(?:CPF|CNPJ)\b', supplier, re.I):
        candidates = list(dict.fromkeys(
            parsed for raw in re.findall(rf'(?<![0-9./-])({formatted})(?![0-9./-])', supplier)
            if (parsed := _parse_cnpj_candidate(raw))
        ))
        if len(candidates) == 1:
            return candidates[0]
    return ''


def parse_order_text(content, origin):
    heading = re.search(r'ORDEM DE COMPRA\s+N[º°Oo.]?\.?\s*(\d+)', content, re.I)
    supplier = supplier_cnpj_from_report(content)
    if not heading or not supplier:
        raise ValueError(f'{origin} não contém número da ordem e CNPJ do fornecedor.')
    after_heading = content[heading.end():].splitlines()
    branch_line = next((line.strip() for line in after_heading[1:5] if line.strip()), '')
    branch = branch_line.rsplit('/', 1)[1].strip() if '/' in branch_line else ''
    section = re.search(r'^\s*Produto[ \t]+Qtde\..*?$([\s\S]*?)(?=^\s*Servi)', content, re.M | re.I)
    if not section:
        raise ValueError(f'{origin} não contém a grade de produtos reconhecida.')
    number = r'(?:\d{1,3}(?:\.\d{3})+|\d+),\d+'
    pattern = re.compile(rf'^\s*(\d+)\s+(\d+)\s*/\s*(.+?)\s+({number})\s+({number})\s+({number})\s+.*$')
    rows = []
    total = Decimal(0)
    printed_total = None
    for line in section[1].splitlines():
        if re.fullmatch(rf'\s*{number}\s*', line):
            printed_total = Decimal(line.strip().replace('.', '').replace(',', '.'))
            continue
        if not re.match(r'^\s*\d+\s+', line):
            continue
        match = pattern.fullmatch(line)
        if not match or int(match[1]) != len(rows) + 1:
            raise ValueError(f'{origin} tem uma linha de produto ilegível ou fora de sequência.')
        _, sku, name, qty, _, subtotal = match.groups()
        total += Decimal(subtotal.replace('.', '').replace(',', '.'))
        rows.append(dict(sku=sku, name=name.strip(), qty=Decimal(qty.replace('.', '').replace(',', '.')),
                         unit='', gtin=''))
    if printed_total is None or total != printed_total:
        raise ValueError(f'{origin} tem subtotal ausente ou divergente da soma dos itens.')
    if not rows:
        raise ValueError(f'{origin} não contém itens de pedido reconhecidos.')
    return dict(id=heading[1], branch=branch, items=rows, supplier_cnpj=supplier, origin=origin)


def import_orders(paths, invoice):
    orders = []
    branches = {}
    notes = []
    products = []
    checked = []
    complete = True
    verified_identity = None
    for path in paths:
        if path.suffix.lower() == '.txt':
            order = read_order(path)
            incoming = [order]
            identity = order['supplier_cnpj']
            notes.append(f"{path.name} · pedido {order['id']}. O TXT traz SKU e quantidade, mas não traz unidade nem GTIN.")
        elif path.suffix.lower() == '.json':
            source = json.loads(path.read_text(encoding='utf-8-sig'), parse_float=Decimal)
            key = source.get('invoice_key')
            if key and key != invoice['key']:
                raise ValueError(f'{path.name} pertence a outra NF-e.')
            if not key and source.get('kind') != 'order_export':
                raise ValueError(f'{path.name} precisa ter a chave da NF-e ou ser identificado como exportação avulsa.')
            identity = cnpj(source.get('supplier_cnpj'))
            incoming = source['orders']
            for branch_cnpj, branch in source.get('branches', {}).items():
                if branch_cnpj in branches and branches[branch_cnpj] != branch:
                    raise ValueError('As exportações divergem sobre a filial destinatária.')
                branches[branch_cnpj] = branch
            notes.extend(source.get('catalog_notes', []))
            products.extend(source.get('products', []))
            if source.get('invoice_key'):
                checked.extend(source.get('catalog_checked', []))
            complete = complete and source.get('complete') is True
        else:
            raise ValueError(f'{path.name} deve ser TXT de ordem de compra ou JSON de pedidos.')
        if not identity or identity != cnpj(invoice['cnpj']):
            raise ValueError(f'O CNPJ do fornecedor em {path.name} difere do CNPJ da NF-e.')
        verified_identity = identity
        orders.extend(incoming)
    if not orders:
        raise ValueError('Nenhum pedido foi incluído na seleção.')
    return dict(kind='selection', invoice_key=invoice['key'], supplier_cnpj=verified_identity,
                complete=complete, orders=orders, branches=branches, products=products,
                catalog_notes=notes, catalog_checked=checked)

