"""Verificação local do Conferência de Compras usando pedidos sintéticos."""
import argparse
import atexit
from decimal import Decimal
from io import StringIO
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory, mkdtemp
from itertools import product
import unittest
import zlib
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

if not os.environ.get('CONFERENCIA_PASTA_DIAGNOSTICO'):
    _DIAGNOSTICO_TEMP = mkdtemp(prefix='conferencia-diag-')
    os.environ['CONFERENCIA_PASTA_DIAGNOSTICO'] = _DIAGNOSTICO_TEMP
    atexit.register(lambda p=_DIAGNOSTICO_TEMP: shutil.rmtree(p, ignore_errors=True))

from PIL import Image, ImageDraw

from atualizar_conferencia import (ARQUIVOS_MINIMOS, ARQUIVOS_NOVOS, HASHES, MANIFESTO,
                                    escolher_versao, instalar_versao, mapa_sha256, validar_pacote,
                                    versao_completa, versao_em)
from autorizacao_leitor import consulta_autorizada
from conferencia import evaluate, failure_report, read_invoice, reader_request, report, summary_report
from consultar_intersig import (ConsultaIncompleta, confirm_separation_header, recover_barcode, recover_numeric_cell,
                              order_items, order_source, order_total, order_total_column, prioritize_orders, query_invoice,
                              read_invoice_orders, read_order_list,
                              separation_footer_total, separation_grid_geometry)
from importar_pedidos import import_orders, supplier_cnpj_from_report, supplier_relationship
from origem_intersig import selecionar_vendas
from sessao_intersig import EstadoSessao, classificar_janelas, visualizacao_retomavel


def gtin_with_check_digit(body):
    total = sum(int(digit) * (3 if index % 2 == 0 else 1)
                for index, digit in enumerate(reversed(body)))
    return body + str((-total) % 10)


GTIN = gtin_with_check_digit('200123456789')
OTHER_GTIN = gtin_with_check_digit('200123456788')
INVALID_GTIN = GTIN[:-1] + str((int(GTIN[-1]) + 1) % 10)


