"""Evidências de identidade usadas pelo leitor e pelo conferidor."""
from decimal import Decimal
import re
import unicodedata

from importar_pedidos import voltage_ranges


MODEL_TOKEN = r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*'
SPECIFICATION_TOKEN = re.compile(
    r'(?:IR\d+M|\d{3,4}P|\d{3,5}K|\d+LM|'
    r'[0-9]+(?:[.,][0-9]+)?(?:V(?:AC|DC)?|K?VA|K?W|A|MA|MAH|MM|CM|[KMGT]?B(?:PS|/S)?|[KMG]?HZ))'
)
HOMOGLYPH_TABLE = str.maketrans({'O': '0', 'I': '1'})


def homoglyph_model_key(model):
    token = (model or '').strip().upper()
    if len(token) < 8:
        return ''
    return token.translate(HOMOGLYPH_TABLE)


def is_strict_homoglyph_match(first, second):
    a = (first or '').strip().upper()
    b = (second or '').strip().upper()
    if not a or not b or a == b or len(a) != len(b) or len(a) < 8:
        return False
    return a.translate(HOMOGLYPH_TABLE) == b.translate(HOMOGLYPH_TABLE)


PACK_UNITS = {'CX': 'CX', 'CAIXA': 'CX', 'PCT': 'PCT', 'PACOTE': 'PCT', 'KIT': 'KIT'}
COUNT_UNIT = r'(?:UN(?:D|ID(?:ADES?)?)?|PCS?|PÇS?|FLS?|FOLHAS?|PEÇAS?)'
PACK_PREFIX = r'(?:CX|CAIXA|PCT|PACOTE|KIT)'
PACK_SEPARATOR = r'(?:/|-|C\s*/|(?:COM|DE)\s+)'
PACK_TOKEN = re.compile(
    rf'(?:(?:{PACK_PREFIX}\.?{PACK_SEPARATOR}|(?:UN|UND|C)/)\d+{COUNT_UNIT}?|\d+{COUNT_UNIT})')
PACK_FACTOR = re.compile(
    rf'(?<![\w/])(?:(?:{PACK_PREFIX}\.?\s*{PACK_SEPARATOR}|C\s*/)\s*'
    rf'([1-9]\d*)\s*{COUNT_UNIT}?|([1-9]\d*)\s*{COUNT_UNIT})\b', re.I)
PACK_HINT = re.compile(rf'\b{PACK_PREFIX}\.?\s*{PACK_SEPARATOR}', re.I)


def incomplete_pack(name):
    return any(not PACK_FACTOR.match(name, hint.start()) for hint in PACK_HINT.finditer(name))


def pack_sizes(name):
    return {int(explicit or count) for explicit, count in PACK_FACTOR.findall(name)}


def pack_unit(unit):
    return PACK_UNITS.get((unit or '').strip().upper().rstrip('.'))


