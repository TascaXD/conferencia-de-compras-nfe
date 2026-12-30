"""Evidências de identidade usadas pelo leitor e pelo conferidor."""
from decimal import Decimal
import re
import unicodedata

from importar_pedidos import voltage_ranges


MODEL_TOKEN = r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*'
STRUCTURED_PART_NUMBER = re.compile(
    r'(?<![\d./-])(?:\d{3}-\d{6}|\d{6,8}-\d{2}|\d{3,5}-\d{3}-\d{3,4}|\d-\d{6}-\d{5}-\d)(?![\d./-])'
)
SPECIFICATION_TOKEN = re.compile(
    r'(?:'
    r'(?:RTX|GTX|RX|GT)[-.\s]?\d{3,4}(?:\s*(?:TI|SUPER|XT|XTX))?|\d{4}XTX?|'
    r'WIN(?:DOWS)?[-.]?\d+(?:[-.]?(?:PRO|HOME|SL))?|WIND\d+(?:[-.]?(?:PRO|HOME))?|'
    r'IR[-._]?\d+M|LGA[-.]?\d+|AM[45](?:/\d+)?|I[3579](?:/I[3579])+|'
    r'(?:CORES?|NUCLEOS?|THREADS?)/\d+(?:[.,]\d+)?(?:GHZ|MHZ|MB|KB)?(?:/\d+(?:[.,]\d+)?(?:GHZ|MHZ|MB|KB))*|'
    r'CAT[567][AE]?(?:/CAT[567][AE]?)+|\d+(?:[.,]\d+)?[KMGT]B/\d+(?:[.,]\d+)?[KMGT]B|'
    r'NBR[-.]?\d{4,5}|RS[-.]?232|RS[-.]?485|\d{1,2}AWG|G[-.]?65[27][A-Z0-9]*|'
    r'\d+(?:[.,]\d+)?X\d+(?:[.,]\d+)?(?:X\d+(?:[.,]\d+)?)?(?:MM|CM|M)?|'
    r'\d+[.,]\d+-\d+(?:[.,]\d+)?MM|\d+[.,]\d+M|'
    r'\d+(?:MT/S|RPM|DPI|DB|ML)|80PLUS|H\.26[45]\+?|1D/2D|RJ-?45(?:/USB)?|T568A/B|'
    r'10/100(?:/1000)?(?:T|TX|M|MBPS|GBPS)?|'
    r'\d+(?:X\d+(?:[.,]\d+)?|BAT\.?\d+(?:[.,]\d+)?)AH|'
    r'\d+EXP\d+V|'
    r'[ES]\.?\d{2,3}(?:/\d{2,3})*V|[ES]\.?(?:110|115|120|127|220)(?:/(?:110|115|120|127|220))+|'
    r'[A-Z]{4,}\.\d{2,3}V|'
    r'\d+(?:[.,]\d+)?/USB|'
    r'(?:[A-Z0-9]+/)*(?:HDMI|VGA|RJ45|TIPOC|TYPEC|USB|SD|TF|PD|AUX)(?:/[A-Z0-9]+)*/(?:HDMI|VGA|RJ45|TIPOC|TYPEC|USB|SD|TF|PD|AUX)(?:/[A-Z0-9]+)*|'
    r'Q?SFP(?:\+|28|56)?|(?:AX|AC|BE)\d{3,4}|'
    r'\d+/\d+V|\d+V/\d+HZ|(?:BIV(?:OLT)?|BI|\d{2,3}V?)/(?:TS|\d{2,3}V?)|'
    r'\d{3,4}P|\d{3,5}K|\d+LM|'
    r'[0-9]+(?:[.,][0-9]+)?(?:V(?:AC|DC)?|K?VA|K?W|A|MA|MAH|MM|CM|[KMGT]?B(?:PS|/S)?|[KMG]?HZ)'
    r')'
)
REGIONAL_MODEL_SUFFIXES = frozenset({'BR', 'BZ'})
NON_MODEL_TRAILING_REFS = frozenset({
    'PRETO/TRANSPARENTE', 'PRETO/BRANCO', 'BRANCO/PRETO', 'AZUL/BRANCO',
    'PRETO/CINZA', 'SEM/FIO', 'COM/FIO',
})
HOMOGLYPH_TABLE = str.maketrans({'O': '0', 'I': '1'})
NON_MODEL_PREFIXES = {
    'DE', 'DA', 'DO', 'COM', 'SEM', 'POR', 'PARA', 'MOD', 'REF', 'COD', 'KIT', 'CX', 'PCT', 'UN', 'UND',
    'SSD', 'HDD', 'HD', 'RAM', 'DDR', 'USB', 'HDMI', 'CAT', 'WIN', 'LGA', 'IP', 'TV', 'PC', 'MP',
    'GB', 'TB', 'HZ', 'MM', 'CM', 'MT', 'VA', 'KVA', 'KW', 'DPI', 'RPM', 'DB', 'ML', 'LM', 'POL',
    'CORE', 'INTEL', 'AMD', 'ASUS', 'ACER', 'DELL', 'HP', 'LG', 'LENOVO', 'CANON', 'EPSON', 'BROTHER',
    'CISCO', 'VINIK', 'APC', 'SMS', 'NHS', 'DAHUA', 'HIKVISION', 'LOGITECH', 'SAMSUNG', 'MULTILASER',
    'INTELBRAS', 'FURUKAWA', 'KINGSTON', 'SANDISK', 'SEAGATE', 'CORSAIR', 'GIGABYTE', 'ASROCK', 'MSI',
    'POWERA', 'JBL', 'AOC', 'SONY', 'ELGIN', 'ZEBRA', 'MINI', 'MAX', 'PRO', 'PLUS', 'LITE', 'ULTRA',
    'FULL', 'SMART', 'SLIM', 'LED', 'LCD', 'IPS', 'OLED', 'QLED', 'QNED', 'NANO',
    'PRETO', 'BRANCO', 'AZUL', 'VERDE', 'ROSA', 'CINZA', 'PRATA',
    'FONTE', 'NOBREAK', 'MONITOR', 'TECLADO', 'MOUSE', 'CABO', 'TONER', 'CARTUCHO',
    'CAMERA', 'SWITCH', 'PLACA', 'TINTA', 'PAPEL', 'ETIQUETA', 'IMPRESSORA', 'NOTEBOOK',
    'RTX', 'GTX', 'GT', 'RX', 'ARC', 'XEON', 'RGB', 'ARGB', 'NBR', 'ARUBA', 'GEFORCE', 'RADEON', 'RYZEN',
}
SPEC_UNIT_AFTER_SPACE = (
    r'(?:GB|TB|MB|KB|MHZ|GHZ|HZ|MM|CM|MT|MTS|M|W|KW|VA|KVA|V|VAC|VDC|A|MA|MAH|DPI|RPM|DB|ML|LM|POL|'
    r'BIT|BITS|PORTAS?|CANAIS?|VIAS?|PINOS?|UN|UND|PCS?|CX|PCT|KG|G)\b'
)
COMPUTER_OR_MOTHERBOARD = re.compile(
    r'\b(?:NOTEBOOK|DESKTOP|COMPUTADOR|ALL\s+IN\s+ONE|WORKSTATION|SERVIDOR|PLACA[\s-]+M[AÃ]E)\b'
)
CPU_OR_CHIPSET_TOKEN = re.compile(
    r'^(?:I[3579]-\d{4,5}[A-Z]{0,2}|RYZEN(?:[-._]?\d+[A-Z0-9]*)?|XEON(?:[-._]?\w+)?|N\d{4}|[ABHZX]\d{3}[A-Z]?)$'
)
MOBILE_RYZEN_TOKEN = re.compile(r'^\d{4}[UH]S?X?$')
CPU_MODEL = re.compile(r'\b(I[3579]-\d{4,5}[A-Z]{0,2})\b')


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


