"""Conferência local de NF-e e pedidos de compra."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import json
import logging
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import NamedTuple
import unicodedata
import xml.etree.ElementTree as ET
from importar_pedidos import (DESTINATION_BRANCHES, cnpj, confirmed_description_reference, destination_branch, gtin,
                             import_orders, numeric_supplier_reference, supplier_relationship)


from identidade_produto import (PACK_TOKEN, SPECIFICATION_TOKEN, pack_sizes, pack_unit, compact_model_key,
                                 declared_product_models, extract_exact_order_ref_matches, homoglyph_model_key,
                                 invoice_models, is_strict_homoglyph_match, linkable_model_tokens,
                                 model_differences, model_tokens, model_warnings, own_model_tokens,
                                 product_conflicts, suffix_difference, without_compatibility)

ROOT = Path(__file__).resolve().parent
LOGGER = logging.getLogger('conferencia')
SUPPLIER_PRODUCT_MODELS = {('09453343000186', 'FT0012GT'): 'FT0012'}
ALIASES = {'CTRL': 'CONTROLE', 'C': 'COM', 'S': 'SEM', 'SWTCH': 'SWITCH'}
VARIANTS = {'PRETO', 'BRANCO', 'VERDE', 'AZUL', 'VERMELHO', 'ROSA',
            'ROXO', 'INDIGO', 'XBOX', 'SWITCH', 'PS5', 'PS4'}


def text_key(value):
    cleaned = re.sub(r'\b(?:CX|UN)\s*/\s*\d+\s*$', '', str(value).upper())
    folded = unicodedata.normalize('NFKD', cleaned.replace('C/', 'COM ').replace('S/', 'SEM '))
    return ' '.join(ALIASES.get(word, word) for word in
                    re.findall('[A-Z0-9]+', folded.encode('ascii', 'ignore').decode()))


def query_terms(description):
    words = [word for word in text_key(description).split()
             if word not in {'COM', 'SEM', 'CX', 'UN', 'UND', 'FIO'} and not word.isdigit()]
    terms = [text_key(description), ' '.join(words[:3]), ' '.join(words[:2])]
    return tuple(dict.fromkeys(term for term in terms if term))


def read_invoice(path):
    root = ET.parse(path).getroot()
    root_tag = root.tag.rsplit('}', 1)[-1]
    if root_tag in {'cteProc', 'CTe', 'infCte'} or root.find('.//{*}infCte') is not None:
        raise ValueError('O XML selecionado é um CT-e (conhecimento de transporte), não uma NF-e.')
    info = (
        root if root_tag == 'infNFe'
        else root.find('.//{*}NFe/{*}infNFe')
        or next((el for el in root.findall('.//{*}infNFe') if el.get('Id', '').startswith('NFe')), None)
    )
    if info is None:
        raise ValueError('O XML selecionado não contém uma NF-e.')
    value = lambda field: info.findtext(field, default='')
    protocol = root.find('.//{*}protNFe/{*}infProt')
    protocol_status = (protocol.findtext('{*}cStat', default='') or '').strip() if protocol is not None else ''
    protocol_reason = (protocol.findtext('{*}xMotivo', default='') or '').strip() if protocol is not None else ''
    invoice = dict(key=info.get('Id', '').removeprefix('NFe'), number=value('{*}ide/{*}nNF'),
                   supplier=value('{*}emit/{*}xNome'), fantasy=value('{*}emit/{*}xFant').strip(),
                   cnpj=value('{*}emit/{*}CNPJ'),
                   recipient=value('{*}dest/{*}CNPJ'),
                   total=value('{*}total/{*}ICMSTot/{*}vNF'),
                   purpose=value('{*}ide/{*}finNFe').strip(),
                   protocol_status=protocol_status,
                   protocol_reason=protocol_reason,
                   has_protocol=protocol is not None,
                   items=[])
    seen_lines = set()
    for position, detail in enumerate(info.findall('{*}det'), 1):
        line = detail.get('nItem', '').strip()
        if not re.fullmatch(r'[1-9][0-9]*', line) or line in seen_lines:
            raise ValueError(f'Número de item ausente, inválido ou repetido na posição {position} da NF-e.')
        seen_lines.add(line)
        product = detail.find('{*}prod')
        if product is None:
            raise ValueError(f'Item {line} da NF-e sem o elemento prod.')
        fields = {name: product.findtext('{*}' + name, default='') for name in
                  ('cProd', 'xProd', 'cEAN', 'CFOP', 'qCom', 'uCom', 'xPed')}
        if not all(fields[key].strip() for key in ('cProd', 'xProd', 'uCom')):
            raise ValueError(f'Item {line} da NF-e sem código, descrição ou unidade.')
        try:
            quantity = Decimal(fields['qCom'])
        except InvalidOperation as error:
            raise ValueError(f'Quantidade inválida no item {line} da NF-e.') from error
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError('Quantidade inválida no item ' + detail.get('nItem', '?'))
        invoice['items'].append(dict(line=detail.get('nItem', ''), code=fields['cProd'],
            name=fields['xProd'], gtin=fields['cEAN'], cfop=fields['CFOP'].strip(),
            qty=quantity, unit=fields['uCom'], order=fields['xPed']))
    if not invoice['items']:
        raise ValueError('A NF-e não contém itens.')
    return invoice


FIN_NFE_LABELS = {
    '2': 'complementar',
    '3': 'de ajuste',
    '4': 'de devolução',
}


def invoice_warnings(invoice):
    warnings = []
    if invoice.get('has_protocol') is False:
        warnings.append(('action', 'Aviso fiscal · XML sem protocolo de autorização (protNFe). '
                                   'Confira a situação da NF-e antes da entrada.'))
    elif invoice.get('has_protocol') is True:
        status = (invoice.get('protocol_status') or '').strip()
        if status != '100':
            reason = (invoice.get('protocol_reason') or '').strip()
            detail = f' ({reason})' if reason else ''
            warnings.append(('action', f'Aviso fiscal · NF-e não autorizada (cStat {status or "ausente"}{detail}). '
                                       'Confira a situação antes da entrada.'))
    purpose = (invoice.get('purpose') or '').strip()
    if purpose and purpose != '1':
        label = FIN_NFE_LABELS.get(purpose, f'código {purpose}')
        warnings.append(('action', f'Aviso fiscal · NF-e {label} (finNFe={purpose}), não é compra normal.'))
    return warnings


def units_in_order(item, order_unit):
    invoice_unit = unit_key(item['unit'])
    order_unit = unit_key(order_unit)
    if invoice_unit and invoice_unit == order_unit:
        return item['qty']
    if invoice_unit == 'CX' and order_unit == 'UN':
        pack = re.search(r'\bCX\s*/\s*([1-9][0-9]*)\s*$', item['name'], re.I)
        if pack and len(pack_sizes(item['name'])) == 1:
            return item['qty'] * int(pack[1])
    return None


def candidates(item, products):
    target = set(text_key(item['name']).split())
    found = []
    for sku, product in products.items():
        name = text_key(product['name'])
        words = set(name.split())
        shared = (target & words) - {'COM', 'SEM', 'DE', 'PARA', 'CX', 'UN', 'UND', '1'}
        if len(shared) < 2:
            continue
        score = len(shared) * 3
        if any(term in name for term in query_terms(item['name'])):
            score += 4
        different_variant = (target & VARIANTS) - words
        target_wire = {'COM', 'FIO'} <= target
        product_wireless = {'SEM', 'FIO'} <= words
        score -= 3 * len(different_variant) + 5 * (target_wire and product_wireless)
        if score >= 4:
            found.append((score, sku))
    return [sku for _, sku in sorted(found, key=lambda pair: (-pair[0], pair[1]))[:6]]


def finite_quantity(value, sku):
    try:
        amount = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f'Quantidade inválida no SKU {sku}.') from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f'Quantidade inválida no SKU {sku}.')
    return amount


def unit_key(value):
    value = str(value or '').strip().upper()
    if pack_unit(value):
        return pack_unit(value)
    if value in {'UN', 'UND', 'UNID', 'UNIDADE', 'PC', 'PCA', 'PÇA', 'PÇ'}:
        return 'UN'
    if value in {'M', 'MT', 'MTS', 'METRO', 'METROS'}:
        return 'MT'
    return value


def group_order_items(items):
    groups = {}
    for row in items:
        unit = unit_key(row.get('unit'))
        details = {k: v for k, v in row.items()
                   if k not in {'qty', 'unit', 'line', 'line_id', 'name', 'gtin', 'supplier_codes'}}
        details.update(name=' '.join(row['name'].upper().split()), unit=unit,
                       gtin=gtin(row.get('gtin')) or str(row.get('gtin') or '').strip(),
                       supplier_codes=sorted(set(row.get('supplier_codes', []))))
        # Rows without units cannot be proved equivalent.
        key = json.dumps(details, sort_keys=True, default=str) if unit else len(groups)
        qty = finite_quantity(row['qty'], row['sku'])
        if key in groups:
            groups[key]['qty'] += qty
            groups[key]['line_count'] += 1
        else:
            groups[key] = {**row, 'qty': qty, 'line_count': 1}
    return list(groups.values())


def invalid_invoice_gtin(item):
    raw = str(item.get('gtin') or '').strip()
    return bool(raw and text_key(raw) != 'SEM GTIN' and not gtin(raw))


class QuantityDifference(NamedTuple):
    order: str
    sku: str
    delta: Decimal
    unit: str


def evaluate(invoice, source, choices=None):
    results, actions, observations, products, _ = evaluate_with_differences(invoice, source, choices)
    return results, actions, observations, products


def recipient_warning(invoice):
    supplied = str(invoice.get('recipient') or '').strip()
    if destination_branch(supplied):
        return ''
    warning = 'Destinatário da NF-e não reconhecido. Confira se selecionou o XML correto.'
    return f'{warning} CNPJ informado no XML: {supplied}.' if supplied else warning + ' CNPJ ausente no XML.'


def internal_transfer_warning(invoice):
    origin = destination_branch(invoice.get('cnpj'))
    if not origin:
        return ''
    destination = destination_branch(invoice.get('recipient')) or 'destino desconhecido'
    return (f'NF-e de transferência interna da Syma ({origin} → {destination}). '
            'Este aplicativo confere apenas compras de fornecedores externos.')


def invoice_title(invoice):
    title = f'NF-e {invoice["number"]}'
    branch = destination_branch(invoice.get('recipient'))
    return ('title', f'{title} · {branch}' if branch else title)


def evaluate_with_differences(invoice, source, choices=None):
    if warning := recipient_warning(invoice):
        return ([(item, '', 'Destinatário não reconhecido', []) for item in invoice['items']],
                [], [warning], {}, [])
    choices = choices or {}
    expected = source.get('invoice_key')
    if expected and expected != invoice['key']:
        raise ValueError('A captura de pedidos é de outra NF-e.')
    supplied_cnpj = cnpj(source.get('supplier_cnpj'))
    if supplied_cnpj and supplied_cnpj != cnpj(invoice['cnpj']):
        raise ValueError('O CNPJ do fornecedor da captura difere do XML.')
    if (source.get('complete') is not True or not supplied_cnpj or
            (not expected and source.get('kind') != 'order_export')):
        return ([(item, '', 'Consulta incompleta', []) for item in invoice['items']],
                [], ['Confirme a origem dos pedidos, a chave da nota ou a seleção explícita da exportação, e o CNPJ.'], {}, [])
    orders = [{**o, "items": group_order_items(o["items"])} for o in source["orders"]]
    products = {p['sku']: p for p in source.get('products', [])}
    indexed = defaultdict(list)
    codes = defaultdict(set)
    catalog_codes = defaultdict(set)
    supplier_codes = defaultdict(set)
    order_references = defaultdict(set)
    declared_models = defaultdict(set)
    description_models = defaultdict(set)
    homoglyph_models = defaultdict(set)
    mentioned_models = defaultdict(set)
    compatibility_models = defaultdict(set)
    compact_models = defaultdict(set)
    order_ids = set()
    for product in products.values():
        if gtin(product.get('gtin')):
            catalog_codes[product['sku']].add(gtin(product['gtin']))
            codes[product['sku']].update(catalog_codes[product['sku']])
        supplier_codes[product['sku']].update(product.get('supplier_codes', []))
    for order in orders:
        if order['id'] in order_ids:
            raise ValueError(f"Pedido {order['id']} repetido. Selecione somente uma exportação dele.")
        order_ids.add(order['id'])
        if order.get('supplier_cnpj') and cnpj(order['supplier_cnpj']) != supplied_cnpj:
            raise ValueError(f"CNPJ divergente no pedido {order['id']}.")
        for row in order['items']:
            sku = row['sku']
            products.setdefault(sku, row)
            indexed[sku].append((order, row))
            if gtin(row.get('gtin')):
                codes[sku].add(gtin(row['gtin']))
            supplier_codes[sku].update(row.get('supplier_codes', []))
            reference = str(row.get('reference') or '').strip().upper()
            if reference:
                order_references[reference].add(sku)
            title_num_ref = re.search(r'\s+-\s*([0-9]{6,12})\s*$', row['name'].upper())
            if title_num_ref:
                order_references[title_num_ref[1]].add(sku)
            own_models = own_model_tokens(row['name'])
            linkable_own = linkable_model_tokens(row['name'], own_models)
            for model in linkable_own:
                description_models[model].add(sku)
                if key := homoglyph_model_key(model):
                    homoglyph_models[key].add(sku)
                if ckey := compact_model_key(model):
                    compact_models[ckey].add(sku)
            for model in model_tokens(row['name']):
                mentioned_models[model].add(sku)
                if model not in own_models:
                    compatibility_models[model].add(sku)
            for model in linkable_model_tokens(row['name'], declared_product_models(row)):
                declared_models[model].add(sku)
                if key := homoglyph_model_key(model):
                    homoglyph_models[key].add(sku)
                if ckey := compact_model_key(model):
                    compact_models[ckey].add(sku)
    destination = destination_branch(invoice.get('recipient'))
    results, actions, observations, provisional = [], [], [], []
    holds = set()
    hold_all = False
    applied = defaultdict(Decimal)
    used = set()
    for item in invoice['items']:
        code = gtin(item['gtin'])
        if invalid_invoice_gtin(item):
            observations.append(f'Item {item["line"]} · Código de barras inválido na NF-e: {item["gtin"]}.')
        barcode = {sku for sku, values in codes.items() if code and code in values}
        supplier = {sku for sku, values in supplier_codes.items() if item['code'] and item['code'] in values}
        model = SUPPLIER_PRODUCT_MODELS.get((supplied_cnpj, item['code'].strip().upper()))
        model_skus = set()
        if model:
            model_skus = {sku for sku, entries in indexed.items() for _, row in entries
                          if (str(row.get('reference') or '').strip().upper() == model or
                              re.search(rf'\s+-\s*{re.escape(model)}\s*$', row['name'], re.I))}
        reference = order_references.get(confirmed_description_reference(
            {**item, 'name': without_compatibility(item['name'])}), set())
        if PACK_TOKEN.fullmatch(item['code'].strip().upper()):
            reference = set()
        exact_model_skus = set()
        linkable_fiscal = linkable_model_tokens(item['name'])
        if not code:
            invoice_code = item['code'].strip().upper()
            if invoice_code in model_tokens(invoice_code):
                exact_model_skus.update(order_references.get(invoice_code, ()))
                exact_model_skus.update(description_models.get(invoice_code, ()))
                if not exact_model_skus and (key := homoglyph_model_key(invoice_code)):
                    exact_model_skus.update(homoglyph_models.get(key, ()))
                if not exact_model_skus and (ckey := compact_model_key(invoice_code)):
                    exact_model_skus.update(compact_models.get(ckey, ()))
            elif num_ref := numeric_supplier_reference(item):
                exact_model_skus.update(order_references.get(num_ref, ()))
            for matched_ref in extract_exact_order_ref_matches(item['name'], order_references.keys()):
                exact_model_skus.update(order_references[matched_ref])
            for invoice_model in linkable_fiscal:
                matched = declared_models.get(invoice_model, set()) | description_models.get(invoice_model, set())
                if not matched and (key := homoglyph_model_key(invoice_model)):
                    matched = homoglyph_models.get(key, set())
                if not matched and (ckey := compact_model_key(invoice_model)):
                    matched = compact_models.get(ckey, set())
                exact_model_skus.update(matched)
        elif not barcode:
            invoice_code = item['code'].strip().upper()
            if (len(invoice_code) >= 5 and not PACK_TOKEN.fullmatch(invoice_code)
                    and not SPECIFICATION_TOKEN.fullmatch(invoice_code)
                    and sum(c.isalpha() for c in invoice_code) >= 2
                    and (any(c.isdigit() for c in invoice_code)
                         or re.fullmatch(r'[A-Z]{4,}-(?:BR|BZ)', invoice_code))):
                for candidate_sku in order_references.get(invoice_code, ()):
                    if not codes[candidate_sku]:
                        exact_model_skus.add(candidate_sku)
            for invoice_model in linkable_fiscal:
                matched = declared_models.get(invoice_model, set()) | description_models.get(invoice_model, set())
                if not matched and (key := homoglyph_model_key(invoice_model)):
                    matched = homoglyph_models.get(key, set())
                if not matched and (ckey := compact_model_key(invoice_model)):
                    matched = compact_models.get(ckey, set())
                for candidate_sku in matched:
                    if not codes[candidate_sku]:
                        exact_model_skus.add(candidate_sku)
        reference = reference | model_skus | exact_model_skus
        evidence_skus = barcode | supplier | reference
        identifiers = supplier & reference if supplier and reference else supplier | reference
        identifier_conflict = bool(supplier and reference and not identifiers)
        conflicts = {sku for sku in identifiers if code and codes[sku] and code not in codes[sku]}
        verified = (barcode & identifiers if barcode and identifiers else barcode | identifiers) - conflicts
        selection = sorted(evidence_skus) if evidence_skus else candidates(item, products)
        if not evidence_skus:
            fiscal_models = invoice_models(item)
            similar_models = {sku for ordered, skus in declared_models.items()
                              if any(suffix_difference(fiscal, ordered) for fiscal in fiscal_models)
                              for sku in skus}
            all_fiscal_models = model_tokens(item['name'])
            fiscal_subject_models = own_model_tokens(item['name'])
            compatibility_candidates = {sku for model in all_fiscal_models | fiscal_models
                                        for sku in compatibility_models.get(model, ())}
            compatibility_candidates.update(sku for model in all_fiscal_models - fiscal_subject_models
                                            for sku in mentioned_models.get(model, ()))
            selection = sorted(set(selection) | similar_models | compatibility_candidates)
        sku = next(iter(verified)) if len(verified) == 1 and not conflicts and not identifier_conflict else ''
        chosen_order, chosen_sku = choices.get(item['line'], ('', ''))
        manual_choice = bool(chosen_sku and any(o['id'] == chosen_order for o, _ in indexed[chosen_sku]))
        if manual_choice:
            sku = chosen_sku
        if not sku:
            if identifier_conflict:
                status = 'Código do fornecedor e referência apontam para SKUs diferentes'
            elif conflicts:
                status = 'Código de barras conflitante'
            else:
                status = 'Verificar SKU' if selection else 'Item não localizado nos pedidos consultados'
            if evidence_skus:
                holds.update(evidence_skus)
            else:
                hold_all = True
            if selection:
                observations.append(f'Item {item["line"]} · SKUs para revisar: {", ".join(selection)}.')
            results.append((item, '', status, selection))
            continue
        options = indexed[sku]
        if manual_choice:
            options = [(o, r) for o, r in options if o['id'] == chosen_order]
        if len(options) > 1:
            holds.add(sku)
            order_numbers = sorted({o['id'] for o, _ in options})
            if len(order_numbers) == 1:
                used.add(order_numbers[0])
                item = {**item, 'matched_order': order_numbers[0]}
                status = 'Linhas do pedido não equivalentes'
                observations.append(f'Item {item["line"]} · SKU {sku} no pedido {order_numbers[0]}. '
                                    'As linhas têm unidades ou dados de produto diferentes, ou a unidade está ausente. '
                                    'Confirme as linhas na exportação antes de concluir o saldo.')
            else:
                status = 'Verificar pedido'
                item = {**item, 'candidate_orders': order_numbers}
                observations.append(f'Item {item["line"]} · SKU {sku} aparece nos pedidos '
                                    f'{", ".join(order_numbers)}.')
        elif not options:
            status = 'Item não localizado nos pedidos consultados'
        else:
            order, row = options[0]
            order_gtin = gtin(row.get('gtin'))
            differences = [] if manual_choice else product_conflicts(
                item, row, sku in barcode, model if sku in model_skus else '', sku in supplier)
            amount = units_in_order(item, row.get('unit'))
            if code and order_gtin and code != order_gtin:
                holds.add(sku)
                status = 'Código de barras conflitante'
                observations.append(f'Item {item["line"]} · código de barras da NF-e difere do código de barras '
                                    f'do SKU {sku} no pedido {order["id"]}.')
            elif differences:
                holds.add(sku)
                label = 'Verificar SKU' if any(reason.startswith(('produto', 'modelo'))
                                               for reason in differences) else 'Variante divergente'
                status = label + ' · ' + ', '.join(differences)
                observations.append(f'Item {item["line"]} · {status} no SKU {sku} do pedido {order["id"]}.')
                results.append((item, '', status, selection))
                continue
            elif amount is None:
                used.add(order['id'])
                item = {**item, 'matched_order': order['id'], 'matched_row': row}
                holds.add(sku)
                status = 'Verificar embalagem' if row.get('unit') else 'Unidade do pedido ausente'
                observations.append(f'SKU {sku} · NF-e em {item["unit"]}, pedido {order["id"]} '
                                    f'em {row.get("unit") or "unidade não informada"}.')
            else:
                status = f'Vinculado ao pedido {order["id"]}'
                evidence = []
                if manual_choice:
                    evidence.append('revisão manual')
                else:
                    if code and code == gtin(row.get('gtin')):
                        evidence.append('código de barras do pedido')
                    elif code and code in catalog_codes[sku]:
                        evidence.append('código de barras do catálogo')
                    elif code and sku in barcode:
                        evidence.append('código de barras de outra linha do SKU na captura')
                    if sku in supplier:
                        evidence.append('código do fornecedor')
                    if sku in model_skus:
                        evidence.append(f'modelo {model} associado ao código do fornecedor')
                    elif sku in exact_model_skus:
                        evidence.append('modelo ou referência exata em comum')
                    elif sku in reference:
                        evidence.append('referência do pedido confirmada no código e na descrição da NF-e')
                item = {**item, 'matched_order': order['id'],
                        'link': {'row': row, 'quantity': amount, 'evidence': ' + '.join(evidence)}}
        results.append((item, sku, status, []))
    linked_groups = defaultdict(list)
    for index, (item, sku, _, _) in enumerate(results):
        if 'link' in item:
            linked_groups[item['matched_order'], sku].append(index)
    for (order_id, sku), indices in linked_groups.items():
        if conflicting_invoice_lines([results[index][0] for index in indices]):
            holds.add(sku)
            for index in indices:
                item = results[index][0]
                results[index] = (item, sku, 'Verificar SKU · linhas da NF-e divergentes', [])
                item['matched_row'] = item.pop('link')['row']
            continue
        used.add(order_id)
        applied[order_id, sku] = sum(results[index][0]['link']['quantity'] for index in indices)
    unmatched = any(not item.get('matched_order') for item, _, _, _ in results)
    if hold_all:
        observations.append('Saldos suspensos. Há item sem identificação suficiente para determinar quais pedidos ele afeta.')
    elif unmatched:
        observations.append('Saldos suspensos. Há itens da NF-e sem pedido confirmado.')
    orders_with_quantities = {order_id for order_id, _ in applied}
    known_branches = set(DESTINATION_BRANCHES.values()) | {'TODAS'}
    for order in orders:
        order_id = order['id']
        if order_id not in used:
            continue
        branch = text_key(order.get('branch') or '')
        if not destination or not branch:
            actions.append(('Verificar filial', order_id, '', '', 'Confira a empresa do pedido e o destinatário da NF-e.'))
        elif branch not in known_branches:
            actions.append(('Conferir filial', order_id, '', '', f'Confira a empresa do pedido no Intersig. Destino da NF-e: {destination}.'))
        elif branch not in (text_key(destination), 'TODAS'):
            actions.append(('Corrigir filial', order_id, '', '', f"{order['branch']} → {destination}"))
        if hold_all or order_id not in orders_with_quantities:
            continue
        counts = Counter(row['sku'] for row in order['items'])
        for row in order['items']:
            sku = row['sku']
            if counts[sku] > 1 or sku in holds or not unit_key(row.get('unit')):
                continue
            delta = finite_quantity(row['qty'], sku) - applied[(order_id, sku)]
            if not delta:
                continue
            unit = row['unit'].strip()
            if unmatched:
                provisional.append(QuantityDifference(order_id, sku, delta, unit))
            else:
                action = 'Deixar em aberto' if delta > 0 else 'Adicionar ao pedido'
                actions.append((action, order_id, sku, f'{abs(delta):f} {unit}', row['name']))
    return results, actions, observations, products, provisional


def report(invoice, source, choices=None):
    warnings = invoice_warnings(invoice)
    if warning := recipient_warning(invoice):
        return [invoice_title(invoice)] + warnings + [('action', warning)]
    results, actions, notes, _, provisional = evaluate_with_differences(invoice, source, choices)
    if results and results[0][2] == 'Consulta incompleta':
        details = source.get('catalog_notes') or notes
        return [('title', f'NF-e {invoice["number"]}')] + warnings + [('heading', 'Conferência incompleta')] + [
            ('body', detail) for detail in details]
    linked = defaultdict(list)
    pending = []
    for item, sku, status, selection in results:
        if status.startswith('Vinculado ao pedido '):
            linked[status.split()[-1]].append((item, sku))
        else:
            pending.append((item, sku, status, selection))
    all_held = any(note.startswith('Saldos suspensos.') for note in notes)
    count = len(source['orders'])
    blocks = [('title', f'NF-e {invoice["number"]} · {count} pedido(s) encontrado(s)')] + warnings
    if pending:
        blocks.append(('action', 'Há itens pendentes. Confira as orientações abaixo antes da entrada.'))
    for order in source['orders']:
        number = order['id']
        blocks.append(('heading', f'Pedido {number} · {len(order["items"])} item(ns) · {order.get("branch") or "filial não informada"}'))
        by_sku = {row['sku']: row for row in order['items']}
        if not linked[number] and not any(sku in by_sku for _, sku, _, _ in pending):
            blocks.append(('action', 'Sem vínculo confirmado com os itens da NF-e.'))
            for row in order['items'][:3]:
                qty = format(finite_quantity(row['qty'], row['sku']).normalize(), 'f')
                unit = row.get('unit') or 'unidade ausente'
                blocks.append(('body', f'{qty} {unit} · SKU {row["sku"]} · {row["name"]}'))
            if len(order['items']) > 3:
                blocks.append(('note', f'Mais {len(order["items"]) - 3} item(ns) registrados no pedido.'))
        for item, sku in linked[number]:
            link = item['link']
            row = link['row']
            blocks.append(('body', f'{item["name"]} · SKU {sku} · {link["evidence"]}\n'
                           f'NF-e {item["qty"]:f} {item["unit"]} · Pedido {row["qty"]} {row["unit"]}'))
            if row['line_count'] > 1:
                blocks.append(('note', f'{row["line_count"]} linhas equivalentes somadas.'))
            if invalid_invoice_gtin(item):
                blocks.append(('action', f'Código de barras inválido na NF-e · item {item["line"]} · {item["gtin"]}.'))
            if item.get('order'):
                blocks.append(('note', f'Referência informada na NF-e (xPed) · {item["order"]}'))
            matched_row = item.get('matched_row') or item.get('link', {}).get('row')
            if matched_row:
                blocks.extend(model_warnings(item, matched_row))
            conversion = conversion_note(item, sku)
            if conversion:
                blocks.append(('note', conversion))
        if not destination_branch(invoice.get('recipient')) and not any(
                a[0]=='Verificar filial' and a[1]==number for a in actions):
            blocks.append(('action', 'Verificar filial · Confirme a empresa do pedido e o destinatário da NF-e.'))
        for action, target, sku, qty, detail in actions:
            if target != number:
                continue
            if sku:
                amount, unit = qty.split(' ', 1)
                blocks.append(('action', f'{action} · {format(Decimal(amount).normalize(), "f")} {unit} do SKU {sku}.'))
            else:
                blocks.append(('action', f'{action} · {detail}'))
        blocks.extend(('note', provisional_note(difference)) for difference in provisional
                      if difference.order == number)
        affected = [(item, sku, status, selection) for item, sku, status, selection in pending
                    if (sku and sku in by_sku) or set(selection).intersection(by_sku) or
                    (not sku and not selection)]
        unresolved_skus = [sku for sku, count in Counter(
            row['sku'] for row in group_order_items(order['items'])).items() if count > 1]
        if unresolved_skus:
            blocks.append(('action', 'Saldo pendente para SKU(s) com linhas não equivalentes · '
                           + ', '.join(unresolved_skus) + '.'))
        if all_held:
            blocks.append(('action', 'Saldo pendente até identificar os itens sem vínculo.'))
        elif affected:
            lines = ', '.join(item['line'] for item, _, _, _ in affected)
            blocks.append(('action', f'Conferência pendente · revise os itens {lines} da NF-e.'))
        elif any(invalid_invoice_gtin(item) for item, _ in linked[number]):
            blocks.append(('action', 'Conferência com ressalva · revise o código de barras inválido da NF-e.'))
        elif linked[number] and not pending and not unresolved_skus and all(unit_key(row.get('unit')) for row in order['items']) and not any(a[1] == number and a[2] for a in actions):
            blocks.append(('body', 'Quantidades conferidas.'))
    if pending:
        blocks.append(('heading', 'Itens da nota a verificar'))
    for item, sku, status, selection in pending:
        choices_text = f' · SKU {sku}' if sku else ''
        blocks.append(('action', f'Item {item["line"]} · {status}{choices_text}'))
        blocks.append(('body', f'{item["qty"]:f} {item["unit"]} · {item["name"]}\n'
                       f'Cód. fornecedor {item["code"]} · código de barras {item["gtin"] or "ausente"}'))
        blocks.extend(candidate_blocks(selection, source['orders'], item))
        if invalid_invoice_gtin(item):
            blocks.append(('action', f'Código de barras inválido na NF-e · {item["gtin"]}.'))
        if item.get('order'):
            blocks.append(('note', f'Referência informada na NF-e (xPed) · {item["order"]}'))
    notes = notes + source.get('catalog_notes', [])
    if notes:
        blocks.append(('heading', 'Observações'))
        blocks.extend(('note', note) for note in notes)
    return blocks



def short_quantity(value):
    return format(Decimal(value).normalize(), 'f').replace('.', ',')


def conversion_note(item, sku):
    link = item.get('link')
    if not link:
        return None
    source_unit = unit_key(item['unit'])
    order_unit = unit_key(link['row']['unit'])
    if source_unit == order_unit:
        return None
    converted = link['quantity']
    factor = short_quantity(converted / item['qty'])
    return (f'Conversão · SKU {sku} · {short_quantity(item["qty"])} {source_unit} × '
            f'{factor} {order_unit}/{source_unit} = {short_quantity(converted)} {order_unit}. '
            f'Fator {source_unit}/{factor} na descrição da NF-e.')


def provisional_note(difference):
    direction = 'vieram a menos' if difference.delta > 0 else 'vieram a mais'
    amount = short_quantity(abs(difference.delta))
    return f'Diferença provisória · SKU {difference.sku} · {amount} {difference.unit} {direction}.'


def order_action(action, order_rows):
    label, _, sku, qty, detail = action
    if not sku:
        wording = 'Ajustar empresa' if label == 'Corrigir filial' else label
        return f'{wording} · {detail}'
    number, unit = qty.split(' ', 1)
    amount = f'{short_quantity(number)} {unit}'
    if label == 'Adicionar ao pedido':
        current = order_rows[sku]['qty']
        target = current + Decimal(number)
        return (f'Ajustar quantidade · SKU {sku} de {short_quantity(current)} para '
                f'{short_quantity(target)} {unit} · {detail}. Vieram {amount} a mais.')
    return f'Deixar em aberto · {amount} do SKU {sku} · {detail}.'


def pending_action(item, sku, status):
    name = f'{short_quantity(item["qty"])} {item["unit"]} · {item["name"]}'
    product = f'SKU {sku}' if sku else name
    if status == 'Verificar SKU · linhas da NF-e divergentes':
        return f'{status} · SKU {sku} · {name}'
    if status == 'Verificar pedido':
        return f'{status} · {product} · Pedidos candidatos: {", ".join(item["candidate_orders"])}.'
    if status in ('Verificar embalagem', 'Unidade do pedido ausente'):
        row = item['matched_row']
        unit = row.get('unit') or 'unidade ausente'
        return (f'Verificar unidade · {product} · NF-e {short_quantity(item["qty"])} {item["unit"]}'
                f' · Pedido {short_quantity(row["qty"])} {unit}.')
    if status == 'Item não localizado nos pedidos consultados':
        sku_label = f' · SKU {sku}' if sku else ''
        return f'{name}{sku_label} · {status}.'
    return f'{status} · {product}.'


def candidate_blocks(selection, orders, item):
    blocks = []
    seen = set()
    for order in orders:
        for row in order['items']:
            key = (order['id'], row['sku'], row.get('reference'), row['name'])
            if row['sku'] not in selection or key in seen:
                continue
            seen.add(key)
            reference = row.get('reference') or 'não informada'
            blocks.append(('body', f'Candidato · SKU {row["sku"]} · Ref. {reference} · '
                                   f'Pedido {order["id"]} · {row["name"]}'))
            blocks.extend(model_warnings(item, row, same_barcode=bool(gtin(item.get('gtin')) and gtin(item.get('gtin')) == gtin(row.get('gtin')))))
    return blocks


def invoice_description_reference(item):
    """Referência numérica em campo livre, usada apenas como indício na consulta."""
    match = re.match(r'^\s*([0-9]{5,12})\s+(?=\S)', item['name'])
    return match[1] if match else ''


def matches_product_reference(reference, item):
    if not reference:
        return False
    if reference == invoice_description_reference(item):
        return True
    # Um modelo completo pode estar no meio da descrição fiscal.
    if re.fullmatch(r'(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*[0-9])[A-Z0-9]{6,}', reference):
        return re.search(rf'(?<![A-Z0-9_-]){reference}(?![A-Z0-9_-])', item['name'].upper()) is not None
    return False


def related_products(order_item, invoice_items):
    order_gtin = gtin(order_item.get('gtin'))
    reference = text_key(order_item.get('reference') or '')
    models = declared_product_models(order_item)
    description_models = own_model_tokens(order_item['name'])
    identified, pending, similar = [], [], []
    for item in invoice_items:
        invoice_gtin = gtin(item['gtin'])
        invoice_ref = invoice_description_reference(item)
        same_barcode = bool(order_gtin and order_gtin == invoice_gtin)
        different_gtins = order_gtin and invoice_gtin and order_gtin != invoice_gtin
        supplier_code = item['code'].strip().upper()
        raw_reference = str(order_item.get('reference') or '').strip().upper()
        shared_reference = not PACK_TOKEN.fullmatch(raw_reference) and matches_product_reference(reference, item)
        all_order_models = linkable_model_tokens(order_item['name'], models | description_models)
        item_own_models = linkable_model_tokens(item['name'])
        same_model = not invoice_gtin and (
            supplier_code in all_order_models
            or bool(all_order_models & item_own_models)
            or any(is_strict_homoglyph_match(fm, om) or (
                compact_model_key(fm) and compact_model_key(fm) == compact_model_key(om)
            ) for fm in item_own_models for om in all_order_models)
        )
        if same_barcode or ((same_model or shared_reference) and not different_gtins):
            conflicts = product_conflicts(item, order_item, same_barcode)
            if conflicts:
                reason = ', '.join(conflicts)
                if shared_reference and not any(reason.startswith(('produto', 'modelo')) for reason in conflicts):
                    reason += ' · Referência em comum'
                pending.append((f'Verificar SKU · {reason}', item))
            else:
                identified.append(('mesmo código de barras' if same_barcode else 'Referência em comum', item))
            continue
        if any(not is_strict_homoglyph_match(f, o) for f, o, _ in model_differences(item, order_item)):
            pending.append(('Verificar SKU · modelo', item))
            continue
        fiscal_mentions = model_tokens(item['name'])
        order_mentions = model_tokens(order_item['name'])
        compatibility = ((fiscal_mentions - own_model_tokens(item['name'])) & order_mentions
                         or (order_mentions - description_models) & (fiscal_mentions | invoice_models(item)))
        if compatibility:
            pending.append(('Verificar SKU · modelo citado por compatibilidade', item))
            continue
        different_refs = reference and invoice_ref and reference != invoice_ref
        if (different_gtins or different_refs) and candidates(item, {order_item['sku']: order_item}):
            similar.append(item)
    if identified or pending:
        return identified + pending
    return [('Produto divergente', similar[0])] if len(similar) == 1 else []


def conflicting_invoice_lines(confirmed):
    # As quantidades são somadas nas linhas originais. Só a comparação usa representantes.
    representatives = {}
    for item in confirmed:
        key = (' '.join(item['name'].upper().split()), gtin(item['gtin']),
               item['code'].strip().upper(), unit_key(item['unit']))
        representatives.setdefault(key, item)
    distinct = list(representatives.values())
    for index, first in enumerate(distinct):
        for second in distinct[index + 1:]:
            a, b = gtin(first['gtin']), gtin(second['gtin'])
            if (a and b and a != b) or product_conflicts(first, second, bool(a and a == b)):
                return {item['line'] for item in confirmed}
    return set()


def group_related_invoice_lines(matches):
    # Agrupa apenas dentro de uma mesma linha de pedido já identificada.
    matches = list(matches)
    confirmed = [item for status, item in matches if not status.startswith(('Verificar SKU', 'Produto divergente'))]
    uncertain = conflicting_invoice_lines(confirmed)
    groups = {}
    for status, item in matches:
        if item['line'] in uncertain:
            status = 'Verificar SKU · linhas da NF-e divergentes'
        pending = status.startswith(('Verificar SKU', 'Produto divergente'))
        key = (item['line'] if pending else None, unit_key(item['unit']))
        if key not in groups:
            groups[key] = (status, dict(item, lines=[]))
        else:
            previous, combined = groups[key]
            combined['qty'] += item['qty']
            if previous != status:
                groups[key] = ('código de barras e referência', combined)
        groups[key][1]['lines'].append(item['line'])
    return groups.values()


def related_order_blocks(invoice, source, assigned_lines=()):
    related = source.get('related_orders', [])
    if not related:
        return [], set(), False
    if not invoice['key'] or source.get('invoice_key') != invoice['key']:
        raise ValueError('Os pedidos de outro estabelecimento são de outra NF-e.')

    def establishment(identity):
        value = cnpj(identity)
        return f'{value[8:12]}-{value[12:]}'

    invoice_items = [item for item in invoice['items'] if item['line'] not in assigned_lines]
    matches_by_order = []
    orders_by_line = defaultdict(dict)
    unreadable_orders = []
    for order in related:
        if supplier_relationship(invoice['cnpj'], order['supplier_cnpj']) != 'related':
            raise ValueError(f'O CNPJ do pedido {order["id"]} não pertence à mesma raiz da NF-e.')
        grouped = group_order_items(order['items'])
        products = [(row, related_products(row, invoice_items)) for row in grouped]
        for row, matches in products:
            for status, item in matches:
                if not status.startswith(('Produto divergente', 'Verificar SKU')):
                    orders_by_line[item['line']].setdefault(order['id'], set()).add(row['sku'])
        matches_by_order.append((order, products, Counter(row['sku'] for row in grouped)))
        if order.get('items_error'):
            unreadable_orders.append(order)

    blocks = []
    shown_lines = set()
    for item in invoice_items:
        options = orders_by_line[item['line']]
        if len(options) > 1:
            shown_lines.add(item['line'])
            skus = ', '.join(sorted({sku for matches in options.values() for sku in matches}))
            order_numbers = ', '.join(options)
            blocks.append(('action', f'Verificar pedido · SKU {skus} · {item["name"]}'
                                     f' · NF-e {short_quantity(item["qty"])} {item["unit"]}'
                                     f' · Pedidos candidatos: {order_numbers}. Confira o CNPJ do fornecedor.'))
    incompatible_lines = set()
    for order, products, sku_counts in matches_by_order:
        ambiguous = [item for item in invoice_items if len(orders_by_line[item['line']]) == 1
                     and len(orders_by_line[item['line']].get(order['id'], ())) > 1]
        incompatible = [(item, next(iter(skus))) for item in invoice_items
                        if len(orders_by_line[item['line']]) == 1
                        and len(skus := orders_by_line[item['line']].get(order['id'], ())) == 1
                        and sku_counts[next(iter(skus))] > 1]
        order_incompatible_lines = {item['line'] for item, _ in incompatible}
        incompatible_lines.update(order_incompatible_lines)
        products = [(row, status, item) for row, matches in products
                    for status, item in group_related_invoice_lines(
                        (status, item) for status, item in matches
                        if item['line'] not in order_incompatible_lines
                        and len(orders_by_line[item['line']]) <= 1
                        and len(orders_by_line[item['line']].get(order['id'], ())) <= 1
                        and (not status.startswith(('Produto divergente', 'Verificar SKU'))
                             or not orders_by_line[item['line']]))]
        if not products and not ambiguous and not incompatible:
            continue
        heading = f'Pedido {order["id"]} · {order["branch"]}'
        if products and not ambiguous and not incompatible and all(status == 'Produto divergente' for _, status, _ in products):
            heading += ' · produto divergente'
        blocks.append(('heading', heading))
        blocks.append(('action', f'Conferir CNPJ do fornecedor · NF-e {establishment(invoice["cnpj"])}'
                                 f' · pedido {establishment(order["supplier_cnpj"])}.'))
        for item, sku in incompatible:
            shown_lines.add(item['line'])
            blocks.append(('action', f'Linhas diferentes no pedido · SKU {sku} · '
                           f'NF-e {short_quantity(item["qty"])} {item["unit"]} · Verificar linhas.'))
        for item in ambiguous:
            shown_lines.add(item['line'])
            skus = sorted(orders_by_line[item['line']][order['id']])
            row_barcodes = {gtin(row.get('gtin')) for row in order['items'] if row['sku'] in skus}
            barcode = gtin(item['gtin'])
            cause = ('Mesmo código de barras em mais de um SKU' if barcode and row_barcodes == {barcode}
                     else 'Mais de um SKU corresponde ao item')
            blocks.append(('action', f'Verificar SKU · {cause} no pedido {order["id"]}. '
                           f'SKUs candidatos {", ".join(skus[:-1])} e {skus[-1]}. '
                           f'NF-e {short_quantity(item["qty"])} {item["unit"]} · {item["name"]}.'))
        for row, status, item in products:
            shown_lines.update(item['lines'])
            unit = row.get('unit') or 'unidade ausente'
            quantity = short_quantity(finite_quantity(row['qty'], row['sku']))
            if status == 'Produto divergente':
                blocks.append(('body', f'{status} · SKU {row["sku"]} · Ref. {row.get("reference") or "ausente"}'
                                       f' · {row["name"]} · {quantity} {unit}'))
                blocks.append(('body', f'NF-e {short_quantity(item["qty"])} {item["unit"]} · {item["name"]}'))
            elif status.startswith('Verificar SKU'):
                blocks.append(('action', f'{status} · candidato SKU {row["sku"]} · {row["name"]}. '
                               f'NF-e {short_quantity(item["qty"])} {item["unit"]} · {item["name"]}.'))
            else:
                blocks.append(('body', f'SKU {row["sku"]} · {item["name"]} · {status}.'))
            blocks.extend(model_warnings(item, row, same_barcode=bool(gtin(item.get('gtin')) and gtin(item.get('gtin')) == gtin(row.get('gtin')))))
            if status.startswith('Verificar SKU'):
                continue
            label = 'Conferir unidade' if unit_key(unit) != unit_key(item['unit']) else 'Quantidades'
            if label == 'Quantidades' and item['qty'] == row['qty']:
                continue
            blocks.append(('action' if label == 'Conferir unidade' else 'note',
                           f'{label} · NF-e {short_quantity(item["qty"])} {item["unit"]}'
                           f' · pedido {quantity} {unit}.'))
    unresolved = {item['line'] for item in invoice_items if not orders_by_line[item['line']]}
    if unreadable_orders and unresolved:
        blocks.append(('heading', 'Pedidos com itens sem conferência'))
        for order in unreadable_orders:
            blocks.append(('action', f'Pedido {order["id"]} · itens sem conferência no F7. {order["items_error"]}'))

    all_located = bool(invoice_items) and not incompatible_lines and all(
        sum(map(len, orders_by_line[item['line']].values())) == 1 for item in invoice_items)
    return blocks, shown_lines, all_located


def summary_report(invoice, source):
    title = invoice_title(invoice)
    warnings = invoice_warnings(invoice)
    if warning := recipient_warning(invoice):
        return [title] + warnings + [('action', warning)]
    if warning := internal_transfer_warning(invoice):
        return [title] + warnings + [('action', warning)]
    results, actions, notes, _, provisional = evaluate_with_differences(invoice, source)
    assigned_lines = {item['line'] for item, _, _, _ in results if item.get('matched_order')}
    related, shown_lines, all_located = related_order_blocks(invoice, source, assigned_lines)
    if results and results[0][2] == 'Consulta incompleta' and (source['orders'] or not source['complete']):
        if all_located and any(order.get('priority_unreadable') for order in
                               (*source['orders'], *source.get('related_orders', []))):
            return [title] + warnings + related
        pending = [('action', pending_action(item, '', 'Conferência pendente'))
                   for item in invoice['items'] if item['line'] not in shown_lines]
        return [title] + warnings + [('heading', 'Conferência incompleta')] + [
            ('body', detail) for detail in (source.get('catalog_notes') or notes)] + pending + related
    if not source['orders'] and not related:
        filters_text = (source.get('search_filters')
                        or 'aba Pedidos · empresa TODAS · busca por razão social/fantasia · período e status padrão da tela')
        LOGGER.info(
            'Nenhum pedido encontrado (NF-e %s). Filtros usados: %s. '
            'Isso não prova que o pedido não existe. No cadastro de produtos, use F7 e consulte Comprado (Pedidos de Compra).',
            invoice.get('number') or '?', filters_text,
        )
        return [title] + warnings + [('heading', 'Nenhum pedido encontrado para este fornecedor.')]
    if not source['orders']:
        results = [(item, '', 'Item não localizado nos pedidos consultados', ()) for item in invoice['items']]

    by_order = defaultdict(list)
    unmatched = []
    for item, sku, status, selection in results:
        order_id = item.get('matched_order')
        if order_id:
            by_order[order_id].append((item, sku, status))
        else:
            unmatched.append((item, sku, status, selection))
    blocks = [title] + warnings
    if not by_order and not related:
        if any(status == 'Verificar pedido' for _, _, status, _ in unmatched):
            blocks.append(('heading', 'Confirme o pedido dos SKUs que aparecem em mais de um pedido'))
        else:
            blocks.append(('heading', 'Nenhum pedido com itens da NF-e foi identificado'))
        if source.get('search_filters'):
            LOGGER.info('Nenhum pedido com itens da NF-e %s identificado. Filtros usados: %s.',
                        invoice.get('number') or '?', source['search_filters'])

    for order in source['orders']:
        number = order['id']
        if number not in by_order:
            continue
        branch = text_key(order.get('branch') or '')
        if branch not in set(DESTINATION_BRANCHES.values()) | {'TODAS'}:
            branch = 'empresa a conferir'
        blocks.append(('heading', f'Pedido {number} · {branch}'))
        order_actions = [action for action in actions if action[1] == number]
        grouped = group_order_items(order['items'])
        order_rows = {row['sku']: row for row in grouped}
        rows = by_order[number]
        order_model_warnings = []
        for item, sku, _ in rows:
            matched_row = item.get('matched_row') or item.get('link', {}).get('row')
            if matched_row:
                same_gtin = bool(gtin(item.get('gtin')) and gtin(item.get('gtin')) == gtin(matched_row.get('gtin')))
                item_model_warnings = model_warnings(item, matched_row, same_barcode=same_gtin)
                order_model_warnings.extend(item_model_warnings)
                blocks.extend(item_model_warnings)
                for fiscal, ordered, _ in model_differences(item, matched_row):
                    if is_strict_homoglyph_match(fiscal, ordered):
                        LOGGER.info(
                            'Homógrafo 0/O ou I/1 aceito no modelo (NF-e %s · pedido %s · SKU %s): NF-e %s vs pedido %s.',
                            invoice.get('number') or '?', number, sku or matched_row.get('sku', ''), fiscal, ordered,
                        )
            conversion = conversion_note(item, sku)
            if conversion:
                blocks.append(('note', conversion))
        blocks.extend(('action', order_action(action, order_rows)) for action in order_actions)
        blocks.extend(('note', provisional_note(difference)) for difference in provisional
                      if difference.order == number)
        pending = [(item, sku, status) for item, sku, status in rows if 'link' not in item]
        blocks.extend(('action', pending_action(*row)) for row in pending)
        invalid_gtins = [sku for item, sku, _ in rows if invalid_invoice_gtin(item)]
        if invalid_gtins:
            blocks.append(('action', 'Verificar código de barras da NF-e · SKU ' + ', '.join(dict.fromkeys(invalid_gtins)) + '.'))
        units_complete = all(unit_key(row.get('unit')) for row in grouped)
        repeated = sorted(sku for sku, count in Counter(row['sku'] for row in grouped).items() if count > 1)
        if repeated:
            blocks.append(('action', 'Revisar linhas diferentes no pedido · SKU ' + ', '.join(repeated) + '.'))
        if not pending and not unmatched and not invalid_gtins and not repeated and units_complete and not any(
                action[2] for action in order_actions):
            success_msg = (
                'Tudo certo.'
                if (not order_actions and not warnings and not order_model_warnings)
                else 'Quantidades conferem.'
            )
            blocks.append(('body', success_msg))
        elif not units_complete and not pending:
            blocks.append(('action', 'Verificar unidade dos produtos sem unidade informada no pedido.'))

    unmatched = [row for row in unmatched if row[0]['line'] not in shown_lines or row[1] or row[3]]
    incomplete = any(order.get('items_error') for order in source.get('related_orders', ()))
    if unmatched:
        blocks.append(('heading', 'Itens da NF-e sem pedido confirmado'))
        for item, sku, status, selection in unmatched:
            if incomplete and status == 'Item não localizado nos pedidos consultados':
                status = 'Conferência pendente no F7'
            blocks.append(('action', pending_action(item, sku, status)))
            blocks.extend(candidate_blocks(selection, source['orders'], item))
    return blocks + related


def failure_report(invoice, error):
    from diagnostico import registrar_evento

    message = str(error) or type(error).__name__
    blocks = [invoice_title(invoice)] + invoice_warnings(invoice)
    if isinstance(error, ValueError) and message.startswith((
            'Nenhum pedido apareceu com os filtros usados', 'Nenhum pedido apareceu em Pedidos',
            'Nenhum pedido encontrado', 'Os pedidos encontrados pelo nome têm CNPJ diferente',
            'Nenhum pedido do fornecedor foi confirmado')):
        LOGGER.info('Nenhum pedido encontrado (NF-e %s). Detalhe: %s', invoice.get('number') or '?', message)
        registrar_evento('consulta_pedidos', nivel='INFO', nfe=invoice.get('number') or '?', motivo=message)
        return blocks + [('heading', 'Nenhum pedido encontrado para este fornecedor.')]
    registrar_evento('conferencia_interrompida', nivel='ERROR', nfe=invoice.get('number') or '?', motivo=message)
    return blocks + [('heading', 'Conferência interrompida'), ('body', message)]


def reader_request(pid, invoice):
    from canal_leitor import limite_solicitacao

    data = {key: invoice.get(key, '') for key in ('key', 'supplier', 'fantasy', 'cnpj', 'recipient', 'total')}
    request = dict(pid=pid, invoice=data)
    if invoice['items']:
        data['products'] = [{key: item[key] for key in ('gtin', 'code', 'name', 'unit') if key in item}
                            for item in invoice['items']]
        if len(json.dumps(request, ensure_ascii=True)) > limite_solicitacao:
            del data['products']
    return request


def live_source(invoice, cancel=None, on_progress=None):
    if warning := recipient_warning(invoice):
        raise ValueError(warning)
    if warning := internal_transfer_warning(invoice):
        raise ValueError(warning)
    import subprocess
    import sys
    import tempfile
    from time import monotonic
    from origem_intersig import identificar_vendas

    if cancel is not None and cancel.is_set():
        raise ValueError('Consulta cancelada.')
    pid = identificar_vendas()
    request = reader_request(pid, invoice)
    with tempfile.TemporaryDirectory() as directory:
        result = Path(directory) / 'resultado.json'
        result.touch()
        payload = Path(directory) / 'entrada.json'
        payload.write_text(json.dumps(request['invoice'], ensure_ascii=False), encoding='utf-8')
        if cancel is not None and cancel.is_set():
            raise ValueError('Consulta cancelada.')
        reader = [sys.executable, '-I', '-B', '-X', 'utf8', str(ROOT / 'consultar_intersig.py'),
                  str(pid), str(payload), str(result)]
        errors = Path(directory) / 'leitor.log'
        with errors.open('wb') as stderr, subprocess.Popen(reader, stdout=subprocess.DEVNULL, stderr=stderr,
                              creationflags=subprocess.CREATE_NO_WINDOW) as worker:
            deadline = monotonic() + 120
            while True:
                try:
                    worker.wait(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    stopped = cancel is not None and cancel.is_set()
                    if stopped or monotonic() >= deadline:
                        worker.kill()
                        worker.wait()
                        raise ValueError('Consulta cancelada.' if stopped else
                                         'Tempo limite atingido. Verifique o Intersig e tente novamente.')
        if worker.returncode or not result.stat().st_size:
            lines = errors.read_text(encoding='utf-8', errors='replace').strip().splitlines()
            detail = lines[-1][:240] if lines else f'código de saída {worker.returncode}, sem resposta do leitor'
            raise ValueError(f'O leitor do Intersig encerrou sem concluir a consulta. Detalhe: {detail}.')
        data = json.loads(result.read_text(encoding='utf-8'))
        if data.get('admin_required'):
            from autorizacao_leitor import consulta_autorizada

            if cancel is not None and cancel.is_set():
                raise ValueError('Consulta cancelada.')
            return consulta_autorizada(request, cancel, on_progress)
        if 'error' in data:
            raise ValueError(data['error'])
        return data['source']


class App:
    def __init__(self, window):
        from interface_compras import PurchaseView

        self.window = window
        self.view = PurchaseView(window, self.open_xml, self.resume, self.cancel_query)
        self.button = self.view.button
        self.resume_button = self.view.resume_button
        self.cancel_button = self.view.cancel_button
        self.text = self.view.text
        self.loaded = None
        self.cancel = None
        self.closing = False
        window.protocol('WM_DELETE_WINDOW', self.close)

    def show(self, blocks):
        self.view.render(blocks, self.loaded, self.cancel is not None)

    def open_xml(self):
        path = filedialog.askopenfilename(filetypes=[('NF-e', '*.xml')])
        if path:
            self.start(Path(path))

    def start(self, path):
        try:
            invoice = read_invoice(path)
        except (OSError, ValueError, ET.ParseError) as error:
            messagebox.showerror('XML inválido', str(error))
            return
        self.loaded = invoice
        self.resume()

    def resume(self):
        if self.loaded is not None and self.cancel is None:
            if warning := (recipient_warning(self.loaded) or internal_transfer_warning(self.loaded)):
                self.show([invoice_title(self.loaded), ('action', warning)])
                self.resume_button.state(['disabled'])
                return
            self.query_orders(self.loaded)

    def query_orders(self, invoice):
        import queue
        import threading

        done = queue.Queue()
        progress = queue.Queue()
        cancel = threading.Event()
        self.cancel = cancel
        self.button.state(['disabled'])
        self.resume_button.state(['disabled'])
        self.cancel_button.state(['!disabled'])
        title = invoice_title(invoice)
        self.show([title, ('body', f'Buscando pedidos de {invoice["supplier"]} no Intersig…')])

        def work():
            try:
                source = live_source(invoice, cancel, progress.put)
                done.put(summary_report(invoice, source))
            except Exception as error:
                done.put(failure_report(invoice, error))

        def poll():
            try:
                blocks = done.get_nowait()
            except queue.Empty:
                message = None
                while not progress.empty():
                    message = progress.get_nowait()
                if message is not None and not cancel.is_set():
                    self.show([title, ('body', message)])
                self.window.after(100, poll)
                return
            self.cancel = None
            if self.closing:
                self.window.destroy()
                return
            self.show([title, ('body', 'Consulta cancelada.')] if cancel.is_set() else blocks)
            self.button.state(['!disabled'])
            self.resume_button.state(['!disabled'])
            self.cancel_button.state(['disabled'])

        threading.Thread(target=work, daemon=True).start()
        poll()

    def cancel_query(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel_button.state(['disabled'])

    def close(self):
        self.closing = True
        self.cancel_query()
        if self.cancel is None:
            self.window.destroy()


def _configure_diagnostic_log():
    from diagnostico import configurar_logger

    configurar_logger('conferencia')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('xml', nargs='?', type=Path)
    parser.add_argument('--pedidos', type=Path, nargs='+')
    parser.add_argument('--piloto', action='store_true')
    args = parser.parse_args()
    if args.xml and args.pedidos:
        invoice = read_invoice(args.xml)
        source = import_orders(args.pedidos, invoice)
        rows, actions, notes, _ = evaluate(invoice, source)
        print(json.dumps({'linhas': len(rows), 'vinculadas': sum(state.startswith('Vinculado')
              for _, _, state, _ in rows), 'acoes': actions, 'observacoes': notes}, ensure_ascii=True))
    else:
        _configure_diagnostic_log()
        window = tk.Tk()
        app = App(window)
        if args.xml and args.piloto:
            invoice = read_invoice(args.xml)
            source = json.loads((ROOT/'pedidos-acco-piloto.json').read_text(encoding='utf-8'))
            app.show([('note','Exemplo com pedidos capturados anteriormente.')] + summary_report(invoice, source))
        elif args.xml:
            app.start(args.xml)
        window.mainloop()