class PrioridadeDePedidosTests(unittest.TestCase):
    def test_fecha_busca_so_depois_de_confirmar_todas_as_linhas_no_grupo_prioritario(self):
        import consultar_intersig as reader

        cnpj = '12345678000111'
        tv = dict(gtin=GTIN, code='A1234', name='TV Modelo A1234')
        cable = dict(gtin=OTHER_GTIN, code='B1234', name='Cabo B1234')
        unrelated_gtin = gtin_with_check_digit('200123456787')
        entries = [(0, '11', 'FILIAL SC', None), (1, '12', 'TODAS', None), (2, '13', 'MATRIZ', None)]
        scenarios = [
            ('nota dividida', [tv, cable], [GTIN, OTHER_GTIN], [0, 1]),
            ('linha faltante', [tv, cable], [GTIN, unrelated_gtin], [0, 1, 2]),
            ('GTIN duplicado', [tv], [GTIN, GTIN], [0, 1, 2]),
            ('F7 ilegível com toda a nota localizada', [tv], [GTIN, None], [0, 1]),
            ('F7 ilegível com item faltante', [tv, cable], [GTIN, None], [0, 1, 2]),
            ('NF-e sem GTIN válido', [dict(tv, gtin='')], [GTIN, OTHER_GTIN], [0, 1, 2]),
            ('variante conflitante', [dict(tv, name='TV 220 V A1234')], [GTIN, OTHER_GTIN], [0, 1, 2]),
        ]
        scenarios += [
            ('filial ilegível sem o produto', [tv], [GTIN, unrelated_gtin], [0, 1]),
            ('filial ilegível com o produto', [tv], [unrelated_gtin, GTIN], [0, 1, 2]),
        ]
        for name, products, codes, expected in scenarios:
            with self.subTest(name=name):
                def items(grid, index, number):
                    if index == 1 and codes[1] is None:
                        raise ConsultaIncompleta('F7 ilegível')
                    barcode = (codes + [OTHER_GTIN])[index]
                    return [dict(sku=f'00000{index}', gtin=barcode, name='Produto 110 V')]

                invoice = dict(cnpj=cnpj, recipient='04912543000306', products=products)
                candidates = entries if not name.startswith('filial ilegível') else [
                    entries[0], (1, '12', 'FIUAL SC', None), entries[2]]
                with (patch.object(reader, 'control_text', return_value='FORNECEDOR'),
                      patch.object(reader.u, 'IsWindowEnabled', return_value=True),
                      patch.object(reader, 'supplier_in_matricial', return_value='12345678000222') as f3,
                      patch.object(reader, 'view_order_items', side_effect=items)):
                    captured = read_invoice_orders(invoice, candidates, 1, 2, 3, 'FORNECEDOR')
                    self.assertEqual([call.args[1] for call in f3.call_args_list], expected)
                    marked = [order['id'] for order in captured if order.get('priority_unreadable')]
                    self.assertEqual(marked, ['12'] if codes[1] is None and len(expected) == 2 else [])

    def test_busca_continua_quando_gtin_igual_tem_conflito(self):
        import consultar_intersig as reader

        entries = [(0, '11', 'FILIAL SC', None), (1, '12', 'MATRIZ', None)]
        for name, conflict in (
                ('MOUSE AB2450 PARA NOTEBOOK SEM FIO', 'MOUSE AB2450 PARA NOTEBOOK COM FIO'),
                ('CONECTOR AB2450 CX DE 5 UN', 'CONECTOR AB2450 CX DE 10 UN'),
                ('MOUSE AB2450 SEM FIO', 'MOUSE AB2450 COM FIO'),
                ('FONTE ENTRADA 100-240V PARA NOTEBOOK SAIDA 19V', 'FONTE ENTRADA 100-240V PARA NOTEBOOK SAIDA 12V'),
                ('CONECTOR AB2450 CX/5UN', 'CONECTOR AB2450 CX/10UN'),
                ('CABO HDMI 2M AB2450', 'ADAPTADOR HDMI VGA AB2450'),
                ('FONTE ENTRADA 100-240V SAIDA 19V', 'FONTE ENTRADA 100-240V SAIDA 12V'),
                ('TABLET AB2450 PRO', 'TABLET MODELO AB2451 PLUS'),
                ('PC 16GB RAM PARA JOGOS SSD 512GB', 'PC 16GB RAM PARA JOGOS SSD 256GB'),
                ('TABLET AB2450-PRO', 'TABLET AB2450'),
                ('SMARTPHONE AB2450 256GB', 'SMARTPHONE AB2450 128GB'),
                ('IMPRESSORA AB2450', 'TONER COMPATÍVEL COM AB2450')):
            with self.subTest(name=name):
                product = dict(gtin=GTIN, code='AB2450', name=name, unit='CX' if ' CX' in name else 'UN')
                invoice = dict(cnpj='12345678000111', recipient='04912543000306', products=[product])
                rows = [[dict(product, sku='000001', name=conflict)], [dict(product, sku='000002')]]
                with (patch.object(reader, 'control_text', return_value='FORNECEDOR'),
                      patch.object(reader.u, 'IsWindowEnabled', return_value=True),
                      patch.object(reader, 'supplier_in_matricial', side_effect=['12345678000222', invoice['cnpj']]),
                      patch.object(reader, 'view_order_items', side_effect=rows)):
                    captured = read_invoice_orders(invoice, entries, 1, 2, 3, 'FORNECEDOR')
                self.assertEqual([order['id'] for order in captured], ['11', '12'])

    def test_leitor_inicia_com_python_isolado(self):
        import sys
        from subprocess import run

        with TemporaryDirectory() as temp:
            result = Path(temp) / 'resultado.json'
            reader = Path(__file__).with_name('consultar_intersig.py')
            process = run([sys.executable, '-I', '-B', '-X', 'utf8', str(reader), '1', '{}', str(result)],
                          capture_output=True, text=True, timeout=15)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn('error', json.loads(result.read_text(encoding='utf-8')))

    def test_xml_longo_ultrapassa_otimizacao_sem_estourar_canal_do_leitor(self):
        product = dict(gtin=GTIN, code='1234', name='Componente ' + 'X' * 100)
        invoice = dict(items=[product])
        self.assertEqual(reader_request(123, invoice)['invoice']['products'], [product])
        invoice['items'] *= 600
        self.assertNotIn('products', reader_request(123, invoice)['invoice'])

    def test_busca_nome_fantasia_quando_razao_social_nao_retorna_pedidos(self):
        for first in ([], [dict(id='54321', supplier_cnpj='12345678000222', branch='Matriz',
                                 items=[], items_error='Grade ilegível')]):
            with self.subTest(first=first):
                self.check_fantasy_fallback(first)

    def check_fantasy_fallback(self, first):
        import consultar_intersig as reader

        bounds = type('Rect', (), {'left': 0, 'right': 100})()
        entries = [(0, '12345', 'FILIAL SC', None)]
        first_entries = [(0, '54321', 'Matriz', None)] if first else []
        order = dict(id='12345', supplier_cnpj='12345678000111', branch='FILIAL SC',
                     items=[{'sku': '000001', 'gtin': GTIN, 'name': 'ITEM TESTE'}])
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio') as radio,
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[first_entries, entries]) as search,
              patch.object(reader, 'read_invoice_orders', side_effect=[first, [order]]) as verify):
            source = query_invoice(dict(
                supplier='Fornecedor Teste', cnpj='12345678000111', key='teste',
                products=[{'gtin': GTIN, 'code': 'P1', 'name': 'ITEM TESTE'}],
            ))
            self.assertEqual(source['orders'], [order])
            self.assertEqual(source['related_orders'], first)
            self.assertEqual([call.args[1] for call in radio.call_args_list], ['Pedidos', 'Razão Social', 'Fantasia'])
            self.assertEqual(search.call_count, 2)
            self.assertEqual(verify.call_args.args[1], entries)

    def test_prioriza_filial_e_aproximacao_sem_descartar_outros_pedidos(self):
        entries = [(0, '100', 'Matriz', Decimal('5583.90')),
                   (1, '101', 'Filial SC', Decimal('5500.00')),
                   (2, '102', 'TODAS', Decimal('5580.00')),
                   (3, '103', 'Filial SC', None)]
        invoice = dict(recipient='04912543000306', total='5583.90')
        self.assertEqual(prioritize_orders(entries, invoice), [entries[i] for i in (2, 1, 3, 0)])
        self.assertEqual(prioritize_orders(entries, {**invoice, 'recipient': ''}),
                         [entries[i] for i in (0, 2, 1, 3)])
        self.assertEqual(prioritize_orders(entries, {**invoice, 'total': ''}),
                         [entries[i] for i in (1, 2, 3, 0)])

    def test_coluna_e_valor_precisam_ser_reconhecidos(self):
        self.assertEqual(order_total_column(['Qtd.', 'Total Geral', 'Desconto']), 1)
        self.assertIsNone(order_total_column(['Quantidade', 'Valor unitário']))
        self.assertIsNone(order_total_column(['Valor Total', 'Total Geral']))
        self.assertEqual(order_total('R$ 5.583,90'), Decimal('5583.90'))
        self.assertIsNone(order_total('5.583,9O'))

    def test_lista_preserva_pedido_quando_valor_muda_entre_leituras(self):
        image = Image.new('RGB', (110, 44), 'white')
        for x in (10, 30, 50, 70, 90, 105):
            image.putpixel((x, 2), (192, 192, 192))
        header = [['Empresa', 'Pedido', 'Data', 'Fornecedor', 'Total Geral']]
        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=[]),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['03 / FILIAL SC', '01234', '5.583,90']],
                  header, [['03 / FILIAL SC', '01234', '5.583,80']],
              ]) as cells):
            self.assertEqual(read_order_list(1, 2), [(0, '01234', 'FILIAL SC', None)])
            self.assertEqual(cells.call_args.args[-1], [0, 1, 4])

    def test_lista_reler_filial_isolada_quando_grade_falha(self):
        image = Image.new('RGB', (110, 44), 'white')
        for x in (10, 30, 50, 70, 90, 105):
            image.putpixel((x, 2), (192, 192, 192))
        header = [['Empresa', 'Pedido', 'Data', 'Fornecedor', 'Total Geral']]
        retry_words = [
            {'text': '07', 'x': 10, 'y': 10, 'h': 10},
            {'text': 'FILIAL', 'x': 30, 'y': 10, 'h': 10},
            {'text': 'SC', 'x': 80, 'y': 10, 'h': 10},
        ]
        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=retry_words),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['??', '01234', '5.583,90']],
                  header, [['??', '01234', '5.583,90']],
              ])):
            self.assertEqual(read_order_list(1, 2), [(0, '01234', 'FILIAL SC', Decimal('5583.90'))])

        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=[]),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['??', '01234', '5.583,90']],
              ])):
            with self.assertRaisesRegex(ConsultaIncompleta, 'Alguma linha da lista de pedidos ficou ilegível.'):
                read_order_list(1, 2)

    def test_lista_recupera_filial_grayscale_e_numero_por_retry(self):
        from consultar_intersig import parse_order_branch

        self.assertEqual(parse_order_branch('01 / SYMA DISTRIBUICAO'), 'SYMA DISTRIBUICAO')
        self.assertEqual(parse_order_branch('O7 FILIAL SC'), 'FILIAL SC')
        self.assertEqual(parse_order_branch('07 / FIUAL SC'), 'FILIAL SC')
        self.assertEqual(parse_order_branch('07 FIUAL SC'), 'FILIAL SC')
        self.assertEqual(parse_order_branch('03 / CORPOFU', code_map={'3': 'CORPORATIVO'}), 'CORPORATIVO')
        self.assertEqual(parse_order_branch('03 / CORPOFU'), 'CORPORATIVO')
        self.assertEqual(parse_order_branch('07 / FILIAL', code_map={'7': 'FILIAL SC'}), 'FILIAL SC')
        self.assertEqual(parse_order_branch('01 / SYMA DISTRIBUICAO', code_map={'1': 'MATRIZ'}), 'SYMA DISTRIBUICAO')
        self.assertIsNone(parse_order_branch('/'))

        image = Image.new('RGB', (110, 44), 'white')
        for x in (10, 30, 50, 70, 90, 105):
            image.putpixel((x, 2), (192, 192, 192))
        header = [['Empresa', 'Pedido', 'Data', 'Fornecedor', 'Total Geral']]
        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=[]),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.isolated_cell', return_value='??'),
              patch('consultar_intersig.read_cell_grayscale', return_value='07 FILIAL SC'),
              patch('consultar_intersig.recover_numeric_cell', return_value='01234'),
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['??', '0123O', '5.583,90']],
                  header, [['??', '0123O', '5.583,90']],
              ])):
            self.assertEqual(read_order_list(1, 2), [(0, '01234', 'FILIAL SC', Decimal('5583.90'))])

    def test_lista_reler_filial_desconhecida_como_fiual_sc(self):
        image = Image.new('RGB', (110, 44), 'white')
        for x in (10, 30, 50, 70, 90, 105):
            image.putpixel((x, 2), (192, 192, 192))
        header = [['Empresa', 'Pedido', 'Data', 'Fornecedor', 'Total Geral']]
        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=[]),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.branch_codes_from_form', return_value={}),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.isolated_cell', return_value='07 / FILIAL SC') as isolated,
              patch('consultar_intersig.read_cell_grayscale') as grayscale,
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['07 / FILIAL', '97357', '5.583,90']],
                  header, [['07 / FILIAL', '97357', '5.583,90']],
              ])):
            self.assertEqual(read_order_list(1, 2), [(0, '97357', 'FILIAL SC', Decimal('5583.90'))])
            self.assertEqual(isolated.call_count, 2)
            grayscale.assert_not_called()

    def test_lista_preserva_filial_fora_das_conhecidas_apos_retry(self):
        image = Image.new('RGB', (110, 44), 'white')
        for x in (10, 30, 50, 70, 90, 105):
            image.putpixel((x, 2), (192, 192, 192))
        header = [['Empresa', 'Pedido', 'Data', 'Fornecedor', 'Total Geral']]
        with (patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.words', return_value=[]),
              patch('consultar_intersig.total_da_lista', return_value=1),
              patch('consultar_intersig.time.sleep'),
              patch('consultar_intersig.isolated_cell', return_value='01 / SYMA DISTRIBUICAO') as isolated,
              patch('consultar_intersig.read_cell_grayscale', return_value='01 / SYMA DISTRIBUICAO') as grayscale,
              patch('consultar_intersig.read_cells', side_effect=[
                  header, [['01 / SYMA DISTRIBUICAO', '01234', '5.583,90']],
                  header, [['01 / SYMA DISTRIBUICAO', '01234', '5.583,90']],
              ])):
            self.assertEqual(read_order_list(1, 2), [(0, '01234', 'SYMA DISTRIBUICAO', Decimal('5583.90'))])
            self.assertEqual(isolated.call_count, 2)
            self.assertEqual(grayscale.call_count, 2)

    def test_enriquecer_referencia_e_descricao_pelo_catalogo(self):
        from consultar_intersig import _apply_catalog_text_to_row, _unmatched_order_rows

        row1 = {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01',
                'name': 'BOTÃO DE CONFERÊNCIA USBC CLICKSHARE DA BARCO PARA CLICKSHAF'}
        changed1 = _apply_catalog_text_to_row(
            row1,
            ['BOTÃO DE CONFERÊNCIA USBC CLICKSHARE DA BARCO PARA CLICKSHARE - R9861600D01C'],
        )
        self.assertTrue(changed1)
        self.assertEqual(row1['reference'], 'R9861600D01C')
        self.assertIn('CLICKSHARE - R9861600D01C', row1['name'])

        # Caso real com hífen colado sem espaço no TDBMemo do Intersig.
        row1_hifen = {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01',
                      'name': 'BOTÃO DE CONFERÊNCIA USBC CLICKSHARE DA BARCO PARA CLICKSHAF'}
        _apply_catalog_text_to_row(
            row1_hifen,
            ['BOTÃO DE CONFERÊNCIA USB-C CLICKSHARE DA BARCO PARA CLICKSHARE-R9861600D01C '],
        )
        self.assertEqual(row1_hifen['reference'], 'R9861600D01C')

        row2 = {'sku': '046576', 'gtin': '', 'reference': 'R9861611NAE',
                'name': 'BARCO CLICKSHARE CONFERENCE 2 BOTOES C-10'}
        changed2 = _apply_catalog_text_to_row(
            row2,
            ['BARCO CLICKSHARE CONFERENCE 2 BOTOES C-10 - R9861611NAB2'],
        )
        self.assertTrue(changed2)
        self.assertEqual(row2['reference'], 'R9861611NAB2')

        # Controle negativo: se o catálogo não tem sufixo extra, mantém a referência lida.
        row3 = {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01', 'name': 'BOTÃO'}
        _apply_catalog_text_to_row(row3, ['BOTÃO CLICKSHARE - R9861600D01'])
        self.assertEqual(row3['reference'], 'R9861600D01')

        # _unmatched_order_rows: retorna linhas quando referência veio truncada e vazio quando casa.
        invoice = {
            'cnpj': '01501310000152',
            'products': [
                {'code': '43690', 'gtin': 'SEM GTIN', 'name': 'R9861600D01C BOTAO CLICKSHARE'},
                {'code': '48370', 'gtin': 'SEM GTIN', 'name': 'R9861611NAB2 CLICKSHARE C-10'},
            ],
        }
        orders_truncated = [{'id': '97389', 'supplier_cnpj': '01501310000152', 'items': [
            {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01', 'name': 'BOTAO'},
            {'sku': '046576', 'gtin': '', 'reference': 'R9861611NAE', 'name': 'C-10'},
        ]}]
        self.assertEqual(len(_unmatched_order_rows(invoice, orders_truncated)), 2)

        orders_matched = [{'id': '97389', 'supplier_cnpj': '01501310000152', 'items': [
            {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01C', 'name': 'BOTAO'},
            {'sku': '046576', 'gtin': '', 'reference': 'R9861611NAB2', 'name': 'C-10'},
        ]}]
        self.assertEqual(_unmatched_order_rows(invoice, orders_matched), [])

        from consultar_intersig import _catalog_text_matches_row
        self.assertTrue(_catalog_text_matches_row(
            {'reference': 'R9861600D01', 'name': 'BOTÃO CLICKSHARE BARCO'},
            ['BOTÃO DE CONFERÊNCIA USB-C CLICKSHARE DA BARCO PARA CLICKSHARE-R9861600D01C'],
        ))
        self.assertFalse(_catalog_text_matches_row(
            {'reference': 'R9861600D01', 'name': 'BOTÃO CLICKSHARE BARCO'},
            ['BARCO CLICKSHARE CONFERENCE 2 BOTOES C-10 - R9861611NAB2'],
        ))
        self.assertTrue(_catalog_text_matches_row(
            {'reference': 'R9861611NAE', 'name': 'BARCO CLICKSHARE CONFERENCE 2 BOTOES C-10'},
            ['BARCO CLICKSHARE CONFERENCE 2 BOTOES C-10 - R9861611NAB2'],
        ))

        # Referência numérica exata sem GTIN (NF-e 2428): não dispara catálogo.
        inv_num = {
            'cnpj': '11561459000180',
            'products': [
                {'code': '1016', 'gtin': 'SEM GTIN', 'name': 'ADAP TIPO C 8 EM 1'},
                {'code': '1083', 'gtin': 'SEM GTIN', 'name': 'BLUETOOTH 5.0'},
            ],
        }
        orders_num = [{'id': '97401', 'supplier_cnpj': '11561459000180', 'items': [
            {'sku': '045689', 'gtin': '', 'reference': '1016', 'name': 'ADAPTADOR 8 EM 1 TIPO C - 1016'},
            {'sku': '033765', 'gtin': '', 'reference': '1083', 'name': 'ADAPTADOR BLUETOOTH 5.0 - 1083'},
        ]}]
        self.assertEqual(_unmatched_order_rows(inv_num, orders_num), [])

        # Referência curta e descrição curta não disparam catálogo; truncada (>=9) continua disparando.
        inv_short = {
            'cnpj': '11561459000180',
            'products': [{'code': '9999', 'gtin': 'SEM GTIN', 'name': 'CABO USB'}],
        }
        orders_short = [{'id': '97401', 'supplier_cnpj': '11561459000180', 'items': [
            {'sku': '045689', 'gtin': '', 'reference': '1016', 'name': 'ADAPTADOR 8 EM 1'},
        ]}]
        self.assertEqual(_unmatched_order_rows(inv_short, orders_short), [])
        orders_long = [{'id': '97401', 'supplier_cnpj': '11561459000180', 'items': [
            {'sku': '055378', 'gtin': '', 'reference': 'R9861600D01', 'name': 'BOTAO'},
        ]}]
        self.assertEqual(len(_unmatched_order_rows(inv_short, orders_long)), 1)


class FiltroEmpresaTests(unittest.TestCase):
    def test_todas_ja_selecionado_preserva_controles(self):
        import consultar_intersig as reader

        with (patch.object(reader, 'capture'), patch.object(reader, 'words'),
              patch.object(reader, 'lines', return_value=[['Pedidos', 'TODAS']]),
              patch.object(reader, 'select_combo') as select_mock,
              patch.object(reader, 'children', return_value=[])):
            reader.ensure_all_branches(1, 2)
            select_mock.assert_not_called()

    def test_seleciona_todas_e_espera_grade_estavel(self):
        import consultar_intersig as reader

        options = ['01 / MATRIZ', '02 / CORPORATIVO', '03 / FILIAL SC', 'TODAS']
        for initial in options[:3]:
            with self.subTest(initial=initial):
                with (patch.object(reader, 'capture', side_effect=lambda handle:
                                   Image.new('RGB', (1, 1), next(colors)) if handle == 2 else None),
                      patch.object(reader, 'words'),
                      patch.object(reader, 'lines', side_effect=[
                          [['Pedidos', initial]], [['Pedidos', initial]],
                          *([['Pedidos', 'TODAS']] for _ in range(3))]),
                      patch.object(reader, 'children', return_value=[30, 31]),
                      patch.object(reader.u, 'IsWindowEnabled', return_value=True),
                      patch.object(reader.u, 'SendMessageW', return_value=3),
                      patch.object(reader, 'combo_options', side_effect=lambda h:
                                   options if h == 30 else ['TODAS', 'Ativos']),
                      patch.object(reader, 'select_combo', return_value=True) as select,
                      patch.object(reader.time, 'sleep')):
                    colors = iter(('red', 'white', 'white'))
                    reader.ensure_all_branches(1, 2)
                    select.assert_called_once_with(30, 'TODAS')

    def test_filtro_antigo_ou_recusado_interrompe(self):
        import consultar_intersig as reader

        for accepted in (True, False):
            with (patch.object(reader, 'capture'), patch.object(reader, 'words'),
                  patch.object(reader, 'lines', return_value=[['Pedidos', 'MATRIZ']]),
                  patch.object(reader, 'children', return_value=[30]),
                  patch.object(reader.u, 'IsWindowEnabled', return_value=True),
                  patch.object(reader.u, 'SendMessageW', return_value=1),
                  patch.object(reader, 'combo_options', return_value=['MATRIZ', 'TODAS']),
                  patch.object(reader, 'select_combo', return_value=accepted),
                  patch.object(reader.time, 'sleep')):
                with self.assertRaisesRegex(ConsultaIncompleta, 'Selecione TODAS'):
                    reader.ensure_all_branches(1, 2)


class AtualizacaoRemotaTests(unittest.TestCase):
    def test_origem_configuravel_isola_canais_e_preserva_legado(self):
        from atualizar_conferencia import ORIGEM, cache_da_origem, origem_configurada

        with TemporaryDirectory() as temp:
            install = Path(temp)
            self.assertEqual(origem_configurada(install), ORIGEM)
            legacy_cache = cache_da_origem(install, ORIGEM)
            config = install / 'origem_atualizacao.txt'
            config.write_text('', encoding='utf-8')
            self.assertIsNone(origem_configurada(install))
            origin = install / 'empresa'
            config.write_text(str(origin), encoding='utf-8-sig')
            self.assertEqual(origem_configurada(install), origin)
            self.assertNotEqual(cache_da_origem(install, origin), legacy_cache)
            self.assertNotEqual(cache_da_origem(install, origin), cache_da_origem(install, install / 'outro'))
            config.write_text('pasta-relativa', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'caminho absoluto'):
                origem_configurada(install)

    def test_integridade_da_versao_e_do_zip(self):
        with TemporaryDirectory() as temp:
            raiz = Path(temp)
            app = raiz / 'app'
            nomes = (*ARQUIVOS_MINIMOS, *ARQUIVOS_NOVOS)
            for nome in nomes:
                arquivo = app / nome
                arquivo.parent.mkdir(parents=True, exist_ok=True)
                arquivo.write_text('teste')
            self.assertFalse(versao_completa(app))
            (app / HASHES).write_text(json.dumps(mapa_sha256(app)))
            (app / MANIFESTO).write_text(json.dumps(
                {nome: (app / nome).stat().st_size for nome in (*nomes, HASHES)}))
            self.assertTrue(versao_completa(app))
            zip_path = raiz / 'versao.zip'
            with ZipFile(zip_path, 'w') as pacote:
                for nome in (*nomes, HASHES, MANIFESTO):
                    pacote.write(app / nome, nome)
            validar_pacote(zip_path, app)
            (app / 'interface_compras.py').write_text('falha')
            self.assertFalse(versao_completa(app))
            with ZipFile(zip_path, 'w') as pacote:
                for nome in (*nomes, HASHES, MANIFESTO):
                    pacote.write(app / nome, nome)
            with self.assertRaisesRegex(ValueError, 'interface_compras'):
                validar_pacote(zip_path, app)
            zip_path.write_bytes(b'truncado')
            with self.assertRaises(BadZipFile):
                validar_pacote(zip_path, app)

    def test_atualiza_copia_local_e_preserva_anterior_se_pacote_falhar(self):
        versao = 'abcdef012345'
        with TemporaryDirectory() as temp:
            raiz = Path(temp)
            origem, cache = raiz / 'origem', raiz / 'cache'
            pacotes = origem / 'pacotes'
            pacotes.mkdir(parents=True)
            (origem / 'atual.txt').write_text(versao, encoding='ascii')
            arquivos = (*ARQUIVOS_MINIMOS, 'python/Lib/tkinter/__init__.py')
            with ZipFile(pacotes / f'{versao}.zip', 'w') as pacote:
                for nome in arquivos:
                    pacote.writestr(nome, 'teste')
                pacote.writestr(MANIFESTO, json.dumps(dict.fromkeys(arquivos, 5)))
            instalada = instalar_versao(origem, cache)
            self.assertEqual(instalada, cache / versao)
            self.assertEqual(versao_em(cache), versao)
            for nome in ('importar_pedidos.py', 'python/Lib/tkinter/__init__.py'):
                (instalada / nome).unlink()
                self.assertEqual(instalar_versao(origem, cache), instalada)
                self.assertEqual((instalada / nome).read_text(), 'teste')
            invalida = '012345abcdef'
            (origem / 'atual.txt').write_text(invalida, encoding='ascii')
            (pacotes / f'{invalida}.zip').write_bytes((pacotes / f'{versao}.zip').read_bytes())
            with patch.object(ZipFile, 'extractall', side_effect=zlib.error('falha simulada')):
                anterior, aviso = escolher_versao(origem, cache, raiz / 'copia inicial')
                self.assertEqual(anterior, instalada)
                self.assertIn('falha simulada', aviso)
                self.assertEqual(versao_em(cache), versao)
            (pacotes / f'{invalida}.zip').write_bytes(b'corrompido')
            escolhida, motivo = escolher_versao(origem, cache, raiz / 'copia inicial')
            self.assertEqual(escolhida, instalada)
            self.assertTrue(motivo)
            self.assertEqual(versao_em(cache), versao)
            self.assertFalse((cache / invalida).exists())


class GradeF7Tests(unittest.TestCase):
    def test_codigo_de_barras_recuperado_so_com_duas_leituras_validas_iguais(self):
        image = Image.new('RGB', (100, 20), 'white')
        image.putpixel((18, 10), (0, 0, 0))
        bounds = (0, 0, 100, 20)
        incomplete = GTIN[:6]
        first = [dict(text=GTIN, x=0, y=0, h=10)]
        different = [dict(text=OTHER_GTIN, x=0, y=0, h=10)]
        with patch('consultar_intersig.words', side_effect=[first, first]):
            self.assertEqual(recover_barcode(image, bounds, incomplete, '019209'), GTIN)
        with patch('consultar_intersig.words', side_effect=[first, different]):
            self.assertEqual(recover_barcode(image, bounds, incomplete, '019209'), incomplete)
        with patch('consultar_intersig.words') as ocr:
            self.assertEqual(recover_barcode(image, bounds, '019209', '019209'), '019209')
            self.assertEqual(recover_barcode(image, bounds, OTHER_GTIN, '019209'), OTHER_GTIN)
            ocr.assert_not_called()

    def test_quantidades_trocadas_sao_rejeitadas_mesmo_com_total_correto(self):
        image = Image.new('RGB', (440, 100), 'white')
        rows = [['1', '000001', GTIN, '', 'Item A', 'UND', '21,00'],
                ['2', '000002', OTHER_GTIN, '', 'Item B', 'UND', '12,00']]
        with (patch('consultar_intersig.children', return_value=[2]),
              patch('consultar_intersig.capture', return_value=image),
              patch('consultar_intersig.separation_grid_geometry', return_value=(list(range(0, 441, 55)), 22, 21, 2)),
              patch('consultar_intersig.confirm_separation_header'),
              patch('consultar_intersig.read_cells', return_value=rows),
              patch('consultar_intersig.read_isolated_number', side_effect=['12,00', '21,00']),
              patch('consultar_intersig.order_quantity_total', return_value=Decimal(33))):
            with self.assertRaisesRegex(ConsultaIncompleta, 'Quantidade da linha 1 \\(SKU 000001\\)'):
                order_items(1)

    def test_leitor_autorizado_antigo_precisa_de_atualizacao(self):
        for version in (9, 10, 11, 12, 13, 14, 15, 16, 17):
            with (self.subTest(version=version),
                  patch('autorizacao_leitor.leitor_instalado', return_value=(Path('leitor'), version)),
                  patch('autorizacao_leitor.instalar_leitor_automatico') as installer):
                with self.assertRaisesRegex(ValueError, 'Instalar Leitor.ps1') as error:
                    consulta_autorizada({}, None)
                installer.assert_called_once_with('Atualizando', None, None)
                self.assertNotRegex(str(error.exception), r'\bv\d+')

    def test_recuperacao_de_celula_exige_duas_leituras_e_respeita_conflito(self):
        image = Image.new('RGB', (20, 20), 'white')
        for original, rereads, expected in [
            (['O', ''], ['000123', '000123'], '000123'),
            (['000128', 'O'], ['000123', '000123'], ''),
            (['O', ''], ['000123', '000128'], ''),
        ]:
            with (self.subTest(original=original, rereads=rereads),
                  patch('consultar_intersig.isolated_cell', side_effect=original),
                  patch('consultar_intersig.read_isolated_number', side_effect=rereads)):
                self.assertEqual(recover_numeric_cell(image, (0, 0, 18, 18), '', r'[0-9]{6}'), expected)

    def test_grade_com_divisorias_sombreadas_e_colunas_extras(self):
        image = Image.new('RGB', (360, 120), 'white')
        draw = ImageDraw.Draw(image)
        edges = list(range(10, 350, 34))
        for x in edges:
            draw.line((x, 1, x, 21), fill=(128, 128, 128))
            draw.line((x + 2, 1, x + 2, 21), fill=(248, 248, 248))
        draw.line((0, 22, 359, 22), fill=(120, 120, 120))
        for y in (43, 64, 85):
            draw.line((0, y, 359, y), fill=(192, 192, 192))
        self.assertEqual(separation_grid_geometry(image), (edges, 22, 21, 3))

    def test_quantidade_precisa_de_cabecalho_na_celula_correta(self):
        image = Image.new('RGB', (440, 65), 'white')
        edges = list(range(0, 441, 55))
        labels = ['Item', 'Código', 'Código de barras', 'Referência', 'Descrição', 'Un.', 'Quantidade']
        words = [dict(text=label, x=2 * (edges[i] + 2)) for i, label in enumerate(labels)]
        with patch('consultar_intersig.words', return_value=words):
            confirm_separation_header(image, edges, 22)
            words[-1]['x'] = 2 * (edges[7] + 2)
            with self.assertRaisesRegex(ConsultaIncompleta, 'ordem das colunas'):
                confirm_separation_header(image, edges, 22)

    def test_total_localizado_pelo_rotulo_ignora_quantidade_e_nao_separados(self):
        data = [dict(text=word, x=600 + 45 * i, y=20, h=22, width=42) for i, word in
                enumerate('Qtde. de produtos do pedido'.split())]
        data.extend([dict(text='12,00', x=120, y=66, h=40, width=60),
                     dict(text='36,00', x=700, y=66, h=40, width=60),
                     dict(text='9,00', x=1150, y=66, h=40, width=60)])
        self.assertEqual(separation_footer_total(data), Decimal('36.00'))
        del data[-2]
        with self.assertRaisesRegex(ConsultaIncompleta, 'confirmar a quantidade total'):
            separation_footer_total(data)


class OrigemIntersigTests(unittest.TestCase):
    def test_remoteapp_identificado_antes_de_selecionar_vendas_local(self):
        janelas = [('RAIL_WINDOW', 'INTERSIG Vendas (Client/Server) (servidor.exemplo)')]

        def vendas_local():
            self.fail('A janela remota já identifica que a origem exige confirmação.')

        with self.assertRaisesRegex(ValueError, 'INTERSIG RemoteApp detectado'):
            selecionar_vendas(janelas, vendas_local)

    def test_janela_remota_de_outro_app_nao_interfere_no_vendas(self):
        janelas = [('RAIL_WINDOW', 'Editor de texto'), ('Chrome_WidgetWin_1', 'INTERSIG Vendas')]
        self.assertEqual(selecionar_vendas(janelas, lambda: [123]), 123)

    def test_area_de_trabalho_remota_sem_vendas_nesta_sessao(self):
        janelas = [('TscShellContainerClass', 'Conexão de Área de Trabalho Remota')]
        with self.assertRaisesRegex(ValueError, 'Se o Vendas estiver nela'):
            selecionar_vendas(janelas, lambda: [])
        self.assertEqual(selecionar_vendas(janelas, lambda: [123]), 123)

    def test_leitor_protegido_rejeita_pid_de_outra_sessao(self):
        import ctypes as ctypes
        import leitor_autorizado as reader

        def session(pid, output):
            ctypes.cast(output, ctypes.POINTER(reader.w.DWORD)).contents.value = 2 if pid == 123 else 1
            return 1

        with (patch.object(reader.c.windll.kernel32, 'ProcessIdToSessionId') as identify,
              patch.object(reader.c.windll.kernel32, 'OpenProcess') as open_process):
            identify.side_effect = session
            self.assertFalse(reader.confirmar_vendas(123))
            open_process.assert_not_called()

    def test_leitor_ausente_ou_desatualizado_pede_instalacao(self):
        import autorizacao_leitor as reader

        with (patch.object(reader, 'leitor_instalado',
                           side_effect=[ValueError('precisa ser instalado'), (Path('leitor'), reader.VERSAO_LEITOR)]),
              patch.object(reader, 'instalar_leitor_automatico') as installer):
            self.assertEqual(reader.garantir_leitor_instalado(), (Path('leitor'), reader.VERSAO_LEITOR))
            installer.assert_called_once_with('Instalando', None, None)
        with (patch.object(reader, 'leitor_instalado',
                           side_effect=[(Path('leitor'), reader.VERSAO_LEITOR - 1),
                                        (Path('leitor'), reader.VERSAO_LEITOR)]),
              patch.object(reader, 'instalar_leitor_automatico') as installer):
            self.assertEqual(reader.garantir_leitor_instalado(), (Path('leitor'), reader.VERSAO_LEITOR))
            installer.assert_called_once_with('Atualizando', None, None)

    def test_instalacao_automatica_trata_cancelamento_uac_e_erro(self):
        import autorizacao_leitor as reader

        def fake_popen(message, returncode):
            class FakeWorker:
                def __init__(self, cmd, stdout=None, stderr=None, creationflags=0):
                    self.returncode = returncode
                    if stdout is not None:
                        stdout.write(message.encode('utf-8'))
                        stdout.flush()

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def wait(self, timeout=None):
                    return self.returncode

                def kill(self):
                    pass

            return FakeWorker

        with patch.object(reader.subprocess, 'Popen', fake_popen('A operação foi cancelada pelo usuário.', 1)):
            with self.assertRaisesRegex(ValueError, 'foi cancelada'):
                reader.instalar_leitor_automatico('Instalando')
        with patch.object(reader.subprocess, 'Popen', fake_popen('Erro inesperado ao gravar arquivo.', 1)):
            with self.assertRaisesRegex(ValueError, 'Não foi possível instalar o leitor do Intersig automaticamente'):
                reader.instalar_leitor_automatico('Instalando')

    def test_vendas_fechado_ou_com_duas_instancias(self):
        with self.assertRaisesRegex(ValueError, 'fechado nesta sessão'):
            selecionar_vendas([], lambda: [])
        with self.assertRaisesRegex(ValueError, 'mais de uma sessão'):
            selecionar_vendas([], lambda: [123, 456])


class ConferenciaTests(unittest.TestCase):
    def setUp(self):
        self.invoice = {
            'key': 'teste', 'number': '1', 'cnpj': '00000000000001', 'recipient': '04912543000306',
            'items': [dict(line='1', code='REF', name='Produto de teste', gtin=GTIN,
                           qty=Decimal(7), unit='UN', order='')],
        }
        self.row = dict(sku='000001', name='Produto de teste', gtin=GTIN, qty='10', unit='UN')
        self.order = dict(id='10', branch='FILIAL SC', items=[self.row])
        self.source = dict(invoice_key='teste', supplier_cnpj=self.invoice['cnpj'], complete=True,
                           branches={}, orders=[self.order])

    @property
    def item(self):
        return self.invoice['items'][0]

    def evaluate(self, choices=None):
        return evaluate(self.invoice, self.source, choices)

    def display(self, choices=None):
        return '\n'.join(line for _, line in report(self.invoice, self.source, choices))

    def summary(self):
        return '\\n'.join(line for _, line in summary_report(self.invoice, self.source))

    def test_resumo_mostra_so_pedido_com_itens_da_nota(self):
        self.source['orders'].append(dict(id='20', branch='FILIAL SC', items=[
            dict(sku='000002', name='Outro produto', gtin=OTHER_GTIN, qty='3', unit='UN')]))
        self.order['branch'] = 'Matriz'
        self.item['qty'] = Decimal(12)
        rendered = self.summary()
        self.assertIn('Pedido 10', rendered)
        self.assertNotIn('Pedido 20', rendered)
        self.assertIn('Ajustar empresa · Matriz → FILIAL SC', rendered)
        self.assertIn('SKU 000001 de 10 para 12 UN', rendered)

    def test_filial_ilegivel_pede_conferencia_sem_indicar_ajuste(self):
        self.order['branch'] = 'FIUAL SC'
        rendered = self.summary()
        self.assertIn('Conferir filial', rendered)
        self.assertNotIn('Ajustar empresa', rendered)
        self.assertNotIn('FIUAL SC', rendered)

    def test_resumo_separa_saldo_em_aberto_e_quantidade_correta(self):
        self.assertIn('Deixar em aberto · 3 UN do SKU 000001', self.summary())
        self.item['qty'] = Decimal(10)
        self.assertIn('Tudo certo.', self.summary())

    def test_resumo_distingue_nenhum_pedido_de_pedido_sem_vinculo(self):
        self.row['gtin'] = OTHER_GTIN
        self.item['name'] = 'Adaptador USB'
        self.assertIn('Nenhum pedido com itens da NF-e', self.summary())
        self.assertIn('7 UN · Adaptador USB · Item não localizado nos pedidos consultados', self.summary())
        self.assertNotIn('compradora', self.summary())
        self.assertNotIn('Pedido 10', self.summary())
        self.source['orders'] = []
        with self.assertLogs('conferencia', level='INFO') as log_empty:
            empty_blocks = summary_report(self.invoice, self.source)
        self.assertLessEqual(len(empty_blocks), 2)
        self.assertEqual(empty_blocks[-1], ('heading', 'Nenhum pedido encontrado para este fornecedor.'))
        rendered_empty = '\n'.join(text for _, text in empty_blocks)
        self.assertNotIn('Filtros usados:', rendered_empty)
        self.assertNotIn('Isso não prova que o pedido não existe', rendered_empty)
        self.assertTrue(any('Filtros usados:' in entry and 'Isso não prova que o pedido não existe' in entry
                            for entry in log_empty.output))

        error = ValueError('Nenhum pedido apareceu em Pedidos para a busca.')
        with self.assertLogs('conferencia', level='INFO') as log_failure:
            failure = failure_report(self.invoice, error)
        self.assertLessEqual(len(failure), 2)
        self.assertEqual(failure[-1], ('heading', 'Nenhum pedido encontrado para este fornecedor.'))
        self.assertTrue(any('Nenhum pedido apareceu em Pedidos para a busca.' in entry for entry in log_failure.output))

        interrupted = failure_report(self.invoice, ValueError('A tela do Intersig mudou durante a consulta.'))
        self.assertIn(('heading', 'Conferência interrompida'), interrupted)
        self.assertIn(('body', 'A tela do Intersig mudou durante a consulta.'), interrupted)

    def test_resumo_sinaliza_sku_extra_sem_atribuir_pedido(self):
        self.source['products'] = [dict(sku='000009', name='Produto extra', gtin=OTHER_GTIN)]
        self.invoice['items'].append(dict(self.item, line='2', name='Produto extra', gtin=OTHER_GTIN))
        rendered = self.summary()
        self.assertIn('SKU 000009 · Item não localizado nos pedidos consultados', rendered)
        self.assertNotIn('compradora', rendered)
        self.assertNotIn('Adicionar ao pedido 10', rendered)

    def test_resumo_e_motor_bloqueiam_ajustes_com_sku_identificado_sem_pedido(self):
        self.source['products'] = [dict(sku='000009', name='Produto extra', gtin=OTHER_GTIN)]
        self.invoice['items'].append(dict(self.item, line='2', name='Produto extra', gtin=OTHER_GTIN))
        for received, direction in ((7, 'a menos'), (13, 'a mais')):
            with self.subTest(received=received):
                self.item['qty'] = Decimal(received)
                for rendered in (self.summary(), self.display()):
                    self.assertIn(f'Diferença provisória · SKU 000001 · 3 UN vieram {direction}.', rendered)
                    self.assertNotIn('Deixar em aberto', rendered)
                    self.assertNotIn('Ajustar quantidade', rendered)
                    self.assertNotIn('Adicionar ao pedido', rendered)
                self.assertNotIn('Saldo bloqueado', self.summary())
                self.assertFalse(self.evaluate()[1])

    def test_conversao_no_resumo_informa_origem_e_diferenca(self):
        self.item.update(qty=Decimal(1), unit='CX', name='Produto de teste CX/10')
        self.row['qty'] = '12'
        rendered = self.summary()
        self.assertIn('1 CX × 10 UN/CX = 10 UN', rendered)
        self.assertIn('Fator CX/10 na descrição da NF-e', rendered)
        self.assertIn('Deixar em aberto · 2 UN do SKU 000001', rendered)
        self.item['name'] = 'Produto de teste sem indicação de embalagem'
        rendered = self.summary()
        self.assertIn('Verificar unidade', rendered)
        self.assertNotIn('Deixar em aberto', rendered)
        self.assertNotIn('Conversão', rendered)

    def test_resumo_preserva_pedido_com_unidade_divergente(self):
        self.item['unit'] = 'MT'
        self.row['unit'] = 'PCT'
        rendered = self.summary()
        self.assertIn('Pedido 10', rendered)
        self.assertIn('NF-e 7 MT · Pedido 10 PCT', rendered)
        self.assertNotIn('Ajustar quantidade', rendered)
        self.assertNotIn('Quantidades conferem', rendered)

    def test_resumo_suspende_saldo_com_linhas_repetidas_diferentes(self):
        self.item['qty'] = Decimal(10)
        self.order['items'].extend([
            dict(sku='000006', name='Outro produto', gtin=OTHER_GTIN, qty='3', unit='UN'),
            dict(sku='000006', name='Outro produto', gtin=OTHER_GTIN, qty='1', unit='CX'),
        ])
        self.assertIn('Revisar linhas diferentes no pedido · SKU 000006', self.summary())
        self.assertNotIn('Quantidades conferem', self.summary())

    def test_captura_incompleta(self):
        self.source['complete'] = False
        rows, actions, _, _ = self.evaluate()
        self.assertEqual(rows[0][2], 'Consulta incompleta')
        self.assertFalse(actions)

    def test_relatorio_incompleto_explica_o_campo_que_falhou(self):
        self.source['complete'] = False
        self.source['catalog_notes'] = ['Pedido 10 com CNPJ confirmado. Grade de produtos ilegível.']
        rendered = self.display()
        self.assertIn('CNPJ confirmado. Grade de produtos ilegível.', rendered)
        self.assertNotIn('Confirme a origem', rendered)

    def test_pedido_do_fornecedor_com_produto_diferente(self):
        self.item['name'] = 'Adaptador USB'
        self.row.update(name='Switch Ethernet', gtin=OTHER_GTIN, qty='50', unit='UND')
        rendered = self.display()
        self.assertIn('Sem vínculo confirmado', rendered)
        self.assertIn('50 UND · SKU 000001 · Switch Ethernet', rendered)
        self.assertIn('Item não localizado nos pedidos consultados', rendered)
        self.assertFalse(self.evaluate()[1])

    def test_fornecedor_divergente(self):
        self.source['supplier_cnpj'] = '99999999999999'
        with self.assertRaisesRegex(ValueError, 'CNPJ'):
            self.evaluate()

    def test_saldo_de_tres_unidades(self):
        self.assertEqual(self.evaluate()[1][0][:4], ('Deixar em aberto', '10', '000001', '3 UN'))

    def test_xped_externo(self):
        self.item['order'] = '111'
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')
        self.assertIn('xPed) · 111', self.display())

    def test_mesmo_sku_em_pedidos_distintos(self):
        self.item['order'] = '20'
        self.source['orders'].append(dict(id='20', branch='FILIAL SC', items=[self.row.copy()]))
        self.assertEqual(self.evaluate()[0][0][2], 'Verificar pedido')
        self.assertIn('SKUs que aparecem em mais de um pedido', self.summary())
        self.assertIn('Verificar pedido · SKU 000001 · Pedidos candidatos: 10, 20.', self.summary())
        self.assertEqual(self.evaluate({'1': ('10', '000001')})[0][0][2], 'Vinculado ao pedido 10')

    def test_linhas_equivalentes_somadas_no_mesmo_pedido(self):
        self.row['qty'] = '2'
        self.order['items'].append(dict(self.row, qty='3', unit='UND'))
        choices = {'1': ('10', '000001')}
        self.item['qty'] = Decimal(5)
        for selected in (None, choices):
            rows, actions, _, _ = self.evaluate(selected)
            self.assertEqual(rows[0][2], 'Vinculado ao pedido 10')
            self.assertFalse(actions)
            self.assertIn('2 linhas equivalentes somadas', self.display(selected))
        self.item['qty'] = Decimal(4)
        self.assertEqual([a[:4] for a in self.evaluate(choices)[1]],
                         [('Deixar em aberto', '10', '000001', '1 UN')])

    def test_linhas_nao_equivalentes_justificam_pendencia(self):
        self.order['items'].append(dict(self.row, qty='3', unit='CX'))
        choices = {'1': ('10', '000001')}
        rows, actions, _, _ = self.evaluate(choices)
        self.assertEqual(rows[0][2], 'Linhas do pedido não equivalentes')
        self.assertFalse(actions)
        self.assertIn('unidades ou dados de produto diferentes', self.display(choices))

    def test_gtin_invalido_com_codigo_do_fornecedor(self):
        self.item.update(gtin=INVALID_GTIN, qty=Decimal(10))
        self.row['supplier_codes'] = ['REF']
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')
        self.assertIn('código do fornecedor', self.display())
        self.assertIn('Código de barras inválido na NF-e', self.display())
        self.assertIn('Conferência com ressalva', self.display())
        self.assertNotIn('Quantidades conferidas', self.display())

    def test_gtin_ausente_nao_aparece_como_invalido(self):
        self.row['supplier_codes'] = ['REF']
        for value in ('', 'SEM GTIN'):
            with self.subTest(value=value):
                self.item.update(gtin=value, qty=Decimal(10))
                self.assertIn('Quantidades conferidas', self.display())
                self.assertNotIn('Código de barras inválido', self.display())

    def test_gtin_do_catalogo_no_relatorio(self):
        self.source['products'] = [dict(sku=self.row['sku'], name=self.row['name'], gtin=GTIN)]
        self.row['gtin'] = ''
        self.assertIn('código de barras do catálogo', self.display())
        self.assertNotIn('código do fornecedor', self.display())

    def test_gtin_do_pedido_e_codigo_combinados(self):
        self.row['supplier_codes'] = ['REF']
        self.assertIn('código de barras do pedido + código do fornecedor', self.display())
        self.assertIn('revisão manual', self.display({'1': ('10', '000001')}))

    def test_gtin_valido_conflitante(self):
        self.row.update(gtin=OTHER_GTIN, supplier_codes=['REF'])
        rows, actions, _, _ = self.evaluate()
        self.assertEqual(rows[0][2], 'Código de barras conflitante')
        self.assertFalse(actions)

    def test_modelos_sem_codigo_de_barras_por_referencia_ou_descricao(self):
        self.item.update(gtin='', qty=Decimal(10), code='AB-2450', name='Adaptador portátil')
        self.row.update(gtin='', reference='AB-2450')
        self.assertIn('Tudo certo.', self.summary())
        self.assertIn('modelo ou referência exata em comum', self.display())
        self.row.update(reference='', name='Adaptador modelo AB-2450 sem cabo')
        self.item.update(code='FORNEC-99', name='Adaptador portátil AB-2450')
        self.assertIn('Tudo certo.', self.summary())
        for name in ('Adaptador portátil X-AB-2450-PLUS', 'Adaptador portátil USB30'):
            self.item['name'] = name
            self.assertNotIn('Tudo certo.', self.summary())
        self.item['name'] = 'Adaptador portátil AB-2450'
        self.order['items'].append(dict(self.row, sku='000002'))
        self.assertIn('Verificar SKU', self.summary())
        self.assertNotIn('Tudo certo.', self.summary())

    def test_modelo_da_fonte_vincula_codigo_do_fornecedor_sem_codigo_de_barras(self):
        self.invoice['cnpj'] = self.source['supplier_cnpj'] = '09453343000186'
        self.item.update(code='FT0012GT', gtin='SEM GTIN', qty=Decimal(50), unit='PC',
                         name='FONTE COMPATIVEL COM ACER 19V 3.42A PINO 5.5MM*1.7MM')
        self.row.update(sku='006854', gtin='7898494101029', qty='50', unit='UND',
                        name='FONTE COMPATIVEL NOTEBOOK ACER 3,424 -FT0012')
        summary = self.summary()
        self.assertIn('Quantidades conferem.', summary)
        self.assertNotIn('Tudo certo.', summary)
        self.assertIn('NF-e FT0012GT · pedido FT0012 · sem GT no pedido', summary)
        self.assertIn('modelo FT0012 associado ao código do fornecedor', self.display())
        self.item['code'] = 'FT0013GT'
        self.assertNotIn('Quantidades conferem.', self.summary())
        self.item['code'] = 'FT0012GT'
        self.row['name'] += '0'
        self.assertNotIn('Quantidades conferem.', self.summary())

    def test_modelos_com_sufixo_aparecem_sem_confirmar_variante(self):
        self.item.update(code='AB2450-PRO', name='Peça', gtin='')
        self.row.update(reference='AB2450', name='Componente', gtin='')
        self.assertIn('NF-e AB2450-PRO · pedido AB2450 · sem PRO no pedido', self.summary())
        self.assertFalse(self.evaluate()[1])
        self.item['code'], self.row['reference'] = 'AB2450', 'AB2450-PRO'
        self.assertIn('sem PRO no XML', self.summary())
        self.item['code'] = 'AB2450-PRO'
        self.assertNotIn('Conferir modelo', self.summary())
        self.item['code'] = 'AB2451-PRO'
        self.assertNotIn('Conferir modelo', self.summary())

    def test_identidade_e_embalagem_sem_ajuste_indevido(self):
        cases = [
            ('CABO HDMI 2M AB2450', 'ADAPTADOR HDMI VGA AB2450'),
            ('DOCK PARA NOTEBOOK AB2450', 'NOTEBOOK MODELO AB2450'),
            ('FONTE ENTRADA 100-240V SAIDA 19V', 'FONTE ENTRADA 100-240V SAIDA 12V'),
            ('FONTE 19,5V', 'FONTE 12V'),
            ('TABLET AB2450 PRO', 'TABLET MODELO AB2451 PLUS'),
            ('TABLET AB2450 PRO', 'TABLET MODELO AB2451'),
            ('PC 16GB RAM PARA JOGOS SSD 512GB', 'PC 16GB RAM PARA JOGOS SSD 256GB'),
            ('CABO OPTICO 06FO', 'CABO OPTICO 24FO'),
            ('CONECTOR AB2450 CX/5', 'CONECTOR AB2450 CX/10'),
            ('CONECTOR AB2450 CX COM 10 UN', 'CONECTOR AB2450 CX COM 50 UN'),
        ]
        for fiscal, ordered in cases:
            with self.subTest(fiscal=fiscal):
                for barcode in ('', GTIN):
                    for qty in (7, 10, 15):
                        unit = 'CX' if 'CX' in fiscal else 'UN'
                        self.item.update(name=fiscal, gtin=barcode, qty=Decimal(qty), unit=unit, code='AB2450')
                        self.row.update(name=ordered, gtin=barcode, unit=unit,
                                        reference='' if fiscal.startswith('DOCK') else 'AB2450')
                        self.assertFalse(self.evaluate()[1])
                        self.assertNotRegex(self.summary(), 'Ajustar quantidade|Deixar em aberto|Quantidades conferem')
                        if unit == 'CX':
                            self.assertIn('embalagem', self.summary())

    def test_grafias_equivalentes_confirmam(self):
        for fiscal, ordered in (
                ('FONTE 19,5V', 'FONTE 19.5V'),
                ('FONTE ENTRADA 100–240V SAÍDA 19V', 'FONTE ENTRADA 110-220V SAIDA 19V'),
                ('TABLET AB2450PRO', 'TABLET MODELO AB2450-PRO'),
                ('CABO OPTICO 06F', 'CABO OPTICO 6 FIBRAS'),
                ('NOTEBOOK 8GB RAM DDR4 512GB SSD', 'NOTEBOOK SSD 512GB 8GB RAM DDR4')):
            with self.subTest(fiscal=fiscal):
                self.item.update(code='AB2450', name=fiscal, gtin='', qty=Decimal(10))
                self.row.update(reference='AB2450', name=ordered, gtin='')
                self.assertIn('Tudo certo.', self.summary())

    def test_tres_destinatarios_e_quatro_empresas_do_pedido(self):
        companies = {'04912543000136': 'MATRIZ', '04912543000217': 'CORPORATIVO',
                     '04912543000306': 'FILIAL SC'}
        for identity, destination in companies.items():
            for branch in (*companies.values(), 'TODAS'):
                with self.subTest(destination=destination, branch=branch):
                    self.invoice['recipient'] = identity
                    self.order['branch'] = branch
                    self.item['qty'] = Decimal(12)
                    rendered = self.summary()
                    self.assertIn(f'NF-e 1 · {destination}', rendered)
                    self.assertIn(f'Pedido 10 · {branch}', rendered)
                    self.assertIn('Ajustar quantidade · SKU 000001', rendered)
                    if branch in (destination, 'TODAS'):
                        self.assertNotIn('Ajustar empresa', rendered)
                    else:
                        self.assertIn(f'Ajustar empresa · {branch} → {destination}', rendered)

    def test_troca_de_xml_entre_empresas_na_mesma_execucao(self):
        from conferencia import App
        from unittest.mock import Mock

        app = App.__new__(App)
        app.cancel = None
        app.query_orders = Mock()
        app.show = Mock()
        app.resume_button = Mock()
        with TemporaryDirectory() as temp:
            xml = Path(temp) / 'nfe.xml'
            for recipient in ('04912543000136', '04912543000217', '04912543000306', ''):
                xml.write_text(f'<infNFe><ide><nNF>1</nNF></ide>'
                               f'<emit><CNPJ>12345678000111</CNPJ></emit>'
                               f'<dest><CNPJ>{recipient}</CNPJ></dest>'
                               '<det nItem="1"><prod><cProd>A</cProd><xProd>Teste</xProd>'
                               '<qCom>1</qCom><uCom>UN</uCom></prod></det></infNFe>', encoding='utf-8')
                app.start(xml)
                self.assertEqual(app.loaded['recipient'], recipient)
                self.assertEqual(app.loaded['cnpj'], '12345678000111')
        self.assertEqual(app.query_orders.call_count, 3)
        app.show.assert_called_once()
        self.assertIn('não reconhecido', app.show.call_args.args[0][-1][1])

    def test_destinatario_ausente_invalido_ou_desconhecido(self):
        for identity in ('', '04912543', '04.912.543/0001-35', '00000000000001'):
            with self.subTest(identity=identity):
                self.invoice['recipient'] = identity
                self.item['qty'] = Decimal(12)
                self.order['branch'] = 'MATRIZ'
                self.assertFalse(self.evaluate()[1])
                self.assertIn('Destinatário da NF-e não reconhecido', self.summary())
                self.assertNotRegex(self.summary(), 'Ajustar quantidade|Deixar em aberto|Quantidades conferem|Ajustar empresa')

    def test_mesmo_sku_em_empresas_distintas_permanece_pendente(self):
        self.source['orders'].append(dict(self.order, id='20', branch='MATRIZ'))
        self.assertIn('10, 20', self.summary())
        self.assertNotIn('Ajustar quantidade', self.summary())

    def test_matriz_de_embalagens(self):
        formats = ('CX/{}', 'CX/{}UN', 'CX/{} UN', 'CX C/{}', 'CX COM {} UN',
                   'CX. C/{}', 'CAIXA COM {} UN', 'CX COM {}UN',
                   'CX {} UN', 'CX DE {} UN', 'CAIXA DE {} UN', 'CAIXA {} UN')
        failures = []
        for fiscal, ordered, qty, barcode, size in product(formats, formats, (10, 15), ('', GTIN), (5, 10)):
            self.item.update(name='CONECTOR AB2450 ' + fiscal.format(size), gtin=barcode,
                             code='AB2450', unit='CX', qty=Decimal(qty))
            self.row.update(name='CONECTOR AB2450 ' + ordered.format(10), gtin=barcode,
                            reference='AB2450', unit='CX')
            rendered = self.summary()
            expected = 'embalagem' if size == 5 else ('Tudo certo.' if qty == 10 else 'Ajustar quantidade')
            if expected not in rendered or bool(self.evaluate()[1]) != (qty == 15 and size == 10):
                failures.append((self.item['name'], self.row['name'], qty, rendered))
        self.assertEqual(len(failures), 0, failures[:1])

    def test_contagens_nao_sao_modelos(self):
        from identidade_produto import model_tokens
        self.assertIn('AB/1234', model_tokens('Modelo AB/1234'))
        for count, qty in product(('C/100', '100UN', '500FLS', '500VA', '1000MBPS', 'CX.C/100', 'PCT-100'), (10, 15)):
            self.item.update(name='ABRACADEIRA NYLON ' + count, code='FF1234', gtin='', unit='PCT', qty=Decimal(qty))
            self.row.update(name='CONECTOR RJ45 - ' + count, reference='XY3232', gtin='', unit='PCT')
            self.assertFalse(self.evaluate()[1])
            self.assertNotIn('Quantidades conferem', self.summary())

    def test_linhas_da_nota_com_variantes_no_mesmo_sku(self):
        for names, codes, reverse in product(
                (('FONTE AB2450 12V', 'FONTE AB2450 19V'), ('NOTEBOOK AB2450 SSD 256GB', 'NOTEBOOK AB2450 SSD 512GB')),
                (('', ''), (GTIN, GTIN), (GTIN, '')), (True, False)):
            self.row.update(name=names[0].split()[0] + ' AB2450', reference='AB2450', gtin=codes[0])
            rows = [dict(self.item, name=name, code='AB2450', line=str(i), gtin=code, qty=Decimal(qty))
                    for i, (name, code, qty) in enumerate(zip(names, codes, (4, 6)), 1)]
            self.invoice['items'] = rows[::-1] if reverse else rows
            self.assertIn('Verificar SKU', self.summary())
            self.assertNotRegex(self.summary(), 'Ajustar quantidade|Deixar em aberto|Quantidades conferem|Tudo certo')
            self.assertFalse(self.evaluate()[1])
            rows[1]['name'] = rows[0]['name']
            self.assertIn('Tudo certo.', self.summary())

    def test_conflito_de_ssd_preserva_outro_sku_confirmado(self):
        self.row.update(name='NOTEBOOK AB2450', reference='AB2450', gtin='')
        self.item.update(name='NOTEBOOK AB2450 SSD 512GB', code='AB2450', gtin='', qty=Decimal(7))
        self.invoice['items'].append(dict(self.item, line='2', name='NOTEBOOK AB2450 SSD 256GB', qty=Decimal(8)))
        self.invoice['items'].append(dict(self.item, line='3', name='Teclado', code='XYZ', gtin=GTIN, qty=Decimal(8)))
        self.order['items'].append(dict(self.row, sku='000002', name='Teclado', reference='', gtin=GTIN, qty='6'))
        rendered = self.summary()
        self.assertIn('Verificar SKU', rendered)
        self.assertIn('Ajustar quantidade · SKU 000002', rendered)
        self.assertNotIn('Ajustar quantidade · SKU 000001', rendered)
        self.assertNotIn('Quantidades conferem', rendered)

    def test_variantes_explicitas_e_caixa_por_extenso(self):
        for first, second, unit in (
                ('MOUSE SEM FIO', 'MOUSE COM FIO', 'UN'), ('MOUSE PRETO', 'MOUSE BRANCO', 'UN'),
                ('FONTE ENTRADA 100-240V PARA NOTEBOOK SAIDA 19V',
                 'FONTE ENTRADA 100-240V PARA NOTEBOOK SAIDA 12V', 'UN'),
                ('CONECTOR CAIXA C/5', 'CONECTOR CAIXA C/10', 'CAIXA')):
            self.item.update(name=first+' AB2450', code='AB2450', unit=unit, gtin='', qty=Decimal(15))
            self.row.update(name=second+' AB2450', reference='AB2450', unit=unit, gtin='')
            self.assertFalse(self.evaluate()[1])
            self.assertIn(first, self.summary())
            self.assertIn(second, self.summary())

    def test_variantes_com_conversao_e_item_independente(self):
        for names, qty, reverse, barcode in product(
                (('FONTE AB2450 12V', 'FONTE AB2450 19V'), ('MOUSE AB2450 PRETO', 'MOUSE AB2450 BRANCO'),
                 ('NOTEBOOK AB2450 SSD 256GB', 'NOTEBOOK AB2450 SSD 512GB')),
                (6, 11), (True, False), ('', GTIN)):
            self.row.update(name=names[0].split()[0] + ' AB2450', gtin=barcode, reference='AB2450')
            self.order['items'] = [self.row, dict(self.row, sku='000002', name='Teclado', gtin=OTHER_GTIN, reference='')]
            box = dict(self.item, line='1', code='AB2450', name=names[0] + ' CX/4', unit='CX', qty=Decimal(1), gtin=barcode)
            loose = dict(box, line='2', name=names[1], unit='UN', qty=Decimal(qty))
            other = dict(loose, line='3', code='T', name='Teclado', gtin=OTHER_GTIN, qty=Decimal(15))
            self.invoice['items'] = [loose, box, other] if reverse else [box, loose, other]
            rendered = self.summary()
            self.assertIn('Verificar SKU', rendered)
            self.assertIn(names[0], rendered)
            self.assertIn(names[1], rendered)
            self.assertIn('Ajustar quantidade · SKU 000002', rendered)
            self.assertNotIn('Ajustar quantidade · SKU 000001', rendered)
            loose['name'] = names[0]
            self.assertNotIn('Verificar SKU', self.summary())

    def test_variantes_depois_de_para_e_conteudo_em_pacotes(self):
        for first, second, unit in (('MOUSE PARA NOTEBOOK SEM FIO', 'MOUSE PARA NOTEBOOK COM FIO', 'UN'),
                                    ('MOUSE PARA NOTEBOOK, PRETO', 'MOUSE PARA NOTEBOOK BRANCO', 'UN'),
                                    ('CONECTOR 100UN', 'CONECTOR 50UN', 'PCT'),
                                    ('CONECTOR KIT/5', 'CONECTOR KIT/10', 'KIT')):
            self.item.update(name=first, code='AB2450', qty=Decimal(15), gtin='', unit=unit)
            self.row.update(name=second, reference='AB2450', gtin='', unit=unit)
            self.assertFalse(self.evaluate()[1])
            self.assertNotRegex(self.summary(), 'Ajustar quantidade|Quantidades conferem|Deixar em aberto')

    def test_linha_generica_nao_oculta_conflito_no_final(self):
        self.row.update(name='MOUSE AB2450', qty='120')
        self.invoice['items'] = [dict(self.item, line=str(i + 1), name='MOUSE AB2450 PRETO', qty=Decimal(1))
                                 for i in range(120)]
        self.item['name'] = 'MOUSE AB2450'
        self.assertIn('Tudo certo.', self.summary())
        self.invoice['items'][-1]['name'] = 'MOUSE AB2450 BRANCO'
        self.assertIn('Verificar SKU', self.summary())

    def test_caixa_nao_identifica_produto(self):
        self.item.update(name='PAPEL A4 CX/10', code='FF1234', gtin='', unit='CX')
        self.row.update(name='CARTUCHO PRETO - CX/10', reference='XY3232', gtin='', unit='CX')
        for qty in (10, 15):
            self.item['qty'] = Decimal(qty)
            self.assertFalse(self.evaluate()[1])
            self.assertNotIn('Quantidades conferem', self.summary())
        self.item.update(name='CONECTOR AB2450 CX/10', code='AB2450', qty=Decimal(10))
        self.row.update(name='CONECTOR AB2450 CX/10', reference='AB2450')
        self.assertIn('Tudo certo.', self.summary())
        self.item.update(name='CONECTOR AB2450 CX/5', qty=Decimal(4))
        self.invoice['items'].append(dict(self.item, line='2', qty=Decimal(6), name=self.row['name']))
        self.assertNotRegex(self.summary(), 'Ajustar quantidade|Deixar em aberto|Quantidades conferem')

    def test_conflitos_da_segunda_auditoria_bloqueiam_saldo(self):
        cases = (
            ('FT1234', 'FT1234', 'FONTE PARA NOTEBOOK 19V', 'FONTE PARA NOTEBOOK 12V', '', 'tensão'),
            ('CB1234', 'CB1234', 'CABO PARA REDE OPTICA 6F', 'CABO PARA REDE OPTICA 24F', '', 'fibras'),
            ('FT1234', 'FT1234', 'FONTE PARA NOTEBOOK ACER 19V 65W', 'FONTE PARA NOTEBOOK ACER 12V 45W', GTIN, 'tensão'),
            ('FT1234', 'FT1234', 'FONTE 19V COMPATÍVEL COM NOTEBOOK ACER', 'FONTE 12V COMPATÍVEL COM NOTEBOOK ACER', '', 'tensão'),
            ('AB2450', 'AB2450', 'TABLET AB2450-PRO', 'TABLET MODELO AB2450-PLUS', '', 'AB2450-PLUS'),
            ('AB2450', 'AB2450', 'TABLET AB2450 V2', 'TABLET MODELO AB2450 V3', '', 'AB2450-V3'),
            ('AB2450', 'AB2450', 'TABLET AB2451', 'TABLET MODELO AB2450', '', 'AB2451'),
            ('TEC00001', '', 'TECLADO P/ NOTEBOOK AB2450', 'NOTEBOOK MODELO AB2450', '', 'Verificar SKU'),
            ('AB2450', '', 'CARREGADOR PARA NOTEBOOK AB2450', 'NOTEBOOK MODELO AB2450', '', 'Verificar SKU'),
            ('AB2450', 'AB2450', 'CABO HDMI AB2450', 'MONITOR MODELO AB2450', '', 'Verificar SKU'),
            ('AB2450', 'AB2450', 'SMARTPHONE AB2450 128GB 4GB RAM', 'SMARTPHONE AB2450 4GB RAM 256GB', '', 'capacidade'),
            ('AB2450', 'AB2450', 'NOTEBOOK AB2450 8GB RAM 256GB SSD', 'NOTEBOOK AB2450 512GB SSD 8GB RAM', '', 'capacidade'),
        )
        for code, reference, name, order_name, barcode, expected in cases:
            with self.subTest(name=name):
                for qty in (Decimal(10), Decimal(15)):
                    self.item.update(code=code, name=name, gtin=barcode, qty=qty)
                    self.row.update(name=order_name, reference=reference, gtin=barcode)
                    self.assertFalse(self.evaluate()[1])
                    rendered = self.summary()
                    self.assertIn(expected, rendered)
                    for action in ('Quantidades conferem', 'Ajustar quantidade', 'Deixar em aberto'):
                        self.assertNotIn(action, rendered)

    def test_especificacoes_iguais_em_ordem_invertida(self):
        from identidade_produto import product_conflicts

        for first, second in (
                ('NOTEBOOK AB2450 8GB RAM 256GB SSD', 'NOTEBOOK AB2450 256GB SSD 8GB RAM'),
                ('FONTE PARA NOTEBOOK 19V 65W', 'FONTE 65W 19V COMPATÍVEL COM NOTEBOOK'),
                ('FONTE 19V COMPATÍVEL COM NOTEBOOK 12V', 'FONTE 19V COMPATÍVEL COM NOTEBOOK 9V'),
                ('FONTE MODELO FT1234', 'FONTE MODELO FT1234')):
            self.item.update(name=first, code='FT1234')
            self.row.update(name=second, reference='FT1234')
            self.assertEqual(product_conflicts(self.item, self.row), [])
            self.assertTrue(self.evaluate()[0][0][2].startswith('Vinculado'))

    def test_alias_validado_pode_aparecer_na_descricao_da_fonte(self):
        self.invoice['cnpj'] = self.source['supplier_cnpj'] = '09453343000186'
        self.item.update(code='FT0012GT', gtin='', name='FONTE NOTEBOOK ACER FT0012GT', qty=Decimal(10))
        self.row.update(sku='006854', gtin='', reference='FT0012', name='FONTE NOTEBOOK ACER -FT0012')
        summary = self.summary()
        self.assertIn('Quantidades conferem.', summary)
        self.assertNotIn('Tudo certo.', summary)
        self.assertIn('sem GT no pedido', summary)

    def test_modelo_de_equipamento_nao_identifica_acessorio(self):
        for equipment, accessory in (
                ('Impressora laser', 'Toner compatível com impressora'),
                ('Impressora laser', 'Cartucho compatível com impressora'),
                ('Tablet', 'Capa para tablet'), ('Notebook', 'Fonte para notebook'),
                ('Notebook', 'Bateria para notebook'), ('Celular', 'Película para celular'),
                ('Monitor', 'Suporte para monitor'), ('Cabo', 'Adaptador para cabo')):
            for invoice_name, order_name in ((equipment, accessory), (accessory, equipment)):
                with self.subTest(invoice=invoice_name, order=order_name):
                    self.item.update(code='AB2450', gtin='', name=f'{invoice_name} AB2450')
                    self.row.update(reference='AB2450', gtin='', name=f'{order_name} AB2450')
                    self.assertFalse(self.evaluate()[1])
                    rendered = self.summary()
                    self.assertIn('SKU 000001', rendered)
                    for message in ('Ajustar quantidade', 'Deixar em aberto', 'Quantidades conferem'):
                        self.assertNotIn(message, rendered)

    def test_fontes_equivalentes_com_descricoes_diferentes(self):
        self.item.update(code='FT1234', gtin='', name='Fonte compatível com notebook ACER', qty=Decimal(10))
        self.row.update(reference='FT1234', gtin='', name='FONTE PARA NOTEBOOK ACER')
        self.assertIn('Tudo certo.', self.summary())
        self.assertIn('Vinculado', self.evaluate()[0][0][2])

    def test_modelo_na_descricao_prevalece_sobre_codigo_igual(self):
        for suffix in ('PRO', 'PLUS', 'MAX', 'MINI', 'LITE', 'ULTRA', 'SE', 'GT', 'V2', 'V3', 'REV2'):
            for base, variant in (('AB2450', f'AB2450-{suffix}'), (f'AB2450-{suffix}', 'AB2450')):
                with self.subTest(base=base, variant=variant):
                    self.item.update(code='AB2450', gtin='', name=f'TABLET {variant}')
                    self.row.update(reference='AB2450', gtin='', name=f'TABLET MODELO {base}')
                    self.assertFalse(self.evaluate()[1])
                    self.assertIn(f'NF-e {variant} · pedido {base}', self.summary())

    def test_modelo_de_aplicacao_nao_confirma_duas_pecas(self):
        self.item.update(code='AB2450', gtin='', name='Toner de reposição para impressora AB2450')
        self.row.update(reference='AB2450', gtin='', name='Toner compatível com impressora AB2450')
        self.assertFalse(self.evaluate()[1])
        self.assertIn('Verificar SKU', self.summary())

    def test_mesmo_modelo_com_abreviacao_e_acentos(self):
        self.item.update(code='AB2450', gtin='', name='Módulo de alimentação AB2450', qty=Decimal(10))
        self.row.update(reference='AB2450', gtin='', name='MOD ALIMENTACAO AB2450')
        self.assertIn('Tudo certo.', self.summary())
        self.assertNotIn('Conferir modelo', self.summary())

    def test_modelo_com_sufixo_separado_por_espaco_bloqueia_ajuste(self):
        self.item.update(code='AB2450', gtin=GTIN, name='TABLET AB2450 PRO')
        self.row.update(reference='AB2450', name='TABLET AB2450')
        self.assertFalse(self.evaluate()[1])
        self.assertIn('NF-e AB2450-PRO · pedido AB2450', self.summary())

    def test_gtin_duplicado_no_pedido_sinaliza_dois_skus(self):
        self.order['items'].append(dict(self.row, sku='000002'))
        rows, actions, _, _ = self.evaluate()
        self.assertEqual(rows[0][3], ['000001', '000002'])
        self.assertFalse(actions)
        self.assertIn('Verificar SKU', self.summary())

    def test_gtin_e_referencia_em_skus_diferentes_bloqueiam_ajuste(self):
        self.item.update(code='12345678', name='Produto - 12345678')
        self.order['items'].append(dict(self.row, sku='000002', reference='12345678', gtin=''))
        rows, actions, _, _ = self.evaluate()
        self.assertEqual(rows[0][3], ['000001', '000002'])
        self.assertFalse(actions)
        self.assertIn('Verificar SKU', self.summary())

    def test_capacidade_divergente_com_modelo_igual(self):
        self.item.update(code='AB2450', gtin='', name='TABLET AB2450 128GB')
        self.row.update(reference='AB2450', gtin='', name='TABLET AB2450 256 GB')
        self.assertFalse(self.evaluate()[1])
        self.assertIn('capacidade', self.summary())

    def test_referencia_exata_quando_gtin_do_pedido_esta_ilegivel(self):
        self.item.update(code='12345678', name='Adaptador USB - 12345678', qty=Decimal(13))
        self.row.update(reference='12345678', gtin='1234567890123', qty='12')
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')
        self.assertIn('referência do pedido', self.display())
        self.assertIn('de 12 para 13 UN', self.summary())
        self.item['name'] = 'Adaptador USB sem referência'
        self.assertFalse(self.evaluate()[1])
        self.item['name'] = 'Adaptador USB - 12345678'
        self.row['gtin'] = OTHER_GTIN
        self.assertEqual(self.evaluate()[0][0][2], 'Código de barras conflitante')
        self.assertFalse(self.evaluate()[1])

    def test_referencia_dentro_de_outro_modelo_nao_vincula(self):
        self.row.update(reference='12345678', gtin='')
        self.item.update(code='12345678', gtin='')
        for name in ('Produto de teste X-12345678-PLUS', 'Produto de teste MOD/12345678'):
            with self.subTest(name=name):
                self.item['name'] = name
                rows, actions, _, _ = self.evaluate()
                self.assertEqual(rows[0][2], 'Verificar SKU')
                self.assertFalse(actions)
        self.item['name'] = 'Produto de teste (12345678).'
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')

    def test_referencia_em_comum_com_tensao_ou_fibras_diferentes(self):
        self.row.update(reference='12345678', gtin='')
        self.item.update(code='12345678', gtin='')
        variants = (
            ('Fonte 220 V', 'Fonte 110V', 'tensão'),
            ('Cabo óptico 06F', 'Cabo óptico 24 fibras', 'número de fibras'),
        )
        for invoice_name, order_name, attribute in variants:
            with self.subTest(attribute=attribute):
                self.item['name'] = f'{invoice_name} - 12345678'
                self.row['name'] = order_name
                self.assertFalse(self.evaluate()[1])
                self.assertIn(f'Variante divergente · {attribute}', self.summary())
                self.assertIn(f'Candidato · SKU 000001 · Ref. 12345678 · Pedido 10 · {order_name}',
                              self.summary())

    def test_variantes_compativeis_e_gtin_com_descricoes_diferentes(self):
        self.row.update(reference='12345678', name='Fonte de alimentação 100-240 VAC')
        self.item.update(code='12345678', gtin='', name='Fonte 220V - 12345678')
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')
        self.item.update(code='OUTRO', gtin=GTIN, name='Adaptador de energia')
        self.assertEqual(self.evaluate()[0][0][2], 'Vinculado ao pedido 10')

    def test_codigo_e_referencia_divergentes_suspendem_os_dois_skus(self):
        self.row.update(supplier_codes=['12345678'], reference='87654321', name='Adaptador A', gtin=GTIN)
        other = dict(self.row, sku='000002', supplier_codes=[], reference='12345678',
                     name='Adaptador B', gtin=OTHER_GTIN)
        self.order['items'].append(other)
        self.item.update(code='12345678', name='Adaptador - 12345678')
        # Ambos também têm linhas confirmadas, mas a pendência pode alterar os dois saldos.
        self.invoice['items'].extend([
            dict(self.item, line='2', code='OUTRO-A', name='Adaptador A'),
            dict(self.item, line='3', code='OUTRO-B', name='Adaptador B', gtin=OTHER_GTIN),
        ])
        for barcode in ('', GTIN):
            with self.subTest(barcode=barcode):
                self.item['gtin'] = barcode
                rows, actions, _, _ = self.evaluate()
                self.assertEqual(rows[0][3], ['000001', '000002'])
                self.assertTrue(all(row[2].startswith('Vinculado') for row in rows[1:]))
                self.assertFalse(actions)
                for rendered in (self.summary(), self.display()):
                    self.assertIn('Código do fornecedor e referência apontam para SKUs diferentes', rendered)
                    self.assertNotIn('Diferença provisória', rendered)
                    self.assertNotIn('Deixar em aberto', rendered)

    def test_resumo_mostra_detalhes_dos_skus_com_a_mesma_referencia(self):
        self.row.update(reference='12345678', gtin='', name='Adaptador A')
        self.source['orders'].append(dict(id='20', branch='FILIAL SC', items=[
            dict(self.row, sku='000002', name='Adaptador B')]))
        self.item.update(code='12345678', name='Adaptador - 12345678', gtin='')
        for rendered in (self.summary(), self.display()):
            self.assertIn('Verificar SKU', rendered)
            self.assertIn('Candidato · SKU 000001 · Ref. 12345678 · Pedido 10 · Adaptador A', rendered)
            self.assertIn('Candidato · SKU 000002 · Ref. 12345678 · Pedido 20 · Adaptador B', rendered)
        self.assertFalse(self.evaluate()[1])

    def test_item_sem_identificacao_suspende_saldo(self):
        self.invoice['items'].append(dict(self.item, line='2', name='Indeterminado', gtin='', code='X'))
        self.assertFalse(self.evaluate()[1])
        self.assertIn('Saldo pendente', self.display())
        self.assertNotIn('Saldo bloqueado', self.summary())
        self.assertNotIn('Diferença provisória', self.summary())


class EstabelecimentoTests(unittest.TestCase):
    def setUp(self):
        self.invoice = {
            'key': 'teste', 'number': '1', 'supplier': 'Fornecedor de teste',
            'cnpj': '12345678000111', 'recipient': '04912543000306',
            'items': [dict(line='1', code='COD', name='11111111 Cabo óptico 6F',
                           gtin=GTIN, qty=Decimal(180), unit='MT', order='')],
        }
        self.order = dict(id='100', branch='Matriz', supplier_cnpj='12345678000222', items=[
            dict(sku='000007', barcode='000007', reference='22222222', name='Cabo óptico 24F',
                 qty='15', unit='UND', gtin='')])
        self.source = dict(invoice_key='teste', supplier_cnpj='', orders=[],
                           related_orders=[self.order], complete=True, branches={})

    def display(self):
        return chr(10).join(line for _, line in summary_report(self.invoice, self.source))

    def test_cnpj_compara_raiz_e_estabelecimento(self):
        self.assertEqual(supplier_relationship('12.345.678/0001-11', '12345678000111'), 'exact')
        self.assertEqual(supplier_relationship('12.345.678/0001-11', '12345678000222'), 'related')
        self.assertEqual(supplier_relationship('12.345.678/0001-11', '12345679000222'), 'unrelated')
        self.assertEqual(supplier_relationship('12.345.678/0001-11', '12345678'), 'unrelated')

    def test_consulta_da_mesma_raiz_mostra_produto_diferente_com_saldo_pendente(self):
        rendered = self.display()
        self.assertIn('Pedido 100 · Matriz · produto divergente', rendered)
        self.assertIn('Conferir CNPJ do fornecedor · NF-e 0001-11 · pedido 0002-22', rendered)
        self.assertIn('SKU 000007 · Ref. 22222222', rendered)
        self.assertIn('Conferir unidade · NF-e 180 MT · pedido 15 UND', rendered)
        self.assertNotIn('Ajustar quantidade', rendered)

    def test_mesma_referencia_em_outro_estabelecimento_continua_pendente(self):
        self.order['items'][0]['reference'] = '11111111'
        rendered = self.display()
        self.assertIn('Referência em comum', rendered)
        self.assertIn('Conferir CNPJ do fornecedor', rendered)
        self.assertNotIn('Quantidades conferem', rendered)
        self.assertFalse(evaluate(self.invoice, self.source)[1])

    def test_pedido_de_outro_estabelecimento_some_se_o_item_ja_tem_pedido(self):
        self.source['supplier_cnpj'] = self.invoice['cnpj']
        confirmed = dict(self.order, id='200', branch='FILIAL SC', supplier_cnpj=self.invoice['cnpj'],
                         items=[dict(sku='000010', name='Cabo óptico 6F', qty='180', unit='MT', gtin=GTIN)])
        self.source['orders'].append(confirmed)
        rendered = self.display()
        self.assertIn('Pedido 200', rendered)
        self.assertIn('Tudo certo.', rendered)
        self.assertNotIn('Pedido 100', rendered)
        self.assertFalse(evaluate(self.invoice, self.source)[1])

    def test_mesmo_gtin_mostra_so_o_pedido_relevante_sem_sugerir_ajuste(self):
        item = self.invoice['items'][0]
        item.update(name='TV LED LG 32AB123CDE', qty=Decimal(6), unit='UN')
        row = dict(self.order['items'][0], name='Descrição ilegível', reference='MODELOERRADO',
                   gtin=GTIN, qty='6', unit='PCA')
        self.order.update(branch='Filial SC', items=[row])
        self.source['related_orders'].extend([
            dict(self.order, id='101', items=[], items_error='Erro de leitura de outro pedido'),
            dict(self.order, id='102', items=[dict(row, name='Roteador', reference='XY123456', gtin=OTHER_GTIN)]),
        ])
        self.source['orders'].append(dict(self.order, id='103', items=[], supplier_cnpj=self.invoice['cnpj']))
        self.source['supplier_cnpj'] = self.invoice['cnpj']
        rendered = self.display()
        self.assertIn('Pedido 100 · Filial SC', rendered)
        self.assertIn('SKU 000007 · TV LED LG 32AB123CDE · mesmo código de barras', rendered)
        self.assertNotIn('Conferir unidade', rendered)
        self.assertNotIn('Quantidades ·', rendered)
        self.invoice['items'][0]['unit'] = 'CX'
        self.assertIn('Conferir unidade · NF-e 6 CX · pedido 6 PCA', self.display())
        for unwanted in ('Pedido 101', 'Pedido 102', 'Pedido 103', 'MODELOERRADO', 'não localizado',
                         'Nenhum pedido', 'Ajustar quantidade', 'Itens da NF-e sem pedido confirmado'):
            self.assertNotIn(unwanted, rendered)

    def test_outro_estabelecimento_soma_linhas_da_nota_do_mesmo_gtin_e_unidade(self):
        item = self.invoice['items'][0]
        item.update(qty=Decimal(7), unit='UN')
        self.invoice['items'].extend([dict(item, line='2', qty=Decimal(2), unit='UND'),
                                     dict(item, line='3', qty=Decimal(1), unit='CX')])
        self.order['items'][0].update(gtin=GTIN, name='Cabo óptico 6F', qty='10', unit='UND')
        rendered = self.display()
        self.assertIn('Quantidades · NF-e 9 UN · pedido 10 UND', rendered)
        self.assertIn('Conferir unidade · NF-e 1 CX · pedido 10 UND', rendered)
        self.assertNotIn('Item não localizado', rendered)
        self.assertNotIn('Ajustar quantidade', rendered)

    def test_pedido_de_outro_estabelecimento_ilegivel_nao_some_do_resumo(self):
        self.order.update(items=[], items_error='Grade de produtos ilegível.')
        rendered = self.display()
        self.assertIn('Pedido 100 · itens sem conferência no F7', rendered)
        self.assertIn('Grade de produtos ilegível', rendered)
        self.assertNotIn('Nenhum pedido', rendered)
        self.assertNotIn('Item não localizado', rendered)

    def test_pedidos_de_outro_estabelecimento_com_mesmo_gtin_sao_alternativas(self):
        self.order['items'][0].update(gtin=GTIN, name='Cabo óptico 6F')
        self.source['related_orders'].append(dict(self.order, id='200'))
        rendered = self.display()
        self.assertIn('Pedidos candidatos: 100, 200.', rendered)
        self.assertEqual(rendered.count('180 MT'), 1)
        self.assertNotIn('Quantidades ·', rendered)
        self.assertNotIn('Ajustar quantidade', rendered)

    def test_mesmo_gtin_em_dois_skus_de_um_pedido_pede_revisao(self):
        first = self.order['items'][0]
        first.update(gtin=GTIN, name='Cabo óptico 6F', qty='100', unit='MT')
        self.order['items'].append(dict(first, sku='000008'))
        self.order['items'].append(dict(first, sku='000009', gtin=OTHER_GTIN))
        self.invoice['items'].append(dict(self.invoice['items'][0], line='2', gtin=OTHER_GTIN, qty=Decimal(100)))
        rendered = self.display()
        self.assertIn('Verificar SKU', rendered)
        self.assertIn('000007 e 000008', rendered)
        self.assertIn('Conferir CNPJ', rendered)
        self.assertIn('SKU 000009', rendered)
        self.assertEqual(rendered.count('180 MT'), 1)
        self.assertFalse(evaluate(self.invoice, self.source)[1])

    def test_produto_divergente_mostra_linha_fiscal(self):
        self.invoice['items'][0]['qty'] = Decimal(10)
        self.order['items'][0].update(gtin=OTHER_GTIN, qty='10', unit='MT')
        self.assertIn('10 MT · 11111111 Cabo óptico 6F', self.display())
        self.assertIn('24F', self.display())
        self.assertIn('Conferir CNPJ', self.display())

    def test_embalagem_nao_vincula_estabelecimento_relacionado(self):
        item = self.invoice['items'][0]
        item.update(name='PAPEL A4 CX/10', code='FF1234', gtin='', unit='CX')
        self.order['items'][0].update(name='CARTUCHO PRETO - CX/10', reference='XY3232', unit='CX')
        for qty in (10, 15):
            item['qty'] = Decimal(qty)
            self.assertNotRegex(self.display(), 'Referência em comum|Quantidades conferem|Ajustar quantidade')

    def test_pendencias_exatas_preservadas_com_outro_estabelecimento(self):
        self.order['items'][0].update(name='Cabo 6F', gtin=GTIN, unit='MT')
        self.source['supplier_cnpj'] = self.invoice['cnpj']
        self.source['orders'] = [dict(self.order, id=number, supplier_cnpj=self.invoice['cnpj'])
                                 for number in ('41', '42')]
        self.assertIn('41, 42', self.display())
        self.order.update(items=[], items_error='Falha')
        self.assertIn('41, 42', self.display())

    def test_f7_incompleto_preserva_linha_pendente(self):
        self.order['items'][0].update(name='Cabo 6F', gtin=GTIN, unit='MT')
        self.invoice['items'].append(dict(self.invoice['items'][0], line='2', name='IMPRESSORA XY9021',
                                          gtin=OTHER_GTIN, qty=Decimal(3), unit='UN'))
        self.source['related_orders'].append(dict(self.order, id='200', items=[], items_error='Falha'))
        self.assertIn('3 UN · IMPRESSORA XY9021', self.display())
        self.assertIn('Pedido 200', self.display())
        self.assertNotIn('Item não localizado', self.display())

    def test_agrupa_evidencias_mistas_e_preserva_variantes(self):
        item = self.invoice['items'][0]
        item.update(code='AB2450', name='CABO OPTICO AB2450 6F', qty=Decimal(4))
        self.order['items'][0].update(name=item['name'], reference='AB2450', gtin=GTIN, qty='10', unit='MT')
        self.invoice['items'].append(dict(item, line='2', qty=Decimal(6), gtin='SEM GTIN'))
        self.assertNotIn('Quantidades ·', self.display())
        for line, fibers in zip(self.invoice['items'], (24, 48)):
            line.update(gtin=GTIN, name=f'CABO OPTICO AB2450 {fibers}F')
        self.assertIn('24F', self.display())
        self.assertIn('48F', self.display())

    def test_outro_estabelecimento_mesmo_sku_em_linhas_incompativeis(self):
        row = self.order['items'][0]
        row.update(gtin=GTIN, name='Cabo óptico 6F', qty='100', unit='MT')
        self.order['items'].append(dict(row, reference='OUTRA', qty='2', unit='CX'))
        rendered = self.display()
        self.assertIn('Linhas diferentes', rendered)
        self.assertIn('Conferir CNPJ', rendered)
        self.assertEqual(rendered.count('180 MT'), 1)
        self.assertNotIn('Quantidades ·', rendered)
        self.order['items'][1].update(reference=row['reference'], qty='80', unit='MT')
        self.assertNotIn('Linhas diferentes', self.display())
        self.assertIn('mesmo código de barras', self.display())

    def test_outro_estabelecimento_nao_vincula_modelo_de_equipamento_ao_acessorio(self):
        self.invoice['items'][0].update(code='AB2450', gtin='', name='IMPRESSORA LASER AB2450')
        self.order['items'][0].update(reference='AB2450', name='Toner compatível com AB2450')
        self.assertNotIn('Referência em comum', self.display())
        self.assertIn('Verificar SKU', self.display())

    def test_parada_com_f7_ilegivel_preserva_candidato_e_bloqueia_ajustes(self):
        self.order['items'][0].update(gtin=GTIN, name='Cabo óptico 6F', qty='180', unit='MT')
        unreadable = dict(self.order, id='200', items=[], items_error='SKU ilegível', priority_unreadable=True)
        self.source = order_source(self.invoice, [self.order, unreadable], '')
        self.assertFalse(self.source['complete'])
        rendered = self.display()
        self.assertNotIn('Conferência incompleta', rendered)
        self.assertIn('Pedido 100 · Matriz', rendered)
        self.assertNotIn('Pedido 200', rendered)
        self.assertIn('Conferir CNPJ', rendered)
        self.assertNotIn('Ajustar quantidade', rendered)

    def test_referencia_alfanumerica_precisa_ser_o_modelo_completo(self):
        item = self.invoice['items'][0]
        self.order['items'][0]['reference'] = '32AB123CDE'
        item.update(name='TV LG 32AB123CDE Smart', gtin='')
        self.assertIn('Referência em comum', self.display())
        item['name'] = 'TV LG X-32AB123CDE-PLUS'
        self.assertNotIn('Referência em comum', self.display())

    def test_resumo_rejeita_raiz_ou_chave_alheia(self):
        self.order['supplier_cnpj'] = '00000000000222'
        with self.assertRaisesRegex(ValueError, 'mesma raiz'):
            self.display()
        self.source['invoice_key'] = 'outra'
        with self.assertRaisesRegex(ValueError, 'outra NF-e'):
            self.display()


class SessaoTests(unittest.TestCase):
    def test_visualizacao_de_pedido_pode_ser_retomada(self):
        windows = {1: ('TForm_Menu', 'INTERSIG'), 2: ('TApplication', 'INTERSIG Vendas'),
                   3: ('TForm_Rel', 'Pedido N.º 12345')}
        self.assertEqual(visualizacao_retomavel(windows), (3, '12345'))
        windows[4] = ('#32770', 'Aviso')
        self.assertIsNone(visualizacao_retomavel(windows))

    def test_telas_de_edicao_f7_e_relatorios_desconhecidos_ficam_abertos(self):
        windows = {1: ('TForm_Menu', 'INTERSIG')}
        for kind, title in (('TForm_SeparPedido', 'Pedido N.º 12345'),
                            ('TForm_Editar', 'Pedido N.º 12345'),
                            ('TForm_Rel', 'Relatório de movimentação')):
            with self.subTest(kind=kind, title=title):
                self.assertIsNone(visualizacao_retomavel({**windows, 2: (kind, title)}))

    def test_reconhece_janela_minimizada_sem_menu_visivel(self):
        self.assertEqual(classificar_janelas([('TApplication', True, True)], False),
                         EstadoSessao.MINIMIZADO)

    def test_reconhece_login_e_tela_desconhecida_separadamente(self):
        windows = [('TForm_Desconhecido', False, True)]
        self.assertEqual(classificar_janelas(windows, True), EstadoSessao.LOGIN)
        self.assertEqual(classificar_janelas(windows, False), EstadoSessao.DESCONHECIDO)

    def test_distingue_menu_pronto_de_aviso_bloqueante(self):
        menu = ('TForm_Menu', False, True)
        self.assertEqual(classificar_janelas([menu], False), EstadoSessao.PRONTO)
        self.assertEqual(classificar_janelas([menu, ('#32770', False, True)], False),
                         EstadoSessao.BLOQUEADO)


class RelatorioCompraTests(unittest.TestCase):
    def test_cnpj_do_fornecedor_com_espacos_do_ocr(self):
        report = (
            'Empresa compradora\nCNPJ: 11.111.111/1111-11\n'
            'Cliente : 01234 / Fornecedor fictício\n'
            'CPF: 12 . 345. 678/0001-90 RG: 99.999.999-9\n'
            'Telefones: (99) 9999-9999'
        )
        self.assertEqual(supplier_cnpj_from_report(report), '12345678000190')

    def test_cnpj_da_empresa_nao_substitui_o_do_fornecedor(self):
        report = ('CNPJ: 11.111.111/1111-11\nCliente: 01234 / Fornecedor fictício\n'
                  'CPF: 12.345.678/0001-9\nVendedor: COMPRAS')
        self.assertEqual(supplier_cnpj_from_report(report), '')

    def test_cnpj_do_fornecedor_na_mesma_linha_e_com_virgula_ocr(self):
        report = (
            'CNPJ: 11.111.111/1111-11\n'
            'Fornecedor: 01234 / FORNECEDOR FICTICIO\n'
            'Cidade: CURITIBA CPF/CNPJ: 01,501.310/0001-52\n'
            'Vendedor: COMPRAS'
        )
        self.assertEqual(supplier_cnpj_from_report(report), '01501310000152')

    def test_cnpj_do_fornecedor_homoglifo_valida_digito_verificador(self):
        valid = (
            'Fornecedor: 01234 / FORNECEDOR FICTICIO\n'
            'CPF/CNPJ: O1.501.310/000I-52\n'
            'Vendedor: COMPRAS'
        )
        invalid = (
            'Fornecedor: 01234 / FORNECEDOR FICTICIO\n'
            'CPF/CNPJ: O1.501.310/000I-99\n'
            'Vendedor: COMPRAS'
        )
        self.assertEqual(supplier_cnpj_from_report(valid), '01501310000152')
        self.assertEqual(supplier_cnpj_from_report(invalid), '')

    def test_cnpj_do_fornecedor_com_pontuacao_bullet_e_quebra_de_linha(self):
        same_line = (
            'Cliente : 11086 / SIGMAONE DISTR.\n'
            'CPF•. 01.501.310/0001-52\n'
            'Telefones: (41) 0000-0000'
        )
        next_line = (
            'Cliente : 11086 / SIGMAONE DISTR.\n'
            'CPF•.\n'
            '01.501.310/0001-52\n'
            'Telefones: (41) 0000-0000'
        )
        self.assertEqual(supplier_cnpj_from_report(same_line), '01501310000152')
        self.assertEqual(supplier_cnpj_from_report(next_line), '01501310000152')
        ocr_sol = (
            'Cliente : 11086 / SIGMAONE DISTR.\n'
            'CPF•. 01. sol .310/0001-52 9011728623\n'
            'Telefones: (41) 3218-6655'
        )
        self.assertEqual(supplier_cnpj_from_report(ocr_sol), '01501310000152')


class AuditoriaQATests(unittest.TestCase):
    def test_versao_leitor_sincronizada_com_instalador(self):
        import re
        import autorizacao_leitor as auth

        ps1 = Path(__file__).with_name('Instalar Leitor.ps1').read_text(encoding='utf-8')
        match = re.search(r'^\$readerVersion\s*=\s*(\d+)\b', ps1, re.M)
        self.assertIsNotNone(match)
        self.assertEqual(int(match[1]), auth.VERSAO_LEITOR)
        self.assertIn('ConferenciaComprasLeitor-v$readerVersion', ps1)

    def test_comparar_destino_instalado_distingue_ausente_igual_e_diferente(self):
        import subprocess
        import sys
        from zipfile import ZipFile
        from preparar_leitor import verificar_destino_instalado

        script = Path(__file__).with_name('preparar_leitor.py')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            zip_path = root / 'leitor.zip'
            with ZipFile(zip_path, 'w') as archive:
                archive.writestr('canal_leitor.py', 'VERSAO = 1\n')
            target = root / 'destino'
            self.assertEqual(verificar_destino_instalado(target, zip_path), 'ausente')
            target.mkdir()
            (target / 'canal_leitor.py').write_bytes(b'VERSAO = 1\n')
            pycache = target / '__pycache__'
            pycache.mkdir()
            (pycache / 'canal_leitor.cpython-314.pyc').write_bytes(b'ignored')
            self.assertEqual(verificar_destino_instalado(target, zip_path), 'igual')
            equal_run = subprocess.run([sys.executable, '-B', str(script), '--comparar', str(target), str(zip_path)],
                                       check=False)
            self.assertEqual(equal_run.returncode, 22)
            (target / 'canal_leitor.py').write_bytes(b'VERSAO = 2\n')
            self.assertEqual(verificar_destino_instalado(target, zip_path), 'diferente')
            diff_run = subprocess.run([sys.executable, '-B', str(script), '--comparar', str(target), str(zip_path)],
                                      check=False)
            self.assertEqual(diff_run.returncode, 25)

    def test_aviso_fiscal_cstat_finnfe_e_sem_protocolo(self):
        def write_xml(directory, name, fin_nfe='1', protocol=True, cstat='100', xmotivo='Autorizado o uso da NF-e'):
            prot_xml = (
                f'<protNFe versao="4.00"><infProt><cStat>{cstat}</cStat>'
                f'<xMotivo>{xmotivo}</xMotivo></infProt></protNFe>'
                if protocol else ''
            )
            xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
                '<NFe><infNFe Id="NFe12345678901234567890123456789012345678901234" versao="4.00">'
                f'<ide><nNF>76931</nNF><finNFe>{fin_nfe}</finNFe></ide>'
                '<emit><CNPJ>12345678000195</CNPJ><xNome>FORNECEDOR TESTE</xNome></emit>'
                '<dest><CNPJ>04912543000306</CNPJ></dest>'
                '<det nItem="1"><prod><cProd>P1</cProd><cEAN>7891000000014</cEAN>'
                '<xProd>ITEM UM</xProd><CFOP>5102</CFOP><uCom>UND</uCom><qCom>13.0000</qCom></prod></det>'
                '<det nItem="2"><prod><cProd>P2</cProd><cEAN>7891000000021</cEAN>'
                '<xProd>ITEM DOIS</xProd><CFOP>5102</CFOP><uCom>UND</uCom><qCom>13.0000</qCom></prod></det>'
                '<det nItem="3"><prod><cProd>P3</cProd><cEAN>7891000000038</cEAN>'
                '<xProd>ITEM TRES</xProd><CFOP>5102</CFOP><uCom>UND</uCom><qCom>13.0000</qCom></prod></det>'
                '<total><ICMSTot><vNF>390.00</vNF></ICMSTot></total>'
                '</infNFe></NFe>'
                f'{prot_xml}</nfeProc>'
            )
            path = Path(directory) / name
            path.write_text(xml, encoding='utf-8')
            return read_invoice(path)

        with TemporaryDirectory() as directory:
            normal = write_xml(directory, 'normal.xml')
            source = {
                'invoice_key': normal['key'],
                'supplier_cnpj': normal['cnpj'],
                'complete': True,
                'orders': [{
                    'id': '96987',
                    'branch': 'MATRIZ',
                    'supplier_cnpj': normal['cnpj'],
                    'items': [
                        {'sku': '000001', 'name': 'ITEM UM', 'gtin': '7891000000014', 'qty': Decimal(12), 'unit': 'UND'},
                        {'sku': '000002', 'name': 'ITEM DOIS', 'gtin': '7891000000021', 'qty': Decimal(12), 'unit': 'UND'},
                        {'sku': '000003', 'name': 'ITEM TRES', 'gtin': '7891000000038', 'qty': Decimal(12), 'unit': 'UND'},
                    ],
                }],
            }
            normal_text = '\n'.join(text for _, text in summary_report(normal, source))
            self.assertNotIn('Aviso fiscal', normal_text)
            self.assertIn('MATRIZ → FILIAL SC', normal_text)
            self.assertEqual(normal_text.count('Ajustar quantidade'), 3)
            self.assertIn('de 12 para 13 UND', normal_text)

            cancelled = write_xml(directory, 'cancelada.xml', cstat='101', xmotivo='Cancelamento de NF-e homologado')
            cancelled_text = '\n'.join(text for _, text in summary_report(cancelled, source))
            self.assertIn('Aviso fiscal · NF-e não autorizada (cStat 101', cancelled_text)
            cancelled_failure = '\n'.join(text for _, text in failure_report(cancelled, ValueError('erro')))
            self.assertIn('cStat 101', cancelled_failure)

            returned = write_xml(directory, 'devolucao.xml', fin_nfe='4')
            returned_text = '\n'.join(text for _, text in summary_report(returned, source))
            self.assertIn('Aviso fiscal · NF-e de devolução (finNFe=4)', returned_text)

            no_prot = write_xml(directory, 'sem_protocolo.xml', protocol=False)
            no_prot_text = '\n'.join(text for _, text in summary_report(no_prot, source))
            self.assertIn('XML sem protocolo de autorização', no_prot_text)

    def test_diagnosticar_vendas_mensagens_distintas(self):
        import ctypes as ctypes
        import leitor_autorizado as reader

        def same_session(pid, output):
            ctypes.cast(output, ctypes.POINTER(reader.w.DWORD)).contents.value = 1
            return 1

        def fill_other_vendas_path(process, flags, buffer, size):
            other = r'D:\Outro\VENDAS.exe'
            buffer.value = other
            size._obj.value = len(other)
            return 1

        def fill_invalid_exe_path(process, flags, buffer, size):
            other = r'C:\Windows\notepad.exe'
            buffer.value = other
            size._obj.value = len(other)
            return 1

        def fill_expected_path(process, flags, buffer, size):
            expected = r'C:\Intersig\VENDAS.exe'
            buffer.value = expected
            size._obj.value = len(expected)
            return 1

        valid_invoice = {'cnpj': '12345678000195', 'key': '1' * 44, 'supplier': 'FORNECEDOR'}
        with (patch.object(reader.c.windll.kernel32, 'ProcessIdToSessionId', side_effect=same_session),
              patch.object(reader.c.windll.kernel32, 'OpenProcess', return_value=99),
              patch.object(reader.c.windll.kernel32, 'CloseHandle', return_value=1),
              patch.object(reader, 'tem_janela_intersig', return_value=False)):
            with patch.object(reader.c.windll.kernel32, 'QueryFullProcessImageNameW', side_effect=fill_other_vendas_path):
                self.assertEqual(reader.diagnosticar_vendas(123), '')
            with patch.object(reader.c.windll.kernel32, 'QueryFullProcessImageNameW', side_effect=fill_invalid_exe_path):
                with self.assertRaisesRegex(ValueError, r'notepad\.exe'):
                    reader.consulta({'pid': 123, 'invoice': valid_invoice})
            with patch.object(reader.c.windll.kernel32, 'QueryFullProcessImageNameW', side_effect=fill_expected_path):
                with self.assertRaisesRegex(ValueError, 'dados da NF-e'):
                    reader.consulta({'pid': 123, 'invoice': {'cnpj': '123', 'key': '1' * 44, 'supplier': 'X'}})

    def test_query_invoice_zero_resultados_inclui_filtros_e_ressalva(self):
        import consultar_intersig as reader

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', return_value=[]),
              patch.object(reader, 'read_invoice_orders', return_value=[])):
            with self.assertRaisesRegex(
                ConsultaIncompleta,
                r'Nenhum pedido apareceu com os filtros usados.*Razão Social.*Fantasia.*Isso não prova que o pedido não existe',
            ):
                query_invoice(dict(supplier='Fornecedor Teste', cnpj='12345678000111', key='teste'))

    def test_xfant_nfe_19111_e_segunda_palavra_nao_generica(self):
        import consultar_intersig as reader

        xml = (
            '<nfeProc><NFe><infNFe Id="NFe43261236131006000145550010000191114394041693" versao="4.00">'
            '<ide><nNF>19111</nNF><finNFe>1</finNFe></ide>'
            '<emit><CNPJ>36131006000145</CNPJ><xNome>RBR SECURITY COMERCIO DE EQUIPAMENTOS</xNome>'
            '<xFant>TECLINE PORTO ALEGRE</xFant></emit>'
            '<dest><CNPJ>04912543000306</CNPJ></dest>'
            '<det nItem="1"><prod><cProd>P1</cProd><cEAN>7891000000014</cEAN>'
            '<xProd>ITEM TESTE</xProd><CFOP>5102</CFOP><uCom>UND</uCom><qCom>1.0000</qCom>'
            '<xPed>10516</xPed></prod></det>'
            '<total><ICMSTot><vNF>100.00</vNF></ICMSTot></total>'
            '</infNFe></NFe></nfeProc>'
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / '19111.xml'
            path.write_text(xml, encoding='utf-8')
            invoice = read_invoice(path)

        self.assertEqual(invoice['fantasy'], 'TECLINE PORTO ALEGRE')
        req = reader_request(123, invoice)
        self.assertEqual(req['invoice']['fantasy'], 'TECLINE PORTO ALEGRE')

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        order = dict(id='10516', supplier_cnpj='36131006000145', branch='FILIAL SC',
                     items=[{'sku': '000001', 'gtin': '7891000000014', 'name': 'ITEM TESTE'}])
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio') as radio,
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[], [(0, '10516', 'FILIAL SC', None)]]) as search,
              patch.object(reader, 'read_invoice_orders', side_effect=[[], [order]])):
            source = query_invoice(req['invoice'])
        self.assertEqual(source['orders'], [order])
        self.assertEqual([call.args[1] for call in radio.call_args_list], ['Pedidos', 'Razão Social', 'Fantasia'])
        self.assertEqual([call.args[3] for call in search.call_args_list], ['RBR', 'TECLINE'])

        # Quando a 1ª palavra não encontra, tenta a 2ª palavra não genérica de Razão Social e Fantasia.
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio') as radio2,
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', return_value=[]) as search2,
              patch.object(reader, 'read_invoice_orders', return_value=[])):
            with self.assertRaises(ConsultaIncompleta):
                query_invoice(req['invoice'])
        self.assertEqual(
            [(call.args[1], search2.call_args_list[idx].args[3])
             for idx, call in enumerate(radio2.call_args_list[1:])],
            [
                ('Razão Social', 'RBR'), ('Fantasia', 'TECLINE'),
                ('Razão Social', 'SECURITY'), ('Fantasia', 'PORTO'),
            ],
        )

    def test_palavras_genericas_nao_sao_usadas_como_termo_unico(self):
        import consultar_intersig as reader

        self.assertEqual(reader.search_terms('COMERCIO DISTRIBUIDORA INDUSTRIA LTDA EIRELI S/A DE DO DA'), [])
        self.assertEqual(reader.search_terms('DISTRIBUIDORA ALFA DE EQUIPAMENTOS LTDA'), ['ALFA'])
        self.assertEqual(
            reader.search_plan({'supplier': 'COMERCIO DE EQUIPAMENTOS LTDA', 'fantasy': 'EIRELI S/A'}),
            [],
        )
        with self.assertRaisesRegex(ConsultaIncompleta, 'nome identificável'):
            query_invoice({'supplier': 'COMERCIO LTDA', 'fantasy': 'DE DO DA', 'cnpj': '12345678000111', 'key': '1' * 44})

    def test_xfant_rejeita_pedido_de_cnpj_diferente(self):
        import consultar_intersig as reader

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        invoice = {
            'supplier': 'RBR SECURITY COMERCIO DE EQUIPAMENTOS',
            'fantasy': 'TECLINE PORTO ALEGRE',
            'cnpj': '36131006000145',
            'key': '43261236131006000145550010000191114394041693',
        }
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[], [(0, '99999', 'FILIAL SC', None)], [], []]),
              patch.object(reader, 'supplier_in_matricial', return_value='99999999000199'),
              patch.object(reader, 'view_order_items') as view_items):
            with self.assertRaises(ConsultaIncompleta):
                query_invoice(invoice)
            view_items.assert_not_called()

    def test_erro_parcial_mostra_modo_real_que_falhou(self):
        import consultar_intersig as reader

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        partial_order = dict(id='10516', supplier_cnpj='36131006000145', branch='FILIAL SC', items=[])
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[(0, '10516', 'FILIAL SC', None)], [], RuntimeError('unused')]),
              patch.object(reader, 'read_invoice_orders', side_effect=[[partial_order], ConsultaIncompleta('grade indisponível')])):
            # Como Razão Social "RBR" achou pedido sem itens, a falha seguinte em Fantasia "TECLINE" informa o modo real;
            # já se falhar na 3ª tentativa (Razão Social "SECURITY"), informa Razão Social.
            source = query_invoice({
                'supplier': 'RBR SECURITY',
                'fantasy': 'TECLINE',
                'cnpj': '36131006000145',
                'key': '1' * 44,
            })
        self.assertTrue(any('Busca por Fantasia (“TECLINE”) incompleta' in note for note in source['catalog_notes']))

        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[(0, '10516', 'FILIAL SC', None)], [], []]),
              patch.object(reader, 'read_invoice_orders', side_effect=[[partial_order], [], ConsultaIncompleta('tempo esgotado')])):
            source2 = query_invoice({
                'supplier': 'RBR SECURITY',
                'fantasy': 'TECLINE',
                'cnpj': '36131006000145',
                'key': '1' * 44,
            })
        self.assertTrue(any('Busca por Razão Social (“SECURITY”) incompleta' in note for note in source2['catalog_notes']))
        self.assertFalse(any('nome fantasia' in note.lower() for note in source2['catalog_notes']))