def compact_model_key(model):
    token = (model or '').strip().upper()
    if not token or SPECIFICATION_TOKEN.fullmatch(token):
        return ''
    if STRUCTURED_PART_NUMBER.fullmatch(token):
        return token
    compact = re.sub(r'[._/\s-]+', '', token)
    if len(compact) >= 6 and sum(c.isalpha() for c in compact) >= 2 and sum(c.isdigit() for c in compact) >= 2:
        return compact
    return ''


def models_equivalent(first, second):
    a = (first or '').strip().upper()
    b = (second or '').strip().upper()
    if not a or not b:
        return False
    if a == b or is_strict_homoglyph_match(a, b):
        return True
    key_a, key_b = compact_model_key(a), compact_model_key(b)
    return bool(key_a and key_a == key_b)


def model_tokens(text):
    upper = text.upper()
    tokens = {token for token in re.findall(MODEL_TOKEN, upper)
              if len(token) >= 5 and any(char.isalpha() for char in token)
              and sum(char.isdigit() for char in token) >= 2
              and not PACK_TOKEN.fullmatch(token) and not SPECIFICATION_TOKEN.fullmatch(token)
              and not re.fullmatch(r'(?:USB|DDR|HDMI|PCI|IP|CAT|SATA)[0-9.]+', token)}
    tokens.update(STRUCTURED_PART_NUMBER.findall(upper))
    for match in re.finditer(rf'\b([A-Z]{{2,5}})\s+(\d{{3,5}})\b(?![./-]\d)(?!\s*{SPEC_UNIT_AFTER_SPACE})', upper):
        prefix, number = match.groups()
        if prefix in NON_MODEL_PREFIXES:
            continue
        joined = f'{prefix}-{number}'
        if len(joined) >= 6 and not SPECIFICATION_TOKEN.fullmatch(joined):
            tokens.add(joined)
    return tokens