def model_tokens(text):
    return {token for token in re.findall(MODEL_TOKEN, text.upper())
            if len(token) >= 5 and any(char.isalpha() for char in token)
            and sum(char.isdigit() for char in token) >= 2
            and not PACK_TOKEN.fullmatch(token) and not SPECIFICATION_TOKEN.fullmatch(token)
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
    def canonical(model):
        return re.sub(rf'(?<=\d)[-._/]?({VARIANT_SUFFIX})$', r'-\1', model)

    if canonical(fiscal) == canonical(ordered):
        return False
    if variant_base(fiscal) == variant_base(ordered):
        return True
    # Detecta mudança de numeração na mesma família sem equiparar cProd ao modelo.
    if re.sub(r'\d+', '#', variant_base(fiscal)) == re.sub(r'\d+', '#', variant_base(ordered)):
        return True
    # Detecta variações de final ou troca visual de caracteres (B/S, 5/S, 0/O) em modelos de mesmo tamanho.
    a, b = variant_base(fiscal), variant_base(ordered)
    if len(a) == len(b) >= 6:
        diffs = sum(x != y for x, y in zip(a, b))
        if 1 <= diffs <= 3:
            return True
    return False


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
        if is_strict_homoglyph_match(fiscal, ordered):
            continue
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
        marker = suffix if prefix and prefix[1].startswith("DDR") and suffix else prefix or suffix
        if suffix and marker is suffix:
            before = match.end() + suffix.end()
        else:
            before = match.end()
        role = roles[re.sub(r'\d+$', '', marker[1])] if marker else ''
        value = Decimal(match[1].replace(',', '.')) * (1000 if match[2] == 'TB' else 1)
        totals.setdefault(role, set()).add(value)
    return totals


def voltage_roles(name):
    parts = re.split(r'\b(ENTRADA|SA[IÍ]DA|INPUT|OUTPUT)\b', name.upper())
    roles = {}
    for label, section in zip(parts[1::2], parts[2::2]):
        values = voltage_ranges(section)
        if values:
            role = 'in' if label in ('ENTRADA', 'INPUT') else 'out'
            roles.setdefault(role, []).extend(values)
    return roles or {'unknown': voltage_ranges(name.upper())}


def voltages_match(first, second):
    if not any(first.values()) or not any(second.values()):
        return True
    common = first.keys() & second.keys()
    if not common:
        if len(first) != 1 or len(second) != 1 or 'unknown' not in first.keys() | second.keys():
            return False
        pairs = [(next(iter(first.values())), next(iter(second.values())))]
    else:
        pairs = [(first[role], second[role]) for role in common]
    for a, b in pairs:
        if len(a) > 1 or len(b) > 1:
            if set(a) != set(b):
                return False
        elif a[0][0] > b[0][1] or b[0][0] > a[0][1]:
            return False
    return True


def fiber_counts(name):
    suffix = r'F(?:IBRAS?|O)?' if re.search(r'\b(?:CABO|OPTIC\w*|ÓPTIC\w*)\b', name) else r'F(?:IBRAS?)?'
    return {int(count) for count in re.findall(rf'\b(\d+)\s*{suffix}\b', name)}


def screen_inches(name):
    upper = name.upper()
    inches = {int(v) for v in re.findall(r'\b(\d{2})\s*(?:"|\'\'|POL(?:EGADAS?)?)\b', upper)}
    if not inches and re.search(r'\b(?:TV|TELEVISOR|SMART\s+TV|MONITOR)\b', upper):
        inches = {int(v) for v in re.findall(
            r'\b(2[479]|32|39|40|42|43|48|49|50|55|58|60|65|70|75|77|85|86|98)\b', upper
        )}
    return inches


def cable_lengths(name):
    upper = name.upper()
    if not re.search(r'\b(?:CABO|EXTENS[AÃ]O|FIO)\b', upper):
        return set()
    cleaned = re.sub(r'\b\d+\s*X\s*\d+(?:[.,]\d+)?\s*MM(?:2|²)?\b', ' ', upper)
    cleaned = re.sub(r'\b\d+(?:[.,]\d+)?\s*MM(?:2|²)\b', ' ', cleaned)
    factors = {'MM': Decimal('0.001'), 'CM': Decimal('0.01'), 'M': Decimal('1'),
               'MT': Decimal('1'), 'MTS': Decimal('1')}
    matches = re.findall(r'(\d+(?:[.,]\d+)?)\s*(MM|CM|MTS?|M)\b', cleaned)
    non_mm = [(value, unit) for value, unit in matches if unit != 'MM']
    chosen = non_mm if non_mm else matches
    return {Decimal(value.replace(',', '.')) * factors[unit] for value, unit in chosen}


def specification_conflicts(fiscal, ordered):
    # Usa a especificação que acompanha o produto, quando presente. Caso contrário,
    # lê a descrição completa, pois o ERP pode posicionar os dados depois de PARA.
    def spec_for(name, extract):
        return extract(without_compatibility(name)) or extract(name.upper())

    differences = []
    voltages = []
    for name in (fiscal, ordered):
        roles = voltage_roles(name)
        subject = without_compatibility(name)
        if 'unknown' in roles and voltage_ranges(subject):
            roles = voltage_roles(subject)
        voltages.append(roles)
    if not voltages_match(*voltages):
        differences.append('tensão')
    for label, extract, compatible in (
            ('número de fibras', fiber_counts, lambda a, b: a == b),
            ('potência', lambda name: {Decimal(value.replace(',', '.')) * (1000 if unit == 'KW' else 1)
                                      for value, unit in re.findall(r'(\d+(?:[.,]\d+)?)\s*(KW|W)\b', name)},
             lambda a, b: a == b),
            ('tamanho de tela', screen_inches, lambda a, b: a == b),
            ('comprimento', cable_lengths, lambda a, b: a == b)):
        first, second = (spec_for(name, extract) for name in (fiscal, ordered))
        if first and second and not compatible(first, second):
            differences.append(label)
    first, second = (capacities(name.upper()) for name in (fiscal, ordered))
    if first and second:
        known = first.keys() & second.keys() - {''}
        comparable = {role for role in known if first[role] != second[role]}
        values = [set().union(*groups.values()) for groups in (first, second)]
        if comparable or ('' in (first.keys() | second.keys()) and values[0] != values[1]):
            differences.append('capacidade' + (f' de {", ".join(sorted(comparable))}' if comparable else ''))
    return differences


def explicit_variants(name):
    subject = name.upper()
    colors = set()
    qualified_pattern = r'\b(MAGENTA|CIANO|CYAN|AZUL|VERDE|AMAREL[OA]|CINZA)\s+(CLAR[OA]|ESCUR[OA]|LIGHT|PHOTO)\b'
    for color, qualifier in re.findall(qualified_pattern, subject):
        base = 'AMARELO' if color.startswith('AMAREL') else color
        qual = 'CLARO' if qualifier.startswith('CLAR') else ('ESCURO' if qualifier.startswith('ESCUR') else qualifier)
        colors.add(f'{base} {qual}')
    cleaned = re.sub(qualified_pattern, '', subject)
    colors.update(re.findall(r'\b(PRET|BRANC|VERMELH|AMAREL|ROX|COLORID)[OA]\b', cleaned))
    colors.update(re.findall(r'\b(?:AZUL|VERDE|ROSA|PRATA|CINZA|MAGENTA|CIANO|CYAN|TRICOLOR|COLOR)\b', cleaned))
    modes = set()
    if re.search(r'\b(?:SEM\s+|S/\s*)FIOS?\b|\b(?:WIRELESS|BLUETOOTH)\b', subject):
        modes.add('sem fio')
    if re.search(r'\b(?:COM\s+|C/\s*)FIOS?\b|\bWIRED\b', subject):
        modes.add('com fio')
    return colors, modes


def product_conflicts(item, row, same_barcode=False, validated_model='', supplier_code=False):
    fiscal, ordered = (without_compatibility(record['name']) for record in (item, row))
    fiscal_type, order_type = (PRODUCT_TYPE.search(name) for name in (fiscal, ordered))
    if fiscal_type and order_type and fiscal_type[1] != order_type[1]:
        types = {fiscal_type[1], order_type[1]}
        synonyms = ({'FONTE', 'ADAPTADOR'}, {'FONTE', 'CARREGADOR'})
        if types & ACCESSORIES and types not in synonyms:
            return ['produto e acessório de tipos diferentes']
    for record, other in ((item, row), (row, item)):
        targets = model_tokens(record['name']) - own_model_tokens(record['name'])
        other_models = own_model_tokens(other['name'])
        if targets & other_models and not own_model_tokens(record['name']) & other_models:
            return ['modelo citado por compatibilidade']
    if not (same_barcode or supplier_code or validated_model):
        fiscal_models, ordered_models = own_model_tokens(item['name']), own_model_tokens(row['name'])
        fiscal_targets = model_tokens(item['name']) - model_tokens(fiscal)
        order_targets = model_tokens(row['name']) - model_tokens(ordered)
        reference = str(row.get('reference') or '').strip().upper()
        if not fiscal_models & ordered_models and reference and reference in (fiscal_targets | order_targets):
            return ['modelo citado por compatibilidade']
    differences = specification_conflicts(item['name'], row['name'])
    def variants_for(text):
        subj_colors, subj_modes = explicit_variants(without_compatibility(text))
        full_colors, full_modes = explicit_variants(text)
        return subj_colors or full_colors, subj_modes or full_modes

    first, second = (variants_for(record['name']) for record in (item, row))
    for label, left, right in zip(('cor', 'conexão'), first, second):
        if left and right and left.isdisjoint(right):
            differences.append(label)
    if (re.search(r'\b(?:CARTUCHO|TONER|TINTA|REFIL)\b', fiscal)
            and re.search(r'\b(?:CARTUCHO|TONER|TINTA|REFIL)\b', ordered)):
        xl_flags = [bool(re.search(r'\b(?:\d{2,4}\s*XL|XL)\b', text)) for text in (fiscal, ordered)]
        if xl_flags[0] != xl_flags[1]:
            differences.append('versão XL')
    unit = pack_unit(item.get('unit'))
    order_pack = pack_unit(row.get('unit'))
    if unit and order_pack and unit != order_pack:
        differences.append('embalagem')
    elif unit and unit == order_pack:
        fiscal_sizes, order_sizes = (pack_sizes(record['name']) for record in (item, row))
        incomplete = any(incomplete_pack(record['name']) for record in (item, row))
        if incomplete or ((fiscal_sizes or order_sizes) and (fiscal_sizes != order_sizes or len(fiscal_sizes) != 1)):
            differences.append('embalagem')
    for fiscal_model, ordered_model, _ in model_differences(item, row):
        if is_strict_homoglyph_match(fiscal_model, ordered_model):
            continue
        if not (validated_model and ordered_model == validated_model
                and fiscal_model == item['code'].strip().upper()):
            differences.append('modelo')
            break
    return differences
