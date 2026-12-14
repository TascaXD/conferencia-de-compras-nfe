"""Evidências de identidade usadas pelo leitor e pelo conferidor."""
from decimal import Decimal
import re
import unicodedata

from importar_pedidos import voltage_ranges


MODEL_TOKEN = r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*'
SPECIFICATION_TOKEN = re.compile(r'[0-9]+(?:[.,][0-9]+)?(?:V(?:AC|DC)?|W|A|MA|MAH|MM|CM|GB|TB|HZ|KHZ|MHZ|GHZ)')


def model_tokens(text):
    return {token for token in re.findall(MODEL_TOKEN, text.upper())
            if len(token) >= 5 and any(char.isalpha() for char in token)
            and sum(char.isdigit() for char in token) >= 2
            and not SPECIFICATION_TOKEN.fullmatch(token)
            and not re.fullmatch(r'(?:USB|DDR|HDMI|PCI|IP|CAT|SATA)[0-9.]+', token)}


COMPATIBILITY = re.compile(
    r'\b(?:COMPATIVEL(?:\s+COM)?|COMPATIBLE\s+WITH|PARA|APLICACAO|REPOSICAO|'
    r'DESTINAD[OA]\s+A|USO\s+EM|FOR)\b|\bP\s*/\s*')
PRODUCT_TYPE = re.compile(
    r'\b(IMPRESSORA|NOTEBOOK|TABLET|CELULAR|SMARTPHONE|MONITOR|ROTEADOR|EQUIPAMENTO|'
    r'TONER|CARTUCHO|FONTE|BATERIA|PELICULA|CAPA|SUPORTE|PECA|CABO|ADAPTADOR|TECLADO|CARREGADOR|MOUSE|DISPLAY)\b')
VARIANT_SUFFIX = r'PRO|PLUS|MAX|MINI|LITE|ULTRA|SE|GT|V\d{1,3}|REV\d{1,3}'
ACCESSORIES = {'TONER', 'CARTUCHO', 'FONTE', 'BATERIA', 'PELICULA', 'CAPA', 'SUPORTE', 'PECA', 'ADAPTADOR', 'CABO', 'TECLADO', 'CARREGADOR', 'MOUSE', 'DISPLAY'}


def without_compatibility(name):
    name = unicodedata.normalize('NFKD', name.upper()).encode('ascii', 'ignore').decode()
    return COMPATIBILITY.split(name, maxsplit=1)[0]


def own_model_tokens(name):
    # Uma referência final precedida por hífen pode identificar o próprio acessório.
    subject = without_compatibility(name)
    ending = re.search(rf'\s+-\s*({MODEL_TOKEN})\s*$', name.upper())
    subject = re.sub(rf'({MODEL_TOKEN})\s+({VARIANT_SUFFIX})\b',
                     lambda match: '-'.join(match.groups()) if model_tokens(match[1]) else match[0], subject)
    return model_tokens(subject) | (model_tokens(ending[1]) if ending else set())


def declared_product_models(row):
    reference = str(row.get('reference') or '').strip().upper()
    name = row['name'].upper()
    declared = re.findall(rf'\b(?:MODELO|REF(?:ERENCIA)?\.?)\s*:?\s+({MODEL_TOKEN})', without_compatibility(name))
    ending = re.search(rf'\s+-\s*({MODEL_TOKEN})\s*$', name)
    if ending:
        declared.append(ending[1])
    if reference in model_tokens(reference):
        declared.append(reference)
    return model_tokens(' '.join(declared))


def suffix_difference(first, second):
    shorter, longer = sorted((first, second), key=len)
    if not longer.startswith(shorter):
        return ''
    ending = longer[len(shorter):]
    suffix = r'(?:[A-Z]{1,8}|(?:V|REV)\d{1,3})'
    if re.fullmatch(rf'[-._/]{suffix}', ending) or (
            shorter[-1].isdigit() and re.fullmatch(suffix, ending)):
        return ending.lstrip('-._/')
    return ''


def invoice_models(item):
    return own_model_tokens(item['name']) or model_tokens(item['code'])


def variant_base(model):
    return re.sub(rf'(?<=\d)[-._/]?(?:{VARIANT_SUFFIX})$', '', model)


def explicit_model_difference(fiscal, ordered):
    if fiscal == ordered:
        return False
    if variant_base(fiscal) == variant_base(ordered):
        return True
    # Detecta mudança de numeração na mesma família sem equiparar cProd ao modelo.
    return re.sub(r'\d+', '#', fiscal) == re.sub(r'\d+', '#', ordered)


def model_differences(item, row):
    fiscal_description = own_model_tokens(item['name'])
    order_description = own_model_tokens(row['name'])
    fiscal_ids = fiscal_description or model_tokens(item['code'])
    order_ids = order_description or declared_product_models(row)
    differences = []
    for fiscal in sorted(fiscal_ids):
        for ordered in sorted(order_ids):
            if fiscal in order_ids and ordered in fiscal_ids:
                continue
            suffix = suffix_difference(fiscal, ordered)
            if suffix or (fiscal_description and (order_description or declared_product_models(row))
                          and explicit_model_difference(fiscal, ordered)):
                differences.append((fiscal, ordered, suffix))
    return differences