def linkable_model_tokens(name, tokens=None):
    extracted = set(tokens) if tokens is not None else own_model_tokens(name)
    subject = without_compatibility(name)
    if COMPUTER_OR_MOTHERBOARD.search(subject):
        has_ryzen_amd = bool(re.search(r'\b(?:RYZEN|AMD)\b', subject))
        return {
            token for token in extracted
            if not CPU_OR_CHIPSET_TOKEN.fullmatch(token)
            and not (has_ryzen_amd and MOBILE_RYZEN_TOKEN.fullmatch(token))
        }
    return extracted


COMPATIBILITY = re.compile(
    r'\b(?:COMPATIVEL(?:\s+COM)?|COMPATIBLE\s+WITH|PARA|APLICACAO|REPOSICAO|'
    r'DESTINAD[OA]\s+A|USO\s+EM|FOR)\b|\bP\s*/\s*')
PRODUCT_TYPE = re.compile(
    r'\b(IMPRESSORA|NOTEBOOK|DESKTOP|COMPUTADOR|PROCESSADOR|MEMORIA|SSD|HDD|HD|PLACA[\s-]+MAE|'
    r'PLACA\s+DE\s+VIDEO|GABINETE|NOBREAK|ESTABILIZADOR|SWITCH|CAMERA|DVR|NVR|COLETOR|ETIQUETA|'
    r'HEADSET|FONE|CONECTOR|PATCH\s+CORD|COOLER|TABLET|CELULAR|SMARTPHONE|MONITOR|ROTEADOR|'
    r'EQUIPAMENTO|CARTUCHO\s+DE\s+TONER|REFIL\s+DE\s+TINTA|REFIL|TINTA|TONER|CARTUCHO|FONTE|'
    r'BATERIA|PELICULA|CAPA|SUPORTE|PECA|CABO|ADAPTADOR|TECLADO|CARREGADOR|MOUSE|DISPLAY)\b')
VARIANT_SUFFIX = r'PRO|PLUS|MAX|MINI|LITE|ULTRA|SE|GT|V\d{1,3}|REV\d{1,3}'
ACCESSORIES = {'TONER', 'CARTUCHO', 'REFIL', 'TINTA', 'FONTE', 'BATERIA', 'PELICULA', 'CAPA', 'SUPORTE',
               'PECA', 'ADAPTADOR', 'CABO', 'TECLADO', 'CARREGADOR', 'MOUSE', 'DISPLAY',
               'HEADSET', 'FONE', 'CONECTOR', 'PATCH CORD', 'COOLER', 'GABINETE'}
GENERIC_COMPAT_TARGETS = (
    r'(?:MONITOR(?:ES)?|TVS?|NOBREAKS?|TRILHO\s+DIN|HDS?|HDDS?|SSDS?|M\.?2|NVME|CAMERAS?|'
    r'RACKS?|CFTV|GABINETES?|PROJETOR(?:ES)?)'
)


def without_compatibility(name):
    name = unicodedata.normalize('NFKD', name.upper()).encode('ascii', 'ignore').decode()
    return COMPATIBILITY.split(name, maxsplit=1)[0]


def own_model_tokens(name):
    # Uma referência final precedida por hífen pode identificar o próprio acessório.
    normalized = unicodedata.normalize('NFKD', name.upper()).encode('ascii', 'ignore').decode()
    subject = without_compatibility(name)
    ending = re.search(rf'\s+-\s*({MODEL_TOKEN})\s*$', name.upper())
    subject = re.sub(rf'({MODEL_TOKEN})\s+({VARIANT_SUFFIX})\b',
                     lambda match: '-'.join(match.groups())
                     if (model_tokens(match[1]) or re.fullmatch(r'(?:AX|AC|BE)\d{3,4}', match[1]))
                     else match[0], subject)
    tokens = model_tokens(subject) | (model_tokens(ending[1]) if ending else set())
    if not tokens:
        generic_compat = re.search(rf'\b(?:PARA|P\s*/)\s+{GENERIC_COMPAT_TARGETS}\b(.*)$', normalized)
        if generic_compat:
            tokens = model_tokens(generic_compat[1])
    return tokens