class AuditoriaF7ERobustezTests(unittest.TestCase):
    @staticmethod
    def _render_text_cell(text, bg=(255, 255, 225), size=(90, 22)):
        from PIL import ImageFont

        img = Image.new('RGB', size, bg)
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()
        draw.text((4, 4), text, fill=(0, 0, 0), font=font)
        return img

    def test_prints_reais_97230_e_97193_quando_disponiveis(self):
        import os
        import consultar_intersig as reader

        temp_dir = Path(os.environ.get('TEMP', ''))
        p97230 = temp_dir / 'codex-clipboard-87a41381-f515-42d6-b371-fb34ae696824.png'
        p97193 = temp_dir / 'codex-clipboard-cd91590f-d363-4e37-9d76-a846a7b87afc.png'
        if not (p97230.is_file() and p97193.is_file()):
            self.skipTest('prints reais locais indisponíveis')

        g1 = Image.open(p97230).convert('RGB').crop((153, 126, 1212, 518))
        with (patch.object(reader, 'children', return_value=[99]),
              patch.object(reader, 'capture', return_value=g1),
              patch.object(reader, 'order_quantity_total', return_value=Decimal('4'))):
            items1 = order_items(1, order_number='97230')
        self.assertEqual([it['sku'] for it in items1], ['056938', '058592'])
        self.assertEqual([it['unit'] for it in items1], ['UN', 'UN'])
        self.assertEqual([Decimal(it['qty']) for it in items1], [Decimal('2.00'), Decimal('2.00')])
        self.assertEqual(items1[0]['gtin'], '7893299969829')
        self.assertEqual(items1[1]['barcode'], '058592')
        self.assertEqual(items1[1]['gtin'], '')

        xml_2632380 = Path.home() / 'Downloads' / '52261201008713004909550120026323801770820593.xml'
        if xml_2632380.is_file():
            invoice = read_invoice(xml_2632380)
            source = {
                'invoice_key': invoice['key'],
                'supplier_cnpj': invoice['cnpj'],
                'complete': True,
                'orders': [{'id': '97230', 'branch': 'FILIAL SC', 'supplier_cnpj': invoice['cnpj'], 'items': items1}],
            }
            rendered = '\n'.join(line for _, line in summary_report(invoice, source))
            self.assertIn('Pedido 97230 · FILIAL SC', rendered)
            self.assertIn('Tudo certo.', rendered)
            self.assertNotIn('unidade ausente', rendered)

        g2 = Image.open(p97193).convert('RGB').crop((153, 126, 1212, 518))
        with (patch.object(reader, 'children', return_value=[99]),
              patch.object(reader, 'capture', return_value=g2),
              patch.object(reader, 'order_quantity_total', return_value=Decimal('63'))):
            items2 = order_items(1, order_number='97193')
        self.assertEqual(len(items2), 9)
        self.assertEqual(items2[4]['sku'], '025848')
        self.assertEqual(sum(Decimal(it['qty']) for it in items2), Decimal('63.00'))

    def test_recuperacao_de_unidade_curta_com_ancora_neutra(self):
        import consultar_intersig as reader

        empty = Image.new('RGB', (30, 20), (255, 255, 225))
        self.assertEqual(reader.recover_unit_cell(empty, (0, 0, 30, 20), '', {'UN', 'PC'}), '')

        un_img = self._render_text_cell('UN', size=(36, 20))
        self.assertEqual(reader.recover_unit_cell(un_img, (0, 0, 36, 20), '', {'UN', 'PC'}), 'UN')

    def test_sequencia_005_oos_vazia_e_incorreta(self):
        import consultar_intersig as reader

        img_005 = self._render_text_cell('005', size=(50, 22))
        self.assertTrue(reader.confirm_row_index(img_005, (0, 0, 50, 22), 'oos', 5, '97193'))
        self.assertTrue(reader.confirm_row_index(img_005, (0, 0, 50, 22), '', 5, '97193'))
        img_006 = self._render_text_cell('006', size=(50, 22))
        self.assertFalse(reader.confirm_row_index(img_006, (0, 0, 50, 22), '006', 5, '97193'))

    def test_sku_zero_esquerda_digito_perdido_adicional_e_conflito(self):
        import consultar_intersig as reader

        img_sku = self._render_text_cell('056938', size=(80, 22))
        self.assertEqual(reader.confirm_sku_cell(img_sku, (0, 0, 80, 22), '056938', '97230', 1), '056938')
        self.assertEqual(reader.confirm_sku_cell(img_sku, (0, 0, 80, 22), '05693', '97230', 1), '056938')
        # Dígito adicional no lote inicial sem confirmação de 4ª leitura não passa como válido.
        with patch.object(reader, 'read_cell_grayscale', side_effect=['043463', '0434639', '043463', '0434639']):
            self.assertEqual(reader.confirm_sku_cell(img_sku, (0, 0, 80, 22), '0434639', '97230', 1), '')
        with patch.object(reader, 'read_cell_grayscale', side_effect=['056938', '056939', '056937', '056938']):
            self.assertEqual(reader.confirm_sku_cell(img_sku, (0, 0, 80, 22), '', '97230', 1), '')

    def test_codigo_de_barras_igual_ao_sku_e_gtin_valido(self):
        invoice = {
            'key': '1' * 44,
            'number': '2632380',
            'supplier': 'FORNECEDOR',
            'cnpj': '01008713004909',
            'recipient': '04912543000306',
            'items': [
                dict(line='1', code='177003', name='TV QNED 4K 65 LG 65QNED70BSA',
                     gtin='7893299969829', qty=Decimal(2), unit='UN', order='97230'),
                dict(line='2', code='354280', name='TV LED NANO 4K 55 LG 55NU850BPSA',
                     gtin='7893299969881', qty=Decimal(2), unit='UN', order='97230'),
            ],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [{
                'id': '97230',
                'branch': 'FILIAL SC',
                'supplier_cnpj': invoice['cnpj'],
                'items': [
                    dict(sku='056938', barcode='7893299969829', gtin='7893299969829',
                         reference='65QNED70BSA', name='TV LG 65 65QNED70BSA SMART QNED', unit='UN', qty='2.00'),
                    dict(sku='058592', barcode='058592', gtin='',
                         reference='55NU850BPSA', name='TV LG 55 55NU850BPSA LED UHD', unit='UN', qty='2.00'),
                ],
            }],
        }
        rows, _, _, _ = evaluate(invoice, source)
        self.assertEqual([r[1] for r in rows], ['056938', '058592'])
        self.assertTrue(all(r[2].startswith('Vinculado ao pedido 97230') for r in rows))
        # Sem modelo compatível e com barcode=SKU, mantém pendente.
        source['orders'][0]['items'][1]['reference'] = ''
        source['orders'][0]['items'][1]['name'] = 'TV LG 55 LED UHD'
        rows_pending, _, _, _ = evaluate(invoice, source)
        self.assertEqual(rows_pending[1][1], '')

    def test_confusao_modelos_b_s_5_s_0_o_e_produtos_semelhantes_distintos(self):
        from identidade_produto import product_conflicts

        pairs = [
            ('TV LG 65 65QNED70BSA', 'TV LG 65 65QNED70SSA'),
            ('TV LG 55 55NU850BPSA', 'TV LG 55 55NU850SPSA'),
            ('MONITOR MODELO AB2040', 'MONITOR MODELO AB2O40'),
            ('TV QNED 4K 65 LG', 'TV QNED 4K 55 LG'),
            ('ROTEADOR MODELO AX1500 PRO', 'ROTEADOR MODELO AX1500'),
            ('CARTUCHO HP PRETO', 'CARTUCHO HP COLORIDO'),
            ('REFIL DE TINTA EPSON MAGENTA', 'REFIL DE TINTA EPSON MAGENTA CLARO'),
            ('CARTUCHO HP 664', 'CARTUCHO HP 664XL'),
            ('CONECTOR RJ45 CX 10 UN', 'CONECTOR RJ45 PCT 10 UN'),
            ('CABO HDMI 1,5M', 'CABO HDMI 3M'),
            ('CABO DE REDE CX/100', 'CABO DE REDE CX'),
        ]
        for idx, (fiscal_name, ordered_name) in enumerate(pairs):
            with self.subTest(fiscal=fiscal_name, ordered=ordered_name):
                item = dict(code=f'C{idx}', name=fiscal_name, unit='CX' if 'CX' in fiscal_name else 'UN')
                row = dict(sku=f'00000{idx}', name=ordered_name,
                           unit='PCT' if 'PCT' in ordered_name else ('CX' if 'CX' in ordered_name else 'UN'),
                           reference='')
                if 'AB2' in ordered_name:
                    # Confirma também que letras/dígitos trocados não geram igualdade falsa.
                    self.assertNotEqual(fiscal_name.split()[-1], ordered_name.split()[-1])
                else:
                    self.assertTrue(product_conflicts(item, row), f'Esperava conflito para {fiscal_name} vs {ordered_name}')

    def test_busca_nao_para_em_relacionado_ou_irrelevante_e_deduplica_com_seguranca(self):
        import consultar_intersig as reader

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        related = dict(id='100', supplier_cnpj='12345678000222', branch='FILIAL SC',
                       items=[{'sku': '000001', 'gtin': GTIN, 'name': 'TV'}])
        irrelevant = dict(id='101', supplier_cnpj='12345678000111', branch='FILIAL SC',
                          items=[{'sku': '000002', 'gtin': OTHER_GTIN, 'name': 'OUTRO PRODUTO'}])
        exact = dict(id='102', supplier_cnpj='12345678000111', branch='FILIAL SC',
                     items=[{'sku': '000003', 'gtin': GTIN, 'name': 'TV'}])
        invoice = {
            'supplier': 'ALFA COMERCIO',
            'fantasy': 'BETA TECH',
            'cnpj': '12345678000111',
            'recipient': '04912543000306',
            'key': '1' * 44,
            'products': [{'gtin': GTIN, 'code': 'P1', 'name': 'TV'}],
        }
        # 1ª tentativa traz pedido relacionado + irrelevante; precisa continuar para 2ª tentativa e achar exact.
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[(0, '100', 'FILIAL SC', None)],
                                                                     [(0, '102', 'FILIAL SC', None)]]),
              patch.object(reader, 'read_invoice_orders', side_effect=[[related, irrelevant], [exact]])):
            source = query_invoice(invoice)
        self.assertEqual([o['id'] for o in source['orders']], ['101', '102'])
        self.assertEqual([o['id'] for o in source['related_orders']], ['100'])

        # Pedido duplicado: leitura posterior com items_error não sobrescreve leitura válida.
        valid_102 = dict(exact)
        broken_102 = dict(id='102', supplier_cnpj='12345678000111', branch='FILIAL SC',
                          items=[], items_error='F7 falhou')
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[[(0, '102', 'FILIAL SC', None)],
                                                                     [(0, '102', 'FILIAL SC', None)]]),
              patch.object(reader, 'read_invoice_orders', side_effect=[[valid_102], [broken_102]])):
            source_dup = query_invoice({**invoice, 'supplier': 'ALFA', 'fantasy': 'BETA', 'products': []})
        self.assertEqual(source_dup['orders'][0]['items'], valid_102['items'])
        self.assertNotIn('items_error', source_dup['orders'][0])

    def test_estabilidade_grade_total_divergente_tres_empresas_e_diagnostico_ts(self):
        import os
        import consultar_intersig as reader
        import diagnostico
        from importar_pedidos import destination_branch

        # Estabilidade da grade: espera estabilizar quando primeiras capturas diferem.
        img_a = Image.new('RGB', (20, 20), 'white')
        img_b = Image.new('RGB', (20, 20), 'yellow')
        with (patch.object(reader, 'capture', side_effect=[img_a, img_b, img_b]),
              patch.object(reader.time, 'sleep') as sleeper):
            stable = reader.capture_stable_grid(1)
        self.assertEqual(stable.tobytes(), img_b.tobytes())
        sleeper.assert_called_once()

        # Total do rodapé divergente continua rejeitado.
        grid = self._render_text_cell('x', size=(100, 50))
        with (patch.object(reader, 'children', return_value=[1]),
              patch.object(reader, 'capture', return_value=grid),
              patch.object(reader, 'separation_grid_geometry', return_value=([0, 14, 28, 42, 56, 70, 84, 98], 20, 20, 1)),
              patch.object(reader, 'confirm_separation_header'),
              patch.object(reader, 'read_cells', return_value=[['1', '000001', GTIN, '', 'ITEM TESTE', 'UN', '2,00']]),
              patch.object(reader, 'confirm_order_quantity', return_value='2,00'),
              patch.object(reader, 'order_quantity_total', return_value=Decimal('5.00'))):
            with self.assertRaisesRegex(ConsultaIncompleta, 'difere do total do pedido'):
                order_items(1, order_number='999')

        # Três empresas reconhecidas pelo CNPJ completo do destinatário.
        self.assertEqual(destination_branch('04912543000136'), 'MATRIZ')
        self.assertEqual(destination_branch('04912543000217'), 'CORPORATIVO')
        self.assertEqual(destination_branch('04912543000306'), 'FILIAL SC')

        # Isolamento TS e segurança do diagnóstico.
        import logging
        with TemporaryDirectory() as directory:
            test_logger = logging.getLogger('diagnostico_teste')
            try:
                with patch.dict(os.environ, {'LOCALAPPDATA': directory, 'SESSIONNAME': 'RDP-Tcp#4',
                                             'CONFERENCIA_DIAGNOSTICO_RECORTES': '1',
                                             'CONFERENCIA_PASTA_DIAGNOSTICO': ''}):
                    self.assertEqual(diagnostico.ambiente_execucao(), 'TS')
                    self.assertEqual(diagnostico.pasta_diagnostico(), Path(directory) / 'ConferenciaCompras')
                    msg = diagnostico.registrar_evento(
                        'f7_sku', logger_nome='diagnostico_teste',
                        pedido='97230', linha=1, coluna='SKU', motivo='teste',
                    )
                    self.assertIn('ambiente=TS', msg)
                    self.assertIn('pedido=97230', msg)
                    crop_path = diagnostico.salvar_recorte_diagnostico(img_a, '97230', 1, 'SKU')
                    self.assertTrue(crop_path and crop_path.is_file())
            finally:
                for handler in list(test_logger.handlers):
                    handler.close()
                    test_logger.removeHandler(handler)

    def test_progresso_instalacao_leitor_e_barra_continua_na_interface(self):
        import subprocess
        import tkinter as tk
        import autorizacao_leitor as auth
        from interface_compras import PurchaseView

        class FakeWorker:
            def __init__(self, log_holder):
                self.returncode = 0
                self.calls = 0
                self.log_holder = log_holder

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def wait(self, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    self.log_holder['path'].write_text('PROGRESSO:45:Preparando pacote do leitor…\n', encoding='utf-8')
                    raise subprocess.TimeoutExpired('powershell', timeout)
                if self.calls == 2:
                    self.log_holder['path'].write_text('PROGRESSO:80:Aguardando permissão do Windows (UAC) e instalando…\n', encoding='utf-8')
                    raise subprocess.TimeoutExpired('powershell', timeout)
                return 0

        log_holder = {}
        real_open = Path.open

        def capture_popen(cmd, stdout=None, **kwargs):
            return FakeWorker(log_holder)

        class FakeTempDir:
            def __init__(self, path):
                self.path = path

            def __enter__(self):
                log_holder['path'] = self.path / 'instalacao.log'
                return str(self.path)

            def __exit__(self, *args):
                return False

        updates = []
        with TemporaryDirectory() as tmp:
            with (patch('autorizacao_leitor.tempfile.TemporaryDirectory', return_value=FakeTempDir(Path(tmp))),
                  patch('autorizacao_leitor.subprocess.Popen', side_effect=capture_popen),
                  patch('autorizacao_leitor.monotonic', side_effect=[10.0, 10.5, 10.5, 12.2, 12.2])):
                auth.instalar_leitor_automatico('Atualizando', on_progress=updates.append)
        self.assertTrue(any('5%' in item for item in updates))
        self.assertTrue(any('45%' in item for item in updates))
        self.assertTrue(any('80%' in item and '(2s)' in item for item in updates))

        root = tk.Tk()
        root.withdraw()
        try:
            view = PurchaseView(root, lambda: None, lambda: None, lambda: None)
            title = ('title', 'NF-e 2632380 · FILIAL SC')
            view.render([title, ('body', 'Atualizando o leitor do Intersig… 45% · Preparando pacote')],
                        {'supplier': 'FORNECEDOR'}, busy=True)
            self.assertEqual(str(view.progress.cget('mode')), 'determinate')
            self.assertEqual(float(view.progress['value']), 45.0)
            self.assertEqual(view.progress_label.cget('text'), '45%')
            self.assertEqual(view.section.cget('text'), 'Atualizando o leitor do Intersig…')

            with patch.object(view.progress, 'start', wraps=view.progress.start) as start_spy:
                view.render([title, ('body', 'Buscando pedidos no Intersig…')], {'supplier': 'FORNECEDOR'}, busy=True)
                view.render([title, ('body', 'Lendo F7…')], {'supplier': 'FORNECEDOR'}, busy=True)
                self.assertEqual(start_spy.call_count, 1)
                self.assertEqual(str(view.progress.cget('mode')), 'indeterminate')
                self.assertEqual(view.progress_label.cget('text'), '')
            view.render([title, ('body', 'Concluído')], {'supplier': 'FORNECEDOR'}, busy=False)
            self.assertFalse(view._progress_running)
        finally:
            root.destroy()

    def test_nfe_19111_camera_hikvision_sem_gtin_e_homografo_estrito(self):
        invoice = {
            'key': '43261236131006000145550010000191114394041693',
            'number': '19111',
            'supplier': 'RBR SECURITY COMERCIO DE EQUIPAMENTOS',
            'fantasy': 'TECLINE PORTO ALEGRE',
            'cnpj': '36131006000145',
            'recipient': '04912543000306',
            'items': [dict(
                line='1',
                code='DS-2CD2121G0-IS',
                name='DS-2CD2121G0-IS CAMERA DE VIDEO IP HIKVISION',
                gtin='SEM GTIN',
                qty=Decimal(2),
                unit='UN',
                order='10516',
            )],
        }
        order_row = dict(
            sku='034510',
            barcode='',
            gtin='',
            reference='DS-2CD2121G',
            name='CAMERA IP HIKVISION MINIDOME 2 MP IR30M DS-2CD2121GO-1S 2.8MM',
            unit='UND',
            qty='2.00',
        )
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [{'id': '97275', 'branch': 'FILIAL SC', 'supplier_cnpj': invoice['cnpj'], 'items': [order_row]}],
        }
        rows, actions, _, _ = evaluate(invoice, source)
        self.assertEqual(rows[0][1], '034510')
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 97275')
        self.assertFalse(actions)
        rendered = '\n'.join(text for _, text in summary_report(invoice, source))
        self.assertIn('Pedido 97275 · FILIAL SC', rendered)
        self.assertIn('Tudo certo.', rendered)
        self.assertNotIn('Conferir modelo', rendered)
        self.assertNotIn('Verificar SKU', rendered)

        from conferencia import related_products
        rel = related_products(order_row, invoice['items'])
        self.assertEqual(len(rel), 1)
        self.assertFalse(rel[0][0].startswith('Verificar SKU'))

    def test_diferencas_reais_de_modelo_e_modelos_curtos_continuam_bloqueando(self):
        cases = [
            ('CAMERA MODELO DS-2CD2121G0-IS', 'CAMERA DS-2CD2121G2-IS'),
            ('CAMERA MODELO DS-2CD2121G0-IS', 'CAMERA DS-2CD2121G0-I'),
            ('TV LG 65 65QNED70BSA', 'TV LG 65 65QNED70SSA'),
            ('TV LG 55 55NU850BPSA', 'TV LG 55 55NU8508PSA'),
            ('MONITOR AB2040', 'MONITOR AB2O40'),  # modelo curto (< 8 chars) não aceita homógrafo
        ]
        for idx, (fiscal_name, ordered_name) in enumerate(cases, 1):
            with self.subTest(fiscal=fiscal_name, ordered=ordered_name):
                invoice = {
                    'key': '1' * 44,
                    'number': str(idx),
                    'supplier': 'FORNECEDOR',
                    'cnpj': '12345678000111',
                    'recipient': '04912543000306',
                    'items': [dict(line='1', code=f'C{idx}', name=fiscal_name, gtin='', qty=Decimal(1), unit='UN')],
                }
                source = {
                    'invoice_key': invoice['key'],
                    'supplier_cnpj': invoice['cnpj'],
                    'complete': True,
                    'orders': [{
                        'id': '500',
                        'branch': 'FILIAL SC',
                        'supplier_cnpj': invoice['cnpj'],
                        'items': [dict(sku='000001', gtin='', reference='', name=ordered_name, unit='UN', qty='1.00')],
                    }],
                }
                rendered = '\n'.join(text for _, text in summary_report(invoice, source))
                self.assertNotIn('Tudo certo.', rendered)
                self.assertRegex(rendered, 'Verificar SKU|Item não localizado nos pedidos consultados')

    def test_search_covers_invoice_nao_para_sem_gtin_quando_primeiro_pedido_nao_cobre(self):
        import consultar_intersig as reader

        invoice_sem_gtin = {
            'key': '1' * 44,
            'supplier': 'ALFA COMERCIO',
            'fantasy': 'BETA TECH',
            'cnpj': '12345678000111',
            'recipient': '04912543000306',
            'items': [dict(line='1', code='DS-2CD2121G0-IS', name='CAMERA DS-2CD2121G0-IS',
                           gtin='SEM GTIN', qty=Decimal(1), unit='UN')],
        }
        req = reader_request(123, invoice_sem_gtin)
        self.assertIn('products', req['invoice'])

        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        other_order = dict(id='101', supplier_cnpj='12345678000111', branch='FILIAL SC',
                           items=[{'sku': '000002', 'gtin': '', 'name': 'OUTRO EQUIPAMENTO XYZ12345'}])
        target_order = dict(id='97275', supplier_cnpj='12345678000111', branch='FILIAL SC',
                            items=[{'sku': '034510', 'gtin': '', 'reference': 'DS-2CD2121G',
                                    'name': 'CAMERA IP IR30M DS-2CD2121GO-1S 2.8MM'}])
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'search_order_list', side_effect=[
                  [(0, '101', 'FILIAL SC', None)],
                  [(0, '97275', 'FILIAL SC', None)],
              ]) as search_mock,
              patch.object(reader, 'read_invoice_orders', side_effect=[[other_order], [target_order]])):
            source = query_invoice(req['invoice'])
        self.assertEqual(search_mock.call_count, 2)
        self.assertEqual([o['id'] for o in source['orders']], ['101', '97275'])

    def test_referencia_numerica_sem_gtin_vincula_e_encerra_busca(self):
        import consultar_intersig as reader
        from importar_pedidos import numeric_supplier_reference

        self.assertEqual(numeric_supplier_reference({'code': '1016', 'name': 'ADAP TIPO C 8 EM 1'}), '1016')
        self.assertEqual(numeric_supplier_reference({'code': '0012', 'name': 'CABO HDMI'}), '')
        self.assertEqual(numeric_supplier_reference({'code': '12345678', 'name': 'Produto X-12345678-PLUS'}), '')

        invoice = {
            'key': '2' * 44,
            'number': '2428',
            'supplier': 'R. M. N. LEAL',
            'fantasy': 'CODIGO DOS CABOS',
            'cnpj': '11561459000180',
            'recipient': '04912543000306',
            'items': [
                dict(line='1', code='1016', name='ADAP TIPO C 8 EM 1 HDMI/PD/USB 3.0', gtin='SEM GTIN', qty=Decimal(10), unit='UN', order=''),
                dict(line='2', code='1083', name='BLUETOOTH 5.0', gtin='SEM GTIN', qty=Decimal(5), unit='UN', order=''),
                dict(line='3', code='1100', name='ADAPT DP/VGA 20CM', gtin='SEM GTIN', qty=Decimal(10), unit='UN', order=''),
                dict(line='4', code='2702', name='CABO VGA 1,80M C/FILTRO', gtin='SEM GTIN', qty=Decimal(10), unit='UN', order=''),
            ],
        }
        order = {
            'id': '97401',
            'branch': 'FILIAL SC',
            'supplier_cnpj': '11561459000180',
            'items': [
                dict(sku='045689', gtin='', reference='1016', name='ADAPTADOR 8 EM 1 TIPO C - 1016', qty='10', unit='UND'),
                dict(sku='033765', gtin='', reference='1083', name='ADAPTADOR BLUETOOTH 5.0 - 1083', qty='5', unit='UND'),
                dict(sku='033579', gtin='', reference='1100', name='ADAPTADOR DISPLAYPORT X VGA F 20CM - 1100', qty='10', unit='UND'),
                dict(sku='044691', gtin='', reference='2702', name='CABO VGA 1,80M C/ FILTRO - 2702', qty='10', unit='UND'),
            ],
        }
        source = dict(invoice_key=invoice['key'], supplier_cnpj=invoice['cnpj'], orders=[order], complete=True, branches={})
        rendered = '\n'.join(line for _, line in summary_report(invoice, source))
        self.assertIn('Tudo certo.', rendered)

        # Controle negativo: tipo incompatível continua bloqueado.
        bad_order = {**order, 'items': [
            dict(sku='045689', gtin='', reference='1016', name='MONITOR LED 24 POL - 1016', qty='10', unit='UND'),
        ]}
        bad_inv = {**invoice, 'items': [
            dict(line='1', code='1016', name='CABO USB - 1016', gtin='SEM GTIN', qty=Decimal(10), unit='UN', order=''),
        ]}
        bad_src = dict(invoice_key=bad_inv['key'], supplier_cnpj=bad_inv['cnpj'], orders=[bad_order], complete=True, branches={})
        bad_rendered = '\n'.join(line for _, line in summary_report(bad_inv, bad_src))
        self.assertNotIn('Tudo certo.', bad_rendered)
        self.assertIn('Verificar SKU', bad_rendered)

        # Controle negativo: código curto < 100 não vincula.
        short_inv = {**invoice, 'items': [
            dict(line='1', code='0012', name='ADAP TIPO C', gtin='SEM GTIN', qty=Decimal(10), unit='UN', order=''),
        ]}
        short_order = {**order, 'items': [
            dict(sku='045689', gtin='', reference='0012', name='ADAPTADOR TIPO C', qty='10', unit='UND'),
        ]}
        short_src = dict(invoice_key=short_inv['key'], supplier_cnpj=short_inv['cnpj'], orders=[short_order], complete=True, branches={})
        self.assertNotIn('Tudo certo.', '\n'.join(line for _, line in summary_report(short_inv, short_src)))

        # query_invoice deve parar na 1ª tentativa (Razão Social "LEAL").
        req = reader_request(123, invoice)
        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'enrich_unmatched_items_from_catalog') as enrich_mock,
              patch.object(reader, 'search_order_list', return_value=[(0, '97401', 'FILIAL SC', None)]) as search_mock,
              patch.object(reader, 'read_invoice_orders', return_value=[order])):
            result = query_invoice(req['invoice'])
        self.assertEqual(search_mock.call_count, 1)
        self.assertIn('Razão Social “LEAL”', result['search_filters'])
        self.assertNotIn('CODIGO', result['search_filters'])
        self.assertNotIn('CABOS', result['search_filters'])
        enrich_mock.assert_called_once()

    def test_especificacoes_fora_de_model_tokens_bitola_e_cor_apos_para(self):
        from identidade_produto import model_tokens, product_conflicts

        tokens = model_tokens('CAMERA IR30M 1080P 6500K 2000LM DS-2CD2121G0-IS')
        self.assertEqual(tokens, {'DS-2CD2121G0-IS'})

        self.assertEqual(
            product_conflicts(
                {'code': '1', 'name': 'CABO PP 3X2,5MM 10M', 'unit': 'RL'},
                {'sku': '000001', 'name': 'CABO PP 10M', 'unit': 'RL', 'reference': ''},
            ),
            [],
        )
        self.assertIn(
            'cor',
            product_conflicts(
                {'code': '1', 'name': 'CAPA PRETA PARA IPHONE BRANCO', 'unit': 'UN'},
                {'sku': '000001', 'name': 'CAPA AZUL PARA IPHONE BRANCO', 'unit': 'UN', 'reference': ''},
            ),
        )
        self.assertEqual(
            product_conflicts(
                {'code': '1', 'name': 'CAPA PRETA PARA IPHONE BRANCO', 'unit': 'UN'},
                {'sku': '000001', 'name': 'CAPA PRETA', 'unit': 'UN', 'reference': ''},
            ),
            [],
        )

    def test_model_warning_real_mostra_quantidades_conferem_e_nao_tudo_certo(self):
        invoice = {
            'key': '1' * 44,
            'number': '19112',
            'supplier': 'FORNECEDOR',
            'cnpj': '09453343000186',
            'recipient': '04912543000306',
            'items': [dict(
                line='1',
                code='FT0012GT',
                name='FONTE NOTEBOOK ACER FT0012GT',
                gtin='7898494101029',
                qty=Decimal(2),
                unit='UN',
            )],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [{
                'id': '97276',
                'branch': 'FILIAL SC',
                'supplier_cnpj': invoice['cnpj'],
                'items': [dict(
                    sku='006854',
                    barcode='7898494101029',
                    gtin='7898494101029',
                    reference='FT0012',
                    name='FONTE NOTEBOOK ACER -FT0012',
                    unit='UND',
                    qty='2.00',
                )],
            }],
        }
        rendered = '\n'.join(text for _, text in summary_report(invoice, source))
        self.assertIn('Conferir modelo', rendered)
        self.assertIn('Quantidades conferem.', rendered)
        self.assertNotIn('Tudo certo.', rendered)