def model_warnings(item, row):
    warnings = []
    for fiscal, ordered, suffix in model_differences(item, row):
        detail = f' · sem {suffix} no {"pedido" if len(fiscal) > len(ordered) else "XML"}' if suffix else ''
        warnings.append(('note', f'Conferir modelo · SKU {row["sku"]} · NF-e {fiscal}'
                                 f' · pedido {ordered}{detail}.'))
    return warnings


def capacities(name):
    matches = list(re.finditer(r'(\d+(?:[.,]\d+)?)\s*(GB|TB)\b', name))
    roles = {'RAM': 'RAM', 'DDR': 'RAM', 'SSD': 'armazenamento', 'HD': 'armazenamento',
             'HDD': 'armazenamento', 'UFS': 'armazenamento', 'EMMC': 'armazenamento'}
    markers = r'RAM|DDR\d*|SSD|HDD?|UFS|EMMC'
    totals = {}
    before = 0
    for index, match in enumerate(matches):
        after = matches[index + 1].start() if index + 1 < len(matches) else len(name)
        prefix = re.search(rf'\b({markers})\s*:?\s*$', name[before:match.start()])
        suffix = re.match(rf'\s*(?:DE\s+)?({markers})\b', name[match.end():after])
        marker = prefix or suffix
        if suffix and not prefix:
            before = match.end() + suffix.end()
        else:
            before = match.end()
        role = roles[re.sub(r'\d+$', '', marker[1])] if marker else ''
        value = Decimal(match[1].replace(',', '.')) * (1000 if match[2] == 'TB' else 1)
        totals.setdefault(role, set()).add(value)
    return totals


def specification_conflicts(fiscal, ordered):
    # Usa a especificação que acompanha o produto, quando presente. Caso contrário,
    # lê a descrição completa, pois o ERP pode posicionar os dados depois de PARA.
    def spec_for(name, extract):
        return extract(without_compatibility(name)) or extract(name.upper())

    differences = []
    for label, extract, compatible in (
            ('tensão', voltage_ranges, lambda a, b: any(
                low <= other_high and other_low <= high for low, high in a for other_low, other_high in b)),
            ('número de fibras', lambda name: set(re.findall(r'\b(\d+)\s*F(?:IBRAS?)?\b', name)),
             lambda a, b: not a.isdisjoint(b)),
            ('potência', lambda name: {Decimal(value.replace(',', '.')) * (1000 if unit == 'KW' else 1)
                                      for value, unit in re.findall(r'(\d+(?:[.,]\d+)?)\s*(KW|W)\b', name)},
             lambda a, b: a == b)):
        first, second = (spec_for(name, extract) for name in (fiscal, ordered))
        if first and second and not compatible(first, second):
            differences.append(label)
    first, second = (spec_for(name, capacities) for name in (fiscal, ordered))
    if first and second:
        known = first.keys() & second.keys() - {''}
        comparable = {role for role in known if first[role] != second[role]}
        values = [set().union(*groups.values()) for groups in (first, second)]
        if comparable or ('' in (first.keys() | second.keys()) and values[0] != values[1]):
            differences.append('capacidade' + (f' de {", ".join(sorted(comparable))}' if comparable else ''))
    return differences


def product_conflicts(item, row, same_barcode=False, validated_model='', supplier_code=False):
    fiscal, ordered = (without_compatibility(record['name']) for record in (item, row))
    fiscal_type, order_type = (PRODUCT_TYPE.search(name) for name in (fiscal, ordered))
    if fiscal_type and order_type and fiscal_type[1] != order_type[1]:
        types = {fiscal_type[1], order_type[1]}
        synonyms = ({'FONTE', 'ADAPTADOR'}, {'CABO', 'ADAPTADOR'}, {'FONTE', 'CARREGADOR'})
        if types & ACCESSORIES and types not in synonyms:
            return ['produto e acessório de tipos diferentes']
    if not (same_barcode or supplier_code or validated_model):
        fiscal_models, ordered_models = own_model_tokens(item['name']), own_model_tokens(row['name'])
        fiscal_targets = model_tokens(item['name']) - model_tokens(fiscal)
        order_targets = model_tokens(row['name']) - model_tokens(ordered)
        reference = str(row.get('reference') or '').strip().upper()
        if not fiscal_models & ordered_models and reference and reference in (fiscal_targets | order_targets):
            return ['modelo citado por compatibilidade']
    differences = specification_conflicts(item['name'], row['name'])
    for fiscal_model, ordered_model, _ in model_differences(item, row):
        if not (validated_model and ordered_model == validated_model
                and fiscal_model == item['code'].strip().upper()):
            differences.append('modelo')
            break
    return differences