def declared_product_models(row):
    reference = str(row.get('reference') or '').strip().upper()
    name = row['name'].upper()
    declared = re.findall(rf'\b(?:MODELO|REF(?:ERENCIA)?\.?)\s*:?\s+({MODEL_TOKEN})', without_compatibility(name))
    ending = re.search(rf'\s+-\s*({MODEL_TOKEN})\s*$', name)
    if ending:
        declared.append(ending[1])
    if reference in model_tokens(reference) or STRUCTURED_PART_NUMBER.fullmatch(reference):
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


def _is_truncated_end_prefix(first, second, fiscal_name, ordered_name):
    a = (first or '').strip().upper()
    b = (second or '').strip().upper()
    if not a or not b or a == b:
        return False
    if len(a) < len(b):
        shorter, longer, short_text = a, b, (fiscal_name or '').strip().upper()
    else:
        shorter, longer, short_text = b, a, (ordered_name or '').strip().upper()
    if len(shorter) < 4 or not longer.startswith(shorter) or len(short_text) < 50:
        return False
    return bool(re.search(rf'(?:^|[\s-]){re.escape(shorter)}[\s-]*$', short_text))


def _is_regional_suffix_only(fiscal, ordered, suffix):
    if suffix not in REGIONAL_MODEL_SUFFIXES:
        return False
    shorter, longer = sorted(((fiscal or '').strip().upper(), (ordered or '').strip().upper()), key=len)
    if not shorter or not longer.startswith(shorter):
        return False
    return bool(re.fullmatch(rf'{re.escape(shorter)}[-._/]{re.escape(suffix)}', longer))


def extract_exact_order_ref_matches(item_name, candidate_refs):
    subject = without_compatibility(item_name).upper()
    subject_tokens = {
        tok.strip('._/-')
        for tok in re.findall(MODEL_TOKEN, subject)
        if tok.strip('._/-')
    }
    matched = []
    for raw_ref in candidate_refs:
        ref = str(raw_ref or '').strip().upper().strip('._/-')
        if not ref or ref not in subject_tokens or len(ref) < 6:
            continue
        if ref in NON_MODEL_TRAILING_REFS or PACK_TOKEN.fullmatch(ref) or SPECIFICATION_TOKEN.fullmatch(ref):
            continue
        if ref.isdigit():
            if 6 <= len(ref) <= 12 and int(ref) >= 100000:
                matched.append(ref)
        elif ref.isalpha():
            if len(ref) >= 10:
                matched.append(ref)
        elif re.fullmatch(r'[A-Z]+(?:[-/][A-Z]+)+', ref):
            if len(ref) >= 8:
                matched.append(ref)
        elif any(c.isalpha() for c in ref) and any(c.isdigit() for c in ref):
            matched.append(ref)
    return matched


def model_warnings(item, row, same_barcode=False):
    warnings = []
    for fiscal, ordered, suffix in model_differences(item, row):
        if is_strict_homoglyph_match(fiscal, ordered):
            continue
        key_f, key_o = compact_model_key(fiscal), compact_model_key(ordered)
        if key_f and key_f == key_o:
            continue
        if same_barcode and _is_regional_suffix_only(fiscal, ordered, suffix):
            continue
        if same_barcode and _is_truncated_end_prefix(fiscal, ordered, item['name'], row['name']):
            continue
        detail = f' · sem {suffix} no {"pedido" if len(fiscal) > len(ordered) else "XML"}' if suffix else ''
        warnings.append(('note', f'Conferir modelo · SKU {row["sku"]} · NF-e {fiscal}'
                                 f' · pedido {ordered}{detail}.'))
    return warnings


def _normalize_capacity_value(value, unit):
    if unit == 'TB':
        return value * 1000
    if value in (Decimal(1024), Decimal(2048), Decimal(4096), Decimal(8192)):
        return (value / Decimal(1024)) * Decimal(1000)
    return value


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
        value = _normalize_capacity_value(Decimal(match[1].replace(',', '.')), match[2])
        totals.setdefault(role, set()).add(value)
    if 'armazenamento' not in totals:
        for match in re.finditer(r'\bSSD\s+(120|128|240|250|256|480|500|512|960|1000|1024)\b(?!\s*(?:GB|TB|MB|MM|HZ)\b)', name):
            totals.setdefault('armazenamento', set()).add(_normalize_capacity_value(Decimal(match[1]), 'GB'))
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