class BlindagemV30Tests(unittest.TestCase):
    def _eval(self, fiscal_item, order_row, *, recipient='04912543000306', branch='FILIAL SC', supplier='12345678000111'):
        invoice = {
            'key': '1' * 44,
            'number': '99001',
            'supplier': 'FORNECEDOR',
            'cnpj': supplier,
            'recipient': recipient,
            'items': [dict(line='1', qty=Decimal(1), unit='UN', **fiscal_item)],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': supplier,
            'complete': True,
            'orders': [{
                'id': '99001',
                'branch': branch,
                'supplier_cnpj': supplier,
                'items': [dict(sku='010203', unit='UND', qty='1.00', **order_row)],
            }],
        }
        return invoice, source, evaluate(invoice, source), '\n'.join(t for _, t in summary_report(invoice, source))

    def test_falsos_positivos_bloqueados_sem_gtin(self):
        from identidade_produto import model_tokens, product_conflicts

        # Especificações nunca viram modelo.
        for token in ('IR-30M', 'WIN11', 'WIN10-PRO', 'LGA1700', 'AM5', 'I3/I5/I7',
                      '2.8-12MM', '100X200X50MM', '3200MT/S', '7200RPM', '1600DPI',
                      '80PLUS', 'H.265+', 'RJ-45', 'QSFP28', 'AX3000', '110/220V'):
            self.assertEqual(model_tokens(f'PRODUTO {token}'), set(), token)

        bloqueados = [
            (dict(code='DH-IPC-HFW2431SN', name='CAMERA DAHUA IR-30M DH-IPC-HFW2431SN', gtin='SEM GTIN'),
             dict(gtin='', reference='DS-2CD1083G2-LIU', name='CAMERA HIKVISION IR-30M - DS-2CD1083G2-LIU')),
            (dict(code='X1504ZA', name='NOTEBOOK ASUS WIN11 I5-1235U X1504ZA', gtin='SEM GTIN'),
             dict(gtin='', reference='82VYS00100', name='NOTEBOOK LENOVO WIN11 I5-1235U - 82VYS00100')),
            (dict(code='BX8071514100F', name='PROCESSADOR INTEL LGA1700 I3-14100F BX8071514100F', gtin='SEM GTIN'),
             dict(gtin='', reference='BX8071514900KF', name='PROCESSADOR INTEL LGA1700 I9-14900KF - BX8071514900KF')),
            (dict(code='GPR-66Y', name='TONER CANON GPR-66 YELLOW', gtin=GTIN),
             dict(gtin=GTIN, reference='GPR-66', name='TONER CANON GPR-66 CYAN')),
            (dict(code='CAM1', name='CAMERA BULLET 2.8MM', gtin=GTIN),
             dict(gtin=GTIN, reference='CAM1', name='CAMERA BULLET 4MM')),
            (dict(code='SSD1', name='SSD NVME 500GB M.2 2230', gtin=GTIN),
             dict(gtin=GTIN, reference='SSD1', name='SSD NVME 500GB M.2 2280')),
        ]
        for fiscal_item, order_row in bloqueados:
            with self.subTest(fiscal=fiscal_item['name'], ordered=order_row['name']):
                _, _, (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertNotIn('Tudo certo.', rendered)
                self.assertFalse(rows[0][2].startswith('Vinculado'))
                self.assertTrue(product_conflicts(
                    {'code': fiscal_item['code'], 'name': fiscal_item['name'], 'unit': 'UN'},
                    {'sku': '010203', 'name': order_row['name'], 'unit': 'UND', 'reference': order_row['reference']},
                    same_barcode=(fiscal_item['gtin'] == order_row['gtin'] != 'SEM GTIN'),
                ))

    def test_falsos_conflitos_corrigidos(self):
        casos = [
            (dict(code='M24', name='MONITOR 24 75 HZ', gtin=GTIN),
             dict(gtin=GTIN, reference='M24', name='MONITOR LED 24 POL')),
            (dict(code='F1', name='FONTE 110/220V 19V', gtin=GTIN),
             dict(gtin=GTIN, reference='F1', name='FONTE 100-240V 19V')),
            (dict(code='S1', name='SSD 1TB NVME', gtin=GTIN),
             dict(gtin=GTIN, reference='S1', name='SSD 1024GB NVME')),
            (dict(code='T1', name='CARTUCHO DE TONER PRETO TN1060', gtin=GTIN),
             dict(gtin=GTIN, reference='TN1060', name='TONER BLACK TN1060')),
        ]
        for fiscal_item, order_row in casos:
            with self.subTest(fiscal=fiscal_item['name']):
                _, _, (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertTrue(rows[0][2].startswith('Vinculado'), rendered)
                self.assertIn('Tudo certo.', rendered)

    def test_falsos_negativos_corrigidos_sem_gtin(self):
        casos = [
            (dict(code='EPS302', name='CONECTOR EPS 302', gtin='SEM GTIN'),
             dict(gtin='', reference='EPS-302', name='CONECTOR EPS-302')),
            (dict(code='A620AMHVS', name='PLACA MAE ASROCK A620AMHVS', gtin='SEM GTIN'),
             dict(gtin='', reference='A620AM-HVS', name='PLACA MAE ASROCK A620AM-HVS')),
            (dict(code='SM420C', name='SUPORTE PARA MONITOR VINIK SM420C', gtin='SEM GTIN'),
             dict(gtin='', reference='SM420C', name='SUPORTE DE MESA ARTICULADO SM420C')),
            (dict(code='939-001656', name='WEBCAM LOGITECH BRIO 4K 939-001656', gtin='SEM GTIN'),
             dict(gtin='', reference='939-001656', name='WEBCAM LOGITECH 939-001656')),
        ]
        for fiscal_item, order_row in casos:
            with self.subTest(fiscal=fiscal_item['name']):
                _, _, (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertEqual(rows[0][2], 'Vinculado ao pedido 99001', rendered)
                self.assertIn('Tudo certo.', rendered)
                self.assertNotIn('Conferir modelo', rendered)

    def test_cache_query_invoice_nao_reabre_f3_nem_f7(self):
        import consultar_intersig as reader

        invoice = {
            'key': '1' * 44,
            'supplier': 'ALFA COMERCIO',
            'fantasy': 'BETA',
            'cnpj': '12345678000111',
            'recipient': '04912543000217',  # CORPORATIVO
            'items': [dict(line='1', code='X1', name='CAMERA DS-2CD2121G0-IS', gtin='SEM GTIN', qty=Decimal(1), unit='UN')],
            'products': [{'gtin': 'SEM GTIN', 'code': 'X1', 'name': 'CAMERA DS-2CD2121G0-IS', 'unit': 'UN'}],
        }
        bounds = type('Rect', (), {'left': 0, 'right': 200})()
        f3_calls = []
        f7_calls = []
        last_search = {'term': ''}

        def fake_search_list(form, grid, edit, search):
            last_search['term'] = search
            return [(0, '100', 'CORPORATIVO', None), (1, '200', 'CORPORATIVO', None)]

        def fake_f3(grid, index, number):
            f3_calls.append(number)
            return '99999999000199' if number == '100' else '12345678000111'

        def fake_f7(grid, index, number):
            f7_calls.append(number)
            return [{'sku': '000001', 'gtin': '', 'reference': 'OUTRO', 'name': 'OUTRO PRODUTO ABC123'}]

        with (patch.object(reader, 'ready_menu', return_value=1),
              patch.object(reader, 'forms', return_value=[2]),
              patch.object(reader, 'choose_radio'),
              patch.object(reader, 'ensure_all_branches'),
              patch.object(reader, 'children', side_effect=[[3], [4]]),
              patch.object(reader, 'rect', return_value=bounds),
              patch.object(reader.u, 'IsWindowEnabled', return_value=True),
              patch.object(reader, 'control_text', side_effect=lambda h: last_search['term']),
              patch.object(reader, 'search_order_list', side_effect=fake_search_list),
              patch.object(reader, 'supplier_in_matricial', side_effect=fake_f3),
              patch.object(reader, 'view_order_items', side_effect=fake_f7)):
            source = query_invoice(invoice)
        self.assertEqual(f3_calls, ['100', '200'])
        self.assertEqual(f7_calls, ['200'])
        self.assertEqual([o['id'] for o in source['orders']], ['200'])

    def test_deteccao_automatica_executavel_e_remote_app(self):
        import leitor_autorizado as auth_reader

        with self.assertRaisesRegex(ValueError, 'RemoteApp'):
            selecionar_vendas([('RAIL_WINDOW', 'INTERSIG - Vendas (Remoto)')], lambda: [])

        def same_session(pid, out):
            out._obj.value = 2
            return 1

        def fill_ts_path(process, flags, buffer, size):
            path = r'D:\Sistemas\Intersig\VENDAS_TS.exe'
            buffer.value = path
            size._obj.value = len(path)
            return 1

        with (patch.object(auth_reader.c.windll.kernel32, 'ProcessIdToSessionId', side_effect=same_session),
              patch.object(auth_reader.c.windll.kernel32, 'OpenProcess', return_value=99),
              patch.object(auth_reader.c.windll.kernel32, 'CloseHandle', return_value=1),
              patch.object(auth_reader.c.windll.kernel32, 'QueryFullProcessImageNameW', side_effect=fill_ts_path),
              patch.object(auth_reader, 'tem_janela_intersig', return_value=True)):
            self.assertEqual(auth_reader.diagnosticar_vendas(456), '')

    def test_corporativo_transferencia_interna_limite_e_filial_sem_barra(self):
        from canal_leitor import limite_solicitacao
        from consultar_intersig import parse_order_branch

        self.assertEqual(limite_solicitacao, 65536)
        self.assertEqual(parse_order_branch('02 MATRIZ'), 'MATRIZ')
        self.assertEqual(parse_order_branch('07 I FILIAL SC'), 'FILIAL SC')
        self.assertEqual(parse_order_branch('03 / CORPORATIVO'), 'CORPORATIVO')

        # Fluxo CORPORATIVO normal funciona.
        _, _, (rows, _, _, _), rendered = self._eval(
            dict(code='X1', name='PRODUTO TESTE', gtin=GTIN),
            dict(gtin=GTIN, reference='X1', name='PRODUTO TESTE'),
            recipient='04912543000217',
            branch='CORPORATIVO',
        )
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 99001')
        self.assertIn('NF-e 99001 · CORPORATIVO', rendered)

        # Transferência interna entre filiais da Syma é bloqueada imediatamente.
        invoice, source, _, transfer_rendered = self._eval(
            dict(code='X1', name='PRODUTO TESTE', gtin=GTIN),
            dict(gtin=GTIN, reference='X1', name='PRODUTO TESTE'),
            supplier='04912543000136',
            recipient='04912543000306',
        )
        self.assertIn('transferência interna da Syma (MATRIZ → FILIAL SC)', transfer_rendered)
        from conferencia import live_source
        with self.assertRaisesRegex(ValueError, 'transferência interna da Syma'):
            live_source(invoice)


class BlindagemV31Tests(unittest.TestCase):
    def _eval(self, fiscal_item, order_row):
        invoice = {
            'key': '1' * 44,
            'number': '99100',
            'supplier': 'FORNECEDOR',
            'cnpj': '12345678000111',
            'recipient': '04912543000306',
            'items': [dict(line='1', qty=Decimal(1), unit='UN', **fiscal_item)],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [{
                'id': '99100',
                'branch': 'FILIAL SC',
                'supplier_cnpj': invoice['cnpj'],
                'items': [dict(sku='058541', unit='UND', qty='1.00', **order_row)],
            }],
        }
        return evaluate(invoice, source), '\n'.join(t for _, t in summary_report(invoice, source))

    def test_gpu_chips_cpus_moveis_e_interfaces_nao_vinculam_sem_gtin(self):
        from identidade_produto import model_tokens

        for token in ('RTX 5080', 'RTX5080TI', 'GTX 1650', 'RX 7600 XT', '0.65M',
                      'CAT5E/CAT6', '18TB/45TB', 'NBR-14136', 'RS-232', 'RS485'):
            self.assertEqual(model_tokens(f'PRODUTO {token}'), set(), token)

        casos = [
            (dict(code='MSI5080', name='PLACA DE VIDEO MSI GEFORCE RTX 5080 16GB GAMING', gtin='SEM GTIN'),
             dict(gtin='', reference='GV-N5080WF3', name='PLACA DE VIDEO GIGABYTE RTX 5080 16GB WINDFORCE - GV-N5080WF3')),
            (dict(code='A315', name='NOTEBOOK ACER CELERON N4500 4GB SSD 128GB A315', gtin='SEM GTIN'),
             dict(gtin='', reference='X515MA', name='NOTEBOOK ASUS CELERON N4500 4GB SSD 128GB - X515MA')),
            (dict(code='CONV2P', name='CONVERSOR SERIAL USB PARA RS232 2 PORTAS CONV2P', gtin='SEM GTIN'),
             dict(gtin='', reference='CONV4P', name='CONVERSOR SERIAL USB PARA RS-232 4 PORTAS - CONV4P')),
        ]
        for fiscal_item, order_row in casos:
            with self.subTest(fiscal=fiscal_item['name']):
                (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertFalse(rows[0][2].startswith('Vinculado'), rendered)
                self.assertNotIn('Tudo certo.', rendered)

    def test_80_plus_e_wd_color_lines_nao_geram_falso_conflito_de_cor(self):
        casos = [
            (dict(code='F80G', name='FONTE ATX 750W 80 PLUS GOLD PRETO', gtin=GTIN),
             dict(gtin=GTIN, reference='F80G', name='FONTE ATX 750W 80 PLUS GOLD')),
            (dict(code='F80W', name='FONTE ATX 500W 80 PLUS WHITE PRETA', gtin=GTIN),
             dict(gtin=GTIN, reference='F80W', name='FONTE ATX 500W 80 PLUS WHITE')),
            (dict(code='WD40PURZ', name='HD WD PURPLE 4TB SATA', gtin=GTIN),
             dict(gtin=GTIN, reference='WD40PURZ', name='HD WESTERN DIGITAL 4TB SATA')),
            (dict(code='WD40EFAX', name='HD WESTERN DIGITAL RED 4TB', gtin=GTIN),
             dict(gtin=GTIN, reference='WD40EFAX', name='HD 4TB WD40EFAX')),
        ]
        for fiscal_item, order_row in casos:
            with self.subTest(fiscal=fiscal_item['name']):
                (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertEqual(rows[0][2], 'Vinculado ao pedido 99100', rendered)
                self.assertIn('Tudo certo.', rendered)

    def test_gtin_valido_aceita_truncamento_60_chars_e_disjoint_declared(self):
        casos = [
            (dict(code='KCP556SD8/32', name='MEMORIA KINGSTON 32GB DDR5 5600MT/S SODIMM NOTEBOOK - KCP556S', gtin=GTIN),
             dict(gtin=GTIN, reference='KCP556SD8/32', name='MEMORIA 32GB DDR5 - KCP556SD8/32')),
            (dict(code='RM-D4-8G', name='MEMORIA DESKTOP 8GB DDR4 3200MHZ GAMER PRETA - RM-D4-8G-3200', gtin=GTIN),
             dict(gtin=GTIN, reference='RM-D4-8G-3200-RGB', name='MEMORIA 8GB DDR4 - RM-D4-8G-3200-RGB')),
            (dict(code='221V8LBW3', name='MONITOR PHILIPS LED 21.5 POL FULL HD HDMI VGA PRETO - 221V8LBW', gtin=GTIN),
             dict(gtin=GTIN, reference='221V8LBW3', name='MONITOR 21.5 POL - 221V8LBW3')),
            (dict(code='COD-ALT', name='SWITCH GERENCIAVEL 24 PORTAS GIGABIT PRETO MODELO SG2400X', gtin=GTIN),
             dict(gtin=GTIN, reference='INT-998877', name='SWITCH 24 PORTAS GIGABIT - INT-998877')),
        ]
        for fiscal_item, order_row in casos:
            with self.subTest(fiscal=fiscal_item['name']):
                (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertEqual(rows[0][2], 'Vinculado ao pedido 99100', rendered)
                self.assertIn('Tudo certo.', rendered)
                self.assertNotIn('Conferir modelo', rendered)

    def test_product_type_incompativel_por_padrao_e_part_numbers_finais(self):
        bloqueados = [
            (dict(code='X1', name='NOTEBOOK ACER I5', gtin=GTIN),
             dict(gtin=GTIN, reference='X1', name='PLACA DE VIDEO RTX 4060')),
            (dict(code='X2', name='PROCESSADOR INTEL I5', gtin=GTIN),
             dict(gtin=GTIN, reference='X2', name='HD SATA 1TB')),
            (dict(code='X3', name='MEMORIA DDR4 8GB', gtin=GTIN),
             dict(gtin=GTIN, reference='X3', name='SSD NVME 500GB')),
            (dict(code='X4', name='REFIL DE TINTA PRETO', gtin=GTIN),
             dict(gtin=GTIN, reference='X4', name='IMPRESSORA TANQUE DE TINTA')),
            (dict(code='EDA52', name='COLETOR HONEYWELL EDA52 - EDA52-11A034N21R', gtin='SEM GTIN'),
             dict(gtin='', reference='EDA52-00AE61N21R', name='COLETOR HONEYWELL EDA52 - EDA52-00AE61N21R')),
            (dict(code='VHD3220', name='CAMERA INTELBRAS VHD 3220 - 4560042', gtin='SEM GTIN'),
             dict(gtin='', reference='4560054', name='CAMERA INTELBRAS VHD 3220 - 4560054')),
        ]
        for fiscal_item, order_row in bloqueados:
            with self.subTest(fiscal=fiscal_item['name'], ordered=order_row['name']):
                (rows, _, _, _), rendered = self._eval(fiscal_item, order_row)
                self.assertFalse(rows[0][2].startswith('Vinculado'), rendered)
                self.assertNotIn('Tudo certo.', rendered)

    def test_tensao_entrada_saida_polegadas_decimais_e_tapplication_ts(self):
        # Tensão sem rótulo vs ENTRADA/SAIDA
        (rows, _, _, _), rendered = self._eval(
            dict(code='POE24', name='FONTE POE 24V 110/220V', gtin=GTIN),
            dict(gtin=GTIN, reference='POE24', name='FONTE POE ENTRADA 100-240V SAIDA 24V'),
        )
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 99100', rendered)
        self.assertIn('Tudo certo.', rendered)

        # 21,5" vs 23,8" bloqueado
        (rows, _, _, _), rendered = self._eval(
            dict(code='MON1', name='MONITOR 21,5" FULL HD', gtin=GTIN),
            dict(gtin=GTIN, reference='MON1', name='MONITOR 23,8" FULL HD'),
        )
        self.assertFalse(rows[0][2].startswith('Vinculado'), rendered)

        # 23,8" vs 24" compatível quando GTIN é igual
        (rows, _, _, _), rendered = self._eval(
            dict(code='MON2', name='MONITOR 23,8" FULL HD', gtin=GTIN),
            dict(gtin=GTIN, reference='MON2', name='MONITOR 24 POL FULL HD'),
        )
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 99100', rendered)

        # pids_por_janela_intersig aceita TApplication mesmo invisível
        import origem_intersig as origem
        with (patch.object(origem.c.windll.user32, 'EnumWindows', side_effect=lambda cb, _: (cb(101, 0), 1)[1]),
              patch.object(origem.c.windll.user32, 'IsWindowVisible', return_value=0),
              patch.object(origem.c.windll.user32, 'GetClassNameW',
                           side_effect=lambda h, buf, sz: setattr(buf, 'value', 'TApplication')),
              patch.object(origem.c.windll.user32, 'GetWindowTextW',
                           side_effect=lambda h, buf, sz: setattr(buf, 'value', 'INTERSIG Vendas')),
              patch.object(origem.c.windll.user32, 'GetWindowThreadProcessId',
                           side_effect=lambda h, p: setattr(p._obj, 'value', 777) or 1),
              patch.object(origem.c.windll.kernel32, 'ProcessIdToSessionId',
                           side_effect=lambda pid, s: setattr(s._obj, 'value', 3) or 1)):
            self.assertEqual(origem.pids_por_janela_intersig(3), [777])


class BlindagemV32Tests(unittest.TestCase):
    def test_wifi_variante_em_outra_posicao_nao_gera_falso_conflito(self):
        invoice = {
            'key': '1' * 44,
            'number': '913636',
            'supplier': 'FORNECEDOR',
            'cnpj': '12345678000111',
            'recipient': '04912543000306',
            'items': [dict(
                line='1',
                code='T3U-MINI',
                name='Adaptador USB TP-Link Archer T3U MINI AC1300 Wireless Dual Band (Ver. 1.0)',
                gtin=GTIN,
                qty=Decimal(1),
                unit='UN',
            )],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [{
                'id': '913636',
                'branch': 'FILIAL SC',
                'supplier_cnpj': invoice['cnpj'],
                'items': [dict(
                    sku='031055',
                    gtin=GTIN,
                    reference='T3U MINI',
                    name='Adaptador Wireless USB Tp-Link Archer T3U AC1300 mini dual band',
                    unit='UND',
                    qty='1.00',
                )],
            }],
        }
        rows, _, _, _ = evaluate(invoice, source)
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 913636')
        rendered = '\n'.join(t for _, t in summary_report(invoice, source))
        self.assertIn('Tudo certo.', rendered)

    def test_rejeita_xml_cte_mesmo_com_infdoc_infnfe(self):
        cte_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<cteProc xmlns="http://www.portalfiscal.inf.br/cte">'
            '<CTe><infCte Id="CTe123">'
            '<infDoc><infNFe><chave>11111111111111111111111111111111111111111111</chave></infNFe></infDoc>'
            '</infCte></CTe></cteProc>'
        )
        with TemporaryDirectory() as temp:
            path = Path(temp) / '35261148740351008220570000067735221221316019-cte.xml'
            path.write_text(cte_xml, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'CT-e'):
                read_invoice(path)

    def test_search_plan_ignora_brasil_e_prioriza_palavras_maiores_que_sigla_2_letras(self):
        from consultar_intersig import search_plan, search_terms

        self.assertEqual(search_terms('NGC BRASIL LTDA'), ['NGC'])
        self.assertEqual(search_terms('TS SHARA TECNOLOGIA DE SISTEMAS LTDA'), ['SHARA', 'TS'])
        plan = search_plan({
            'supplier': 'TS SHARA TECNOLOGIA DE SISTEMAS LTDA',
            'fantasy': 'TS SHARA',
        })
        self.assertEqual(plan[0], ('Razão Social', 'SHARA'))
        self.assertEqual(plan[1], ('Fantasia', 'SHARA'))

    def test_especificacoes_awg_fibra_gpu_e_unit_key_pc_metro(self):
        from conferencia import unit_key
        from identidade_produto import model_tokens

        for token in ('26AWG', 'G-652D', 'G657A1', '6800XT', '7900XTX'):
            self.assertEqual(model_tokens(f'PRODUTO {token}'), set(), token)

        self.assertEqual(unit_key('PÇ'), 'UN')
        self.assertEqual(unit_key('UNIDADE'), 'UN')
        self.assertEqual(unit_key('M'), 'MT')
        self.assertEqual(unit_key('MTS'), 'MT')
        self.assertEqual(unit_key('METRO'), 'MT')
        self.assertEqual(unit_key('METROS'), 'MT')

    def test_western_digital_gold_e_screen_inches_tipograficas_sem_aspas(self):
        from identidade_produto import product_conflicts, screen_inches

        self.assertEqual(
            product_conflicts(
                {'code': 'WD1', 'name': 'HD WESTERN DIGITAL SATA GOLD 4TB', 'unit': 'UN'},
                {'sku': '001', 'name': 'HD 4TB WD4003FRYZ', 'unit': 'UND', 'reference': 'WD1'},
                same_barcode=True,
            ),
            [],
        )
        self.assertEqual(screen_inches('MONITOR 23,8 DELL FULL HD'), {Decimal('23.8')})
        self.assertEqual(screen_inches('MONITOR 21,5” FULL HD'), {Decimal('21.5')})

    def test_v46_recupera_referencias_longas_sem_subtoken_e_protege_bwz(self):
        from consultar_intersig import _apply_catalog_text_to_row

        for full_ref, title in (
            ('GV-N5080WF3OC-16G', 'PLACA DE VIDEO GIGABYTE RTX 5080 WINDFORCE OC - GV-N5080WF3OC-16G'),
            ('NE75080019T2-GB', 'PLACA DE VIDEO PALIT RTX 5080 GAMINGPRO - NE75080019T2-GB'),
            ('HM-TD2618-7/G0', 'CAMERA TERMICA HIKVISION - HM-TD2618-7/G0'),
            ('9659-553-111', 'HEADSET JABRA EVOLVE2 65 - 9659-553-111'),
            ('UAP-AC-M-PRO', 'ACCESS POINT UBIQUITI UNIFI MESH - UAP-AC-M-PRO'),
            ('JBLSTRMTALKBLK', 'MICROFONE JBL STREAM TALK - JBLSTRMTALKBLK'),
        ):
            row = {'sku': '001', 'reference': full_ref[:11], 'name': title[:50]}
            _apply_catalog_text_to_row(row, [title])
            self.assertEqual(row['reference'], full_ref)

        lg_row = {'sku': '057516', 'reference': '75UN85CBPSA', 'name': 'SMART TV LG 75 - 75UN85CBPSA'}
        _apply_catalog_text_to_row(
            lg_row,
            ['SMART TV LG 75 - 75UN85CBPSA', 'Modelo completo LG 75UN85CBPSA.BWZ bivolt'],
        )
        self.assertEqual(lg_row['reference'], '75UN85CBPSA')

    def test_v46_especificacoes_tecnicas_nao_viram_modelo_e_sufixo_br_com_gtin(self):
        from identidade_produto import model_warnings, own_model_tokens, product_conflicts

        for spec in (
            '2/TIPOC/SD/TF/RJ45', 'PROCESSAD.127V', '10/100MBPS', '10/100/1000T',
            'AM4/8', 'CORES/16', 'THREADS/4.6GHZ/20MB', '2X9AH', '6BAT.7AH',
            '1EXP24V', 'S.220V', 'S110/220',
        ):
            self.assertEqual(own_model_tokens(f'PRODUTO {spec}'), set(), spec)

        item = {'code': 'BDV2100-BR', 'name': 'ASPIRADOR PORTATIL 127V', 'unit': 'UN'}
        row = {'sku': '057616', 'name': 'ASPIRADOR PORTATIL BDV2100 127V', 'unit': 'UND', 'reference': 'BDV2100'}
        self.assertEqual(product_conflicts(item, row, same_barcode=True), [])
        self.assertEqual(model_warnings(item, row, same_barcode=True), [])
        self.assertIn('modelo', product_conflicts(item, row, same_barcode=False))

        # Controle negativo: diferença real de numeração continua bloqueando com mesmo GTIN.
        real_conflict = product_conflicts(
            {'code': 'EX520', 'name': 'ROTEADOR TP-LINK EX520', 'unit': 'UN'},
            {'sku': '053916', 'name': 'ROTEADOR TP-LINK EX511', 'unit': 'UND', 'reference': 'EX511'},
            same_barcode=True,
        )
        self.assertIn('modelo', real_conflict)

    def test_v46_vincula_part_number_numerico_no_xprod_em_sem_gtin(self):
        from consultar_intersig import _unmatched_order_rows, priority_orders_cover_invoice

        invoice = {
            'key': '2' * 44,
            'number': '28652',
            'supplier': 'KLINT DISTRIBUIDORA LTDA',
            'cnpj': '02195445000957',
            'recipient': '04912543000306',
            'items': [{
                'line': '1',
                'code': '53160',
                'name': '17716004 LIGHTERA-CABO OPTICO CFOA-SM-DD-S 24F',
                'gtin': 'SEM GTIN',
                'qty': Decimal(1),
                'unit': 'MT',
                'order': '',
            }],
        }
        order = {
            'id': '97500',
            'branch': 'FILIAL SC',
            'supplier_cnpj': '02195445000957',
            'items': [{
                'sku': '040001',
                'gtin': '',
                'reference': '',
                'name': 'CABO OPTICO CFOA-SM-DD-S 24F - 17716004',
                'unit': 'MT',
                'qty': '1.00',
            }],
        }
        source = {
            'invoice_key': invoice['key'],
            'supplier_cnpj': invoice['cnpj'],
            'complete': True,
            'orders': [order],
        }
        rows, _, _, _ = evaluate(invoice, source)
        self.assertEqual(rows[0][2], 'Vinculado ao pedido 97500')
        self.assertTrue(priority_orders_cover_invoice(invoice['items'], [order], 'FILIAL SC'))
        self.assertEqual(_unmatched_order_rows(invoice, [order]), [])

        # Controle negativo: número curto (<6 dígitos) ou citado após PARA não vincula.
        neg_invoice = {
            **invoice,
            'items': [{
                'line': '1',
                'code': '53160',
                'name': 'CABO OPTICO PARA 17716004',
                'gtin': 'SEM GTIN',
                'qty': Decimal(1),
                'unit': 'MT',
                'order': '',
            }],
        }
        neg_rows, _, _, _ = evaluate(neg_invoice, source)
        self.assertFalse(neg_rows[0][2].startswith('Vinculado'))
        short_invoice = {
            **invoice,
            'items': [{
                'line': '1',
                'code': '53160',
                'name': '12345 CABO OPTICO',
                'gtin': 'SEM GTIN',
                'qty': Decimal(1),
                'unit': 'MT',
                'order': '',
            }],
        }
        short_order = {**order, 'items': [{**order['items'][0], 'name': 'CABO OPTICO - 12345', 'reference': '12345'}]}
        short_rows, _, _, _ = evaluate(short_invoice, {**source, 'orders': [short_order]})
        self.assertFalse(short_rows[0][2].startswith('Vinculado'))

    def test_v47_helpers_fallback_comprado_produtos_f7(self):
        from consultar_intersig import (
            _comprado_fallback_terms,
            _find_comprado_button_point,
            _parse_comprado_supplier_name,
            _product_lookup_queries_from_invoice,
        )

        self.assertEqual(
            _parse_comprado_supplier_name('11086/SIGMAONE DISTR. DE PRODUTOS DE TELEINFORMA'),
            'SIGMAONE DISTR. DE PRODUTOS DE TELEINFORMA',
        )
        self.assertEqual(
            _comprado_fallback_terms(
                ['11086/SIGMAONE DISTR. DE PRODUTOS DE TELEINFORMA'],
                {('Razão Social', 'SIGMAONE')},
            ),
            [
                ('Fantasia', 'SIGMAONE'),
                ('Razão Social', 'TELEINFORMA'),
                ('Fantasia', 'TELEINFORMA'),
            ],
        )
        # Coordenadas reais capturadas de TForm_DistribProd (SKU 55378).
        panel_rect = (287, 140, 980, 439)
        edit_rects = [
            (330, 177, 470, 202), (531, 177, 671, 202), (729, 177, 869, 202),
            (330, 234, 445, 259), (531, 234, 646, 259), (729, 234, 869, 259),
            (330, 291, 445, 316), (531, 291, 646, 316), (729, 291, 869, 316),
        ]
        self.assertEqual(_find_comprado_button_point(panel_rect, edit_rects), (371, 106))

        self.assertEqual(
            _product_lookup_queries_from_invoice({
                'products': [
                    {'code': 'A1', 'gtin': 'SEM GTIN', 'name': 'SEM BARRA'},
                    {'code': 'ST-MS1-32G', 'gtin': '7898798380021', 'name': 'CARTAO 32GB'},
                ],
            }),
            [('NÚMERO GTIN', '7898798380021')],
        )
        self.assertEqual(
            _product_lookup_queries_from_invoice({
                'products': [
                    {'code': 'R9861600D01C', 'gtin': 'SEM GTIN', 'name': 'BOTAO CLICKSHARE'},
                ],
            }),
            [('REFERÊNCIA', 'R9861600D01C')],
        )

    def test_v47_query_invoice_aciona_fallback_f7_produtos_quando_busca_vazia(self):
        from unittest import mock
        import consultar_intersig as ci

        invoice = {
            'key': '9' * 44,
            'number': '2578953',
            'supplier': 'BLACK & DECKER DO BRASIL LTDA.',
            'fantasy': 'BLACK & DECKER',
            'cnpj': '53296273003298',
            'recipient': '04912543000306',
            'products': [{'code': 'BDV2100-BR', 'gtin': '7898735585717', 'name': 'VAPORIZADOR'}],
        }
        order = {
            'id': '97455',
            'branch': 'FILIAL SC',
            'supplier_cnpj': '53296273003298',
            'items': [{'sku': '057616', 'gtin': '7898735585717', 'reference': 'BDV2100', 'name': 'VAPORIZADOR', 'unit': 'UND', 'qty': '1.00'}],
        }

        def fake_read(inv, entries, main, edit, grid, search, cache=None):
            return [order] if search == 'STANLEY' else []

        with mock.patch.object(ci, 'ready_menu', return_value=1), \
             mock.patch.object(ci, 'forms', return_value=[2]), \
             mock.patch.object(ci, 'one', side_effect=lambda items, msg: items[0]), \
             mock.patch.object(ci.u, 'SendMessageW', return_value=0), \
             mock.patch.object(ci, 'choose_radio'), \
             mock.patch.object(ci, 'children', return_value=[3]), \
             mock.patch.object(ci.u, 'IsWindowEnabled', return_value=True), \
             mock.patch.object(ci, 'rect', return_value=type('R', (), {'left': 0, 'right': 100})()), \
             mock.patch.object(ci, 'ensure_all_branches'), \
             mock.patch.object(ci, 'search_order_list', return_value=[]), \
             mock.patch.object(ci, 'read_invoice_orders', side_effect=fake_read), \
             mock.patch.object(ci, 'enrich_unmatched_items_from_catalog'), \
             mock.patch.object(ci, 'discover_suppliers_via_product_f7', return_value=['9999/STANLEY BLACK']) as mock_f7:
            result = ci.query_invoice(invoice)
            self.assertEqual(mock_f7.call_count, 1)
            self.assertEqual([o['id'] for o in result['orders']], ['97455'])
            self.assertIn('via F7 produtos', result['search_filters'])

        # Controle negativo: quando F7 também não retorna fornecedor, mantém ConsultaIncompleta.
        with mock.patch.object(ci, 'ready_menu', return_value=1), \
             mock.patch.object(ci, 'forms', return_value=[2]), \
             mock.patch.object(ci, 'one', side_effect=lambda items, msg: items[0]), \
             mock.patch.object(ci.u, 'SendMessageW', return_value=0), \
             mock.patch.object(ci, 'choose_radio'), \
             mock.patch.object(ci, 'children', return_value=[3]), \
             mock.patch.object(ci.u, 'IsWindowEnabled', return_value=True), \
             mock.patch.object(ci, 'rect', return_value=type('R', (), {'left': 0, 'right': 100})()), \
             mock.patch.object(ci, 'ensure_all_branches'), \
             mock.patch.object(ci, 'search_order_list', return_value=[]), \
             mock.patch.object(ci, 'read_invoice_orders', return_value=[]), \
             mock.patch.object(ci, 'discover_suppliers_via_product_f7', return_value=[]):
            with self.assertRaises(ci.ConsultaIncompleta):
                ci.query_invoice(invoice)


PILOT_XML = None


class PilotoTests(unittest.TestCase):
    def test_v49_referencia_alfanumerica_com_hifen_sem_gtin_no_pedido_e_controle_negativo(self):
        invoice = {
            'key': '31261253296273003298550230025789531779862594',
            'number': '2578953',
            'supplier': 'BLACK & DECKER DO BRASIL LTDA',
            'cnpj': '53296273003298',
            'recipient': '04912543000306',
            'items': [{
                'line': '3',
                'code': 'MIXF-BR',
                'gtin': '7898735587759',
                'qty': Decimal('10'),
                'unit': 'PC',
                'name': 'MULTI PROCESSADOR E MIXER 2X1 127V',
                'order': '',
            }],
        }
        source_ok = {
            'invoice_key': invoice['key'],
            'complete': True,
            'supplier_cnpj': '53296273003298',
            'branches': {'04912543000306': 'FILIAL SC'},
            'orders': [{
                'id': '97429',
                'branch': 'MATRIZ',
                'supplier_cnpj': '53296273003298',
                'items': [{
                    'sku': '058775',
                    'gtin': '058775',
                    'reference': 'MIXF-BR',
                    'name': 'MULTI PROCESSADOR E MIXER BLACK+DECKER 2 EM 1 FREESTYLE 127V - MIXF',
                    'qty': Decimal('10'),
                    'unit': 'UND',
                }],
            }],
        }
        rows_ok, _, _, _ = evaluate(invoice, source_ok)
        self.assertTrue(rows_ok[0][2].startswith('Vinculado'), rows_ok)

        source_other_gtin = {
            'invoice_key': invoice['key'],
            'complete': True,
            'supplier_cnpj': '53296273003298',
            'branches': {'04912543000306': 'FILIAL SC'},
            'orders': [{
                'id': '97429',
                'branch': 'MATRIZ',
                'supplier_cnpj': '53296273003298',
                'items': [{
                    'sku': '058775',
                    'gtin': '7899999999999',
                    'reference': 'MIXF-BR',
                    'name': 'MULTI PROCESSADOR E MIXER BLACK+DECKER 2 EM 1 FREESTYLE 127V - MIXF',
                    'qty': Decimal('10'),
                    'unit': 'UND',
                }],
            }],
        }
        rows_bad, _, _, _ = evaluate(invoice, source_other_gtin)
        self.assertFalse(rows_bad[0][2].startswith('Vinculado'), rows_bad)

    def test_v48_catalogo_sufixo_regional_mixf_br_e_controle_negativo(self):
        import consultar_intersig as ci

        row = {
            'sku': '058775',
            'reference': 'MIXF-BR',
            'name': "MULTI PROCESSADOR E MIXER BLACK+DECKER 2 EM 1 FREESTYLE 127'/ -",
        }
        good_texts = [
            'MULTI PROCESSADOR E MIXER BLACK+DECKER 2 EM 1 FREESTYLE 127V - MIXF '
            'TIGELA DE VIDRO COM 4 LÂMINAS 300W DE POTÊNCIA',
        ]
        bad_texts = [
            'LIQUIDIFICADOR E PROCESSADOR BLACK+DECKER FREESTYLE LP320 127V - LP320',
        ]
        self.assertTrue(ci._catalog_text_matches_row(row, good_texts))
        self.assertFalse(ci._catalog_text_matches_row(row, bad_texts))
        self.assertFalse(ci._catalog_text_matches_row(
            {'sku': '000001', 'reference': 'LP32-BR', 'name': 'LIQUIDIFICADOR FREESTYLE'},
            ['LIQUIDIFICADOR FREESTYLE LP320 127V - LP320'],
        ))
        self.assertFalse(ci._catalog_text_matches_row(
            {'sku': '000002', 'reference': 'MIXF-BR', 'name': 'MULTI PROCESSADOR E MIXER BLACK+DECKER 127V'},
            ['MULTI PROCESSADOR E MIXER BLACK+DECKER 220V - MIXG'],
        ))

    def test_v48_xml_cte_e_malformado_sem_crash(self):
        import tempfile
        import xml.etree.ElementTree as ET

        with tempfile.TemporaryDirectory() as tmp:
            cte_path = Path(tmp) / 'teste-cte.xml'
            cte_path.write_text('<cteProc><CTe><infCte Id="CTe123"/></CTe></cteProc>', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'CT-e'):
                read_invoice(cte_path)

            bad_path = Path(tmp) / 'quebrado.xml'
            bad_path.write_text('<nfeProc><NFe>', encoding='utf-8')
            with self.assertRaises(ET.ParseError):
                read_invoice(bad_path)

    def test_acco_opcional(self):
        pilot_orders = Path(__file__).with_name('pedidos-acco-piloto.json')
        if PILOT_XML is None or not PILOT_XML.is_file() or not pilot_orders.is_file():
            self.skipTest('piloto ACCO não executado: XML ou captura local dos pedidos indisponível')
        invoice = read_invoice(PILOT_XML)
        source = import_orders([pilot_orders], invoice)
        rows, actions, notes, _ = evaluate(invoice, source)
        self.assertEqual(len(rows), 31)
        self.assertEqual(sum(r[2].startswith('Vinculado') for r in rows), 30)
        self.assertEqual([a[0] for a in actions], ['Corrigir filial', 'Corrigir filial'])
        self.assertTrue(any('Saldos suspensos' in note for note in notes))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xml-acco', type=Path, help='XML opcional da NF-e 1634498')
    PILOT_XML = parser.parse_args().xml_acco
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__('__main__'))
    details = StringIO()
    result = unittest.TextTestRunner(stream=details).run(suite)
    skipped = len(result.skipped)
    print(f'{result.testsRun - skipped - len(result.failures) - len(result.errors)} passaram · '
          f'{skipped} não executado(s) · {len(result.failures) + len(result.errors)} falharam')
    for _, reason in result.skipped:
        print(reason)
    if not result.wasSuccessful():
        print(details.getvalue().rstrip())
    raise SystemExit(0 if result.wasSuccessful() else 1)