def _ranges_overlap(left, right, same_barcode=False):
    if left[0] <= right[1] and right[0] <= left[1]:
        return True
    if same_barcode and Decimal(110) <= left[0] <= left[1] <= Decimal(127) and Decimal(110) <= right[0] <= right[1] <= Decimal(127):
        return True
    return False


def voltages_match(first, second, same_barcode=False):
    if not any(first.values()) or not any(second.values()):
        return True
    common = first.keys() & second.keys()
    if not common:
        if 'unknown' not in first.keys() | second.keys():
            return False
        if len(first) == 1 and 'unknown' in first:
            pairs = [(first['unknown'], [r for values in second.values() for r in values])]
        elif len(second) == 1 and 'unknown' in second:
            pairs = [([r for values in first.values() for r in values], second['unknown'])]
        else:
            return False
    else:
        pairs = [(first[role], second[role]) for role in common]
    for a, b in pairs:
        if not (all(any(_ranges_overlap(ra, rb, same_barcode) for rb in b) for ra in a)
                and all(any(_ranges_overlap(ra, rb, same_barcode) for ra in a) for rb in b)):
            return False
    return True


def fiber_counts(name):
    suffix = r'F(?:IBRAS?|O)?' if re.search(r'\b(?:CABO|OPTIC\w*|ÓPTIC\w*)\b', name) else r'F(?:IBRAS?)?'
    return {int(count) for count in re.findall(rf'\b(\d+)\s*{suffix}\b', name)}


def screen_inches(name):
    upper = name.upper()
    inches = {Decimal(v.replace(',', '.'))
              for v in re.findall(r'\b(\d{2}(?:[.,]\d)?)\s*(?:["”″“]|\'\'|[’\']|POL(?:EGADAS?)?\b)', upper)}
    if not inches and re.search(r'\b(?:TV|TELEVISOR|SMART\s+TV|MONITOR)\b', upper):
        inches = {Decimal(v.replace(',', '.')) for v in re.findall(
            r'\b(15[.,]6|19[.,]5|21[.,]5|23[.,]6|23[.,]8|24[.,]5|31[.,]5|'
            r'20|22|2[479]|32|34|39|40|42|43|48|49|50|55|58|60|65|70|75|77|85|86|98)\b(?!\s*HZ\b)', upper
        )}
    return inches


def cable_lengths(name):
    upper = name.upper()
    if not re.search(r'\b(?:CABO|EXTENS[AÃ]O|FIO|PATCH\s*CORD|CORD[AÃ]O|PIGTAIL)\b', upper):
        return set()
    cleaned = re.sub(r'\b\d+\s*X\s*\d+(?:[.,]\d+)?\s*MM(?:2|²)?\b', ' ', upper)
    cleaned = re.sub(r'\b\d+(?:[.,]\d+)?\s*MM(?:2|²)\b', ' ', cleaned)
    factors = {'MM': Decimal('0.001'), 'CM': Decimal('0.01'), 'M': Decimal('1'),
               'MT': Decimal('1'), 'MTS': Decimal('1')}
    matches = re.findall(r'(\d+(?:[.,]\d+)?)\s*(MM|CM|MTS?|M)\b', cleaned)
    non_mm = [(value, unit) for value, unit in matches if unit != 'MM']
    chosen = non_mm if non_mm else matches
    return {Decimal(value.replace(',', '.')) * factors[unit] for value, unit in chosen}


def camera_lenses(name):
    upper = name.upper()
    if 'CAMERA' not in upper:
        return set()
    return {Decimal(v.replace(',', '.')) for v in re.findall(
        r'\b(2[.,]8|3[.,]6|4(?:[.,]0)?|6(?:[.,]0)?|8(?:[.,]0)?|12(?:[.,]0)?)\s*MM\b', upper
    )}


def memory_generations(name):
    upper = name.upper()
    gens = set(re.findall(r'\b(DDR[345])\b', upper))
    if re.search(r'\b(?:MEMORIA|RAM|PLACA[\s-]+M[AÃ]E|SODIMM|DIMM|UDIMM)\b', upper):
        for short in re.findall(r'\b(D[45])\b', upper):
            gens.add('DDR' + short[1])
    return gens


def network_categories(name):
    return {'CAT' + cat for cat in re.findall(r'\bCAT\.?\s*(5E?|6A?|7)\b', name.upper())}


def m2_form_factors(name):
    upper = name.upper()
    if not re.search(r'\b(?:SSD|M\.?2|NVME|SATA)\b', upper):
        return set()
    return set(re.findall(r'\b(22(?:30|42|60|80|110))\b', upper))


def gaming_platforms(name):
    upper = name.upper()
    platforms = set(re.findall(r'\b(XBOX|PS4|PS5)\b', upper))
    if re.search(r'\bSWITCH\b', upper) and (
        platforms or re.search(r'\b(?:NINTENDO|CONTROLE|GAME|JOGO|JOYCON|POWERA)\b', upper)
    ):
        platforms.add('SWITCH')
    return platforms


def specification_conflicts(fiscal, ordered, same_barcode=False):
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
    if not voltages_match(*voltages, same_barcode=same_barcode):
        differences.append('tensão')
    for label, extract, compatible in (
            ('número de fibras', fiber_counts, lambda a, b: a == b),
            ('potência', lambda name: {Decimal(value.replace(',', '.')) * (1000 if unit == 'KW' else 1)
                                      for value, unit in re.findall(r'(\d+(?:[.,]\d+)?)\s*(KW|W)\b', name)},
             lambda a, b: a == b),
            ('potência aparente', lambda name: {Decimal(value.replace(',', '.')) * (1000 if unit == 'KVA' else 1)
                                                for value, unit in re.findall(r'(\d+(?:[.,]\d+)?)\s*(KVA|VA)\b', name)},
             lambda a, b: a == b),
            ('tamanho de tela', screen_inches,
             lambda a, b: a == b or (same_barcode and len(a) == len(b) == 1
                                     and abs(next(iter(a)) - next(iter(b))) <= Decimal('0.5'))),
            ('comprimento', cable_lengths, lambda a, b: a == b),
            ('lente', camera_lenses, lambda a, b: a == b),
            ('memória', memory_generations, lambda a, b: a == b),
            ('categoria de rede', network_categories, lambda a, b: a == b),
            ('formato M.2', m2_form_factors, lambda a, b: a == b)):
        first, second = (spec_for(name, extract) for name in (fiscal, ordered))
        if first and second and not compatible(first, second):
            differences.append(label)
    p1, p2 = (spec_for(name, gaming_platforms) for name in (fiscal, ordered))
    if p1 and p2 and p1 != p2:
        differences.append('plataforma')
    elif (p1 or p2) and any(re.search(r'\bSWITCH\b', name.upper()) for name in (fiscal, ordered)):
        other_names = (fiscal, ordered)
        if any(re.search(r'\b(?:XBOX|PS4|PS5)\b', n.upper()) for n in other_names) and all(
            re.search(r'\b(?:SWITCH|XBOX|PS4|PS5)\b', n.upper()) for n in other_names
        ):
            differences.append('plataforma')
    first, second = (capacities(name.upper()) for name in (fiscal, ordered))
    if first and second:
        known = first.keys() & second.keys() - {''}
        comparable = {role for role in known if first[role] != second[role]}
        values = [set().union(*groups.values()) for groups in (first, second)]
        if comparable or ('' in (first.keys() | second.keys()) and values[0] != values[1]):
            differences.append('capacidade' + (f' de {", ".join(sorted(comparable))}' if comparable else ''))
    return differences


COLOR_ALIASES = {
    'BLACK': 'PRETO', 'PRETO': 'PRETO', 'PRETA': 'PRETO',
    'WHITE': 'BRANCO', 'BRANCO': 'BRANCO', 'BRANCA': 'BRANCO',
    'YELLOW': 'AMARELO', 'AMARELO': 'AMARELO', 'AMARELA': 'AMARELO',
    'BLUE': 'AZUL', 'AZUL': 'AZUL',
    'RED': 'VERMELHO', 'VERMELHO': 'VERMELHO', 'VERMELHA': 'VERMELHO',
    'GREEN': 'VERDE', 'VERDE': 'VERDE',
    'SILVER': 'PRATA', 'PRATA': 'PRATA',
    'GRAY': 'CINZA', 'GREY': 'CINZA', 'CINZA': 'CINZA',
    'GOLD': 'DOURADO', 'DOURADO': 'DOURADO', 'DOURADA': 'DOURADO',
    'PINK': 'ROSA', 'ROSA': 'ROSA',
    'PURPLE': 'ROXO', 'ROXO': 'ROXO', 'ROXA': 'ROXO',
    'CYAN': 'CIANO', 'CIANO': 'CIANO',
    'MAGENTA': 'MAGENTA',
    'INDIGO': 'INDIGO', 'GRAFITE': 'GRAFITE',
    'LARANJA': 'LARANJA', 'ORANGE': 'LARANJA',
    'BEGE': 'BEGE', 'MARROM': 'MARROM', 'BORDO': 'BORDO',
    'TRANSPARENTE': 'TRANSPARENTE',
    'TRICOLOR': 'COLORIDO', 'COLOR': 'COLORIDO', 'COLORIDO': 'COLORIDO', 'COLORIDA': 'COLORIDO',
}


def explicit_variants(name):
    subject = unicodedata.normalize('NFKD', name.upper()).encode('ascii', 'ignore').decode()
    colors = set()
    cleaned_for_colors = re.sub(r'\b80\s*PLUS\s+(?:WHITE|BRONZE|SILVER|GOLD|PLATINUM|TITANIUM)\b', ' ', subject)
    if re.search(r'\b(?:WD|WESTERN\s+DIGITAL|HD|HDD|SSD)\b', cleaned_for_colors):
        cleaned_for_colors = re.sub(r'\bWD\s+(?:BLUE|GREEN|RED|BLACK|PURPLE|GOLD)(?:\s+(?:PRO|PLUS))?\b', ' ', cleaned_for_colors)
        cleaned_for_colors = re.sub(r'\b(WESTERN\s+DIGITAL\s+)(?:BLUE|GREEN|RED|BLACK|PURPLE|GOLD)(?:\s+(?:PRO|PLUS))?\b', r'\1', cleaned_for_colors)
        cleaned_for_colors = re.sub(r'\b(?:BLUE|GREEN|RED|BLACK|PURPLE)(?=\s+(?:SATA|NVME|WD\d))', ' ', cleaned_for_colors)
        cleaned_for_colors = re.sub(r'\b(SATA|NVME|WD\d\w*)\s+(?:BLUE|GREEN|RED|BLACK|PURPLE)\b', r'\1 ', cleaned_for_colors)
        if re.search(r'\b(?:WESTERN\s+DIGITAL|WD)\b', cleaned_for_colors) and re.search(r'\b(?:HD|HDD|SSD|SATA|NVME)\b', cleaned_for_colors):
            cleaned_for_colors = re.sub(r'\b(?:BLUE|GREEN|RED|BLACK|PURPLE|GOLD)\b', ' ', cleaned_for_colors)
    qualified_pt = r'\b(MAGENTA|CIANO|CYAN|AZUL|VERDE|AMAREL[OA]|CINZA)\s+(CLAR[OA]|ESCUR[OA]|LIGHT|PHOTO)\b'
    for color, qualifier in re.findall(qualified_pt, cleaned_for_colors):
        base = COLOR_ALIASES.get(color, color)
        qual = 'CLARO' if qualifier.startswith(('CLAR', 'LIGHT')) else ('ESCURO' if qualifier.startswith('ESCUR') else qualifier)
        colors.add(f'{base} {qual}')
    cleaned = re.sub(qualified_pt, '', cleaned_for_colors)
    qualified_en = r'\b(LIGHT|DARK|PHOTO)\s+(MAGENTA|CIANO|CYAN|BLUE|AZUL|GREEN|VERDE|YELLOW|GRAY|GREY|CINZA)\b'
    for qualifier, color in re.findall(qualified_en, cleaned):
        base = COLOR_ALIASES.get(color, color)
        qual = 'CLARO' if qualifier == 'LIGHT' else ('ESCURO' if qualifier == 'DARK' else qualifier)
        colors.add(f'{base} {qual}')
    cleaned = re.sub(qualified_en, '', cleaned)
    for token in re.findall(r'\b[A-Z]+\b', cleaned):
        if token in COLOR_ALIASES:
            colors.add(COLOR_ALIASES[token])
    modes = set()
    if re.search(r'\b(?:SEM\s+|S/\s*)FIOS?\b|\b(?:WIRELESS|BLUETOOTH)\b', subject):
        modes.add('sem fio')
    if re.search(r'\b(?:COM\s+|C/\s*)FIOS?\b|\bWIRED\b', subject):
        modes.add('com fio')
    return colors, modes


def _normalized_type(match):
    if not match:
        return ''
    value = re.sub(r'\s+', ' ', match[1].replace('-', ' '))
    if value == 'CARTUCHO DE TONER':
        return 'TONER'
    if value == 'REFIL DE TINTA':
        return 'REFIL'
    return value


def _declared_final_part_numbers(record):
    name = (record.get('name') or '').upper()
    parts = set(declared_product_models(record))
    ending = re.search(r'\s+-\s*([A-Z0-9][A-Z0-9._/-]{4,})\s*$', name)
    if ending:
        token = ending[1]
        if not SPECIFICATION_TOKEN.fullmatch(token) and not PACK_TOKEN.fullmatch(token):
            parts.add(token)
    ref = str(record.get('reference') or '').strip().upper()
    if ref and (ref.isdigit() and len(ref) >= 5 or ref in model_tokens(ref) or STRUCTURED_PART_NUMBER.fullmatch(ref)):
        parts.add(ref)
    return parts


def product_conflicts(item, row, same_barcode=False, validated_model='', supplier_code=False):
    fiscal, ordered = (without_compatibility(record['name']) for record in (item, row))
    fiscal_type, order_type = (_normalized_type(PRODUCT_TYPE.search(name)) for name in (fiscal, ordered))
    if fiscal_type and order_type and fiscal_type != order_type:
        types = {fiscal_type, order_type}
        synonyms = ({'FONTE', 'ADAPTADOR'}, {'FONTE', 'CARREGADOR'}, {'DESKTOP', 'COMPUTADOR'},
                    {'HD', 'HDD'}, {'HEADSET', 'FONE'}, {'CELULAR', 'SMARTPHONE'},
                    {'TONER', 'CARTUCHO DE TONER'}, {'REFIL', 'TINTA'})
        if types not in synonyms:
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
    differences = specification_conflicts(item['name'], row['name'], same_barcode=same_barcode)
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
    fiscal_cpus = set(CPU_MODEL.findall(fiscal))
    ordered_cpus = set(CPU_MODEL.findall(ordered))
    cpu_conflict = bool(fiscal_cpus and ordered_cpus and fiscal_cpus != ordered_cpus)
    declared = declared_product_models(row)
    fiscal_own = own_model_tokens(item['name'])
    disjoint_declared = False
    if not same_barcode and declared and fiscal_own:
        order_all = linkable_model_tokens(row['name'], declared | own_model_tokens(row['name']))
        fiscal_all = linkable_model_tokens(item['name'], fiscal_own | model_tokens(item['code']))
        is_validated = bool(validated_model and validated_model in declared
                            and item['code'].strip().upper() in fiscal_all)
        if order_all and fiscal_all and not is_validated and not any(
                models_equivalent(om, fm) for om in order_all for fm in fiscal_all):
            disjoint_declared = True
    disjoint_final_parts = False
    if not same_barcode:
        fiscal_final = _declared_final_part_numbers(item)
        order_final = _declared_final_part_numbers(row)
        if fiscal_final and order_final:
            is_validated_final = bool(validated_model and validated_model in order_final
                                      and item['code'].strip().upper() in fiscal_final)
            if not is_validated_final and not any(
                    models_equivalent(ff, of) for ff in fiscal_final for of in order_final):
                disjoint_final_parts = True
    has_model_conflict = cpu_conflict or disjoint_declared or disjoint_final_parts
    if not has_model_conflict:
        for fiscal_model, ordered_model, suffix in model_differences(item, row):
            if models_equivalent(fiscal_model, ordered_model):
                continue
            if same_barcode and _is_regional_suffix_only(fiscal_model, ordered_model, suffix):
                continue
            if same_barcode and _is_truncated_end_prefix(fiscal_model, ordered_model, item['name'], row['name']):
                continue
            if not (validated_model and ordered_model == validated_model
                    and fiscal_model == item['code'].strip().upper()):
                has_model_conflict = True
                break
    if not has_model_conflict:
        wifi_pattern = rf'\b((?:AX|AC|BE)\d{{3,4}})(?:[-._/\s]+({VARIANT_SUFFIX}))?\b'
        f_wifi = {m[0]: (m[1] or '') for m in re.findall(wifi_pattern, fiscal)}
        o_wifi = {m[0]: (m[1] or '') for m in re.findall(wifi_pattern, ordered)}
        for base in f_wifi.keys() & o_wifi.keys():
            f_suf, o_suf = f_wifi[base], o_wifi[base]
            if f_suf != o_suf:
                if f_suf and not o_suf and re.search(rf'\b{re.escape(f_suf)}\b', ordered):
                    continue
                if o_suf and not f_suf and re.search(rf'\b{re.escape(o_suf)}\b', fiscal):
                    continue
                has_model_conflict = True
                break
    if has_model_conflict:
        differences.append('modelo')
    return differences
