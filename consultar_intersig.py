import ctypes as c
import sys
from collections import Counter
from ctypes import wintypes as t
u=c.windll.user32
cb=c.WINFUNCTYPE(t.BOOL,t.HWND,t.LPARAM)
def info(h):
 b=c.create_unicode_buffer(300);u.GetClassNameW(h,b,300);cls=b.value;b.value='';u.GetWindowTextW(h,b,300);return cls,b.value
def enum(h):
 a=[]
 @cb
 def f(w,l):a.append(w);return True
 if h:u.EnumChildWindows(h,f,0)
 else:u.EnumWindows(f,0)
 return a
def pid(h):
 p=t.DWORD();u.GetWindowThreadProcessId(h,c.byref(p));return p.value

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from decimal import Decimal
from xml.etree import ElementTree as ET
from PIL import Image, ImageOps

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from importar_pedidos import DESTINATION_BRANCHES, destination_branch

class ConsultaIncompleta(Exception):
    pass


class PermissaoLeitor(ConsultaIncompleta):
    pass

def children(window, klass):
    return [h for h in enum(window) if info(h)[0] == klass and u.IsWindowVisible(h)]

def forms(klass):
    return [h for root in enum(0) if pid(root) == PROCESS for h in [root] + enum(root)
            if info(h)[0] == klass and u.IsWindowVisible(h)]

def wait_form(klass, seconds=6):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = forms(klass)
        if result:
            return result[0]
        time.sleep(.15)
    raise ConsultaIncompleta('O Intersig não abriu a tela esperada. Confira se há uma mensagem ou uma edição aberta.')

def rect(h):
    r=t.RECT()
    u.GetWindowRect(h,c.byref(r))
    return r

def capture(h):
    r=rect(h)
    width,height=r.right-r.left,r.bottom-r.top
    g=c.windll.gdi32
    dc=u.GetDC(h)
    mem=g.CreateCompatibleDC(dc)
    bmp=g.CreateCompatibleBitmap(dc,width,height)
    old=g.SelectObject(mem,bmp)
    try:
        if not u.PrintWindow(h,mem,2):
            raise ConsultaIncompleta('O Windows não conseguiu ler a janela do Intersig.')
        import struct
        g.SelectObject(mem,old)
        header=struct.pack('<IiiHHIIiiII',40,width,-height,1,32,0,width*height*4,0,0,0,0)
        pixels=c.create_string_buffer(width*height*4)
        if not g.GetDIBits(mem,bmp,0,height,pixels,header,0):
            raise ConsultaIncompleta('Não foi possível ler a grade.')
        return Image.frombytes('RGB',(width,height),pixels.raw,'raw','BGRX')
    finally:
        g.SelectObject(mem,old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(h,dc)

def words(image):
    import asyncio
    from io import BytesIO

    libraries = str(Path(__file__).parent / 'bibliotecas')
    if libraries not in sys.path:
        sys.path.insert(0, libraries)
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    async def recognize(data):
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(data)
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise ConsultaIncompleta('O Windows não tem um idioma de reconhecimento de texto disponível.')
        result = await engine.recognize_async(bitmap)
        return [dict(text=w.text,x=w.bounding_rect.x,y=w.bounding_rect.y,h=w.bounding_rect.height,
                     width=w.bounding_rect.width)
                for line in result.lines for w in line.words]

    with BytesIO() as buffer:
        image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS).save(buffer, 'PNG')
        return asyncio.run(recognize(buffer.getvalue()))

def positioned_lines(data):
    rows=[]
    for word in sorted(data,key=lambda v:v['y']+v['h']/2):
        y=(word['y']+word['h']/2)/2
        if not rows or y-rows[-1][0]>5:
            rows.append((y,[]))
        rows[-1][1].append(word)
    return [sorted(row, key=lambda word: word['x']) for _, row in rows]


def lines(data):
    return [[word['text'] for word in row] for row in positioned_lines(data)]

def key(h,k):
    u.SendMessageW(h,256,k,0)
    u.SendMessageW(h,257,k,0)

def menu_id(menu,path):
    for i in range(u.GetMenuItemCount(menu)):
        buf=c.create_unicode_buffer(256)
        u.GetMenuStringW(menu,i,buf,256,1024)
        if buf.value.replace('&','') != path[0]:
            continue
        if len(path)==1:
            if u.GetMenuState(menu,i,1024)&3: break
            return u.GetMenuItemID(menu,i)
        return menu_id(u.GetSubMenu(menu,i),path[1:])
    raise ConsultaIncompleta('Menu de pedidos indisponível para este usuário.')

def clean(value):
    import unicodedata
    return ' '.join(re.findall('[A-Z0-9]+',unicodedata.normalize('NFKD',value.upper()).encode('ascii','ignore').decode()))

def decimal_br(value):
    return Decimal(value.replace('.','').replace(',','.'))

def read_cells(img, edges, count, row_height, start, indices):
    from PIL import ImageOps
    widths=[edges[i+1]-edges[i]+24 for i in indices]
    offsets=[sum(widths[:i]) for i in range(len(widths))]
    canvas=Image.new('RGB',(sum(widths)+20,count*34+12),'white')
    for row in range(count):
        for col,i in enumerate(indices):
            y=start+row*row_height
            cell=img.crop((edges[i]+2,y+2,edges[i+1]-1,y+row_height-2))
            back=cell.getpixel((max(0,cell.width-2),0))
            if back[2]>130 and max(back[:2])<120:
                gray=ImageOps.invert(cell.getchannel('R'))
            else:
                gray=cell.convert('L')
                bg_l=gray.getpixel((max(0,gray.width-2),0))
                if bg_l<245:
                    gray=gray.point(lambda v,b=max(1,bg_l):min(255,int(v*255/b)))
            canvas.paste(gray,(offsets[col]+8,row*34+7))
    batch=words(canvas)
    cells=[[[] for _ in indices] for row in range(count)]
    for w in batch:
        x=w['x']/2
        row=int((w['y']+w['h']/2)/2//34)
        col=max((i for i,off in enumerate(offsets) if x>=off),default=0)
        if 0<=row<count:cells[row][col].append((x,w['text']))
    return [[' '.join(s for _,s in sorted(col)) for col in row] for row in cells]


def read_cell_grayscale(image, bounds, scale=2, trim=0, resample=Image.Resampling.LANCZOS, border=16, channel='L'):
    from PIL import ImageChops, ImageOps

    left, top, right, bottom = bounds
    if trim and right - left > 2 * trim + 4 and bottom - top > 2 * trim + 4:
        left, top, right, bottom = left + trim, top + trim, right - trim, bottom - trim
    crop = image.crop((left, top, right, bottom))
    if channel == 'min':
        r, g, b = crop.split()
        gray = ImageChops.darker(ImageChops.darker(r, g), b)
    else:
        gray = crop.convert('L')
    if gray.getpixel((max(0, gray.width - 2), 1)) < 128:
        gray = ImageOps.invert(gray)
    low, high = gray.getextrema()
    if high - low >= 24:
        gray = ImageOps.autocontrast(gray)
    enlarged = gray.resize((gray.width * scale, gray.height * scale), resample)
    tile = ImageOps.expand(enlarged, border=border, fill=255).convert('RGB')
    return ' '.join(token for row in lines(words(tile)) for token in row)

def isolated_cell(img, bounds, scale=1):
    from PIL import ImageOps

    cell = img.crop(bounds)
    background = cell.getpixel((cell.width - 1, 1))
    channel = cell.getchannel('R')
    if background[0] < 105 and background[2] > 150:
        channel = ImageOps.invert(channel)
    channel = channel.point(lambda pixel: 0 if pixel < 155 else 255)
    if scale > 1:
        channel = channel.resize((channel.width * scale, channel.height * scale), Image.Resampling.NEAREST)
    tile = ImageOps.expand(channel, border=16, fill=255).convert('RGB')
    return ' '.join(token for row in lines(words(tile)) for token in row)


def recover_numeric_cell(image, bounds, value, pattern):
    if re.fullmatch(pattern, value):
        return value
    normal = isolated_cell(image, bounds).replace(' ', '')
    enlarged = isolated_cell(image, bounds, scale=3).replace(' ', '')
    if normal == enlarged and re.fullmatch(pattern, normal):
        return normal
    if all(re.fullmatch(pattern, reading) for reading in (normal, enlarged)):
        return ''

    from PIL import ImageOps

    grayscale = ImageOps.autocontrast(ImageOps.grayscale(image.crop(bounds)))
    readings = [read_isolated_number(grayscale, scale) for scale in (2, 3)]
    if readings[0] == readings[1] and re.fullmatch(pattern, readings[0]):
        if not any(re.fullmatch(pattern, value) and value != readings[0] for value in (normal, enlarged)):
            return readings[0]
    return ''


def read_isolated_number(cell, scale):
    from PIL import ImageOps

    enlarged = cell.resize((cell.width * scale, cell.height * scale), Image.Resampling.LANCZOS)
    tile = ImageOps.expand(enlarged, border=8, fill=255).convert('RGB')
    return ''.join(''.join(row).replace(' ', '') for row in lines(words(tile)))


def recover_barcode(image, bounds, value, sku):
    from PIL import ImageOps
    from importar_pedidos import gtin

    value = ''.join(value.split())
    if gtin(value) or value == sku:
        return value

    cell = image.crop(bounds).convert('L')
    low, high = cell.getextrema()
    if high - low < 24:
        return value
    cell = ImageOps.autocontrast(cell)
    readings = []
    for scale in (1, 2):
        reading = read_isolated_number(cell, scale)
        if not gtin(reading):
            return value
        readings.append(reading)
    return readings[0] if readings[0] == readings[1] else value


F7_COLUMNS = ('ITEM', 'CODIGO', 'CODIGO DE BARRAS', 'REFERENCIA', 'DESCRICAO', 'UN', 'QUANTIDADE')
QUANTIDADE_F7 = r'(?:\d{1,3}(?:\.\d{3})+|\d+),\d+'


def confirm_order_quantity(image, bounds, initial):
    from PIL import ImageOps

    cell = ImageOps.autocontrast(image.crop(bounds).convert('L'))
    reread = read_isolated_number(cell, scale=2)
    if not re.fullmatch(QUANTIDADE_F7, reread):
        return ''
    if decimal_br(reread) != decimal_br(initial):
        return ''
    return initial


def themed_grid_edges(image):
    """Find the dividers spanning the first rows of the beveled Windows header."""
    divider = (128, 128, 128)
    edges = []
    for x in range(5, image.width - 5):
        if all(image.getpixel((x, y)) == divider for y in range(3, 6)):
            if not edges or x - edges[-1] > 4:
                edges.append(x)
    return edges


def separation_grid_geometry(image):
    edges = []
    for x in range(5, image.width - 5):
        previous = image.getpixel((x - 1, 2))
        if (image.getpixel((x, 2)) != previous and image.getpixel((x + 1, 2)) == previous
                and (not edges or x - edges[-1] > 4)):
            edges.append(x)
    if len(edges) != 13:
        edges = themed_grid_edges(image) if image.height >= 6 else []
    if len(edges) < len(F7_COLUMNS) + 1:
        raise ConsultaIncompleta('As colunas da grade F7 não foram reconhecidas.')
    probes = [edges[i] + 3 for i in (2, 3, 4, 5, 6)]

    def horizontal_line(y, color):
        return all(image.getpixel((x, y)) == (color, color, color) for x in probes)

    headers = [y for y in range(12, min(image.height, 45)) if horizontal_line(y, 120)]
    if len(headers) != 1:
        raise ConsultaIncompleta('O cabeçalho da grade F7 não foi reconhecido.')
    start = headers[0]
    borders = [y for y in range(start + 1, image.height - 2) if horizontal_line(y, 192)]
    if not borders:
        raise ConsultaIncompleta('Nenhuma linha completa apareceu na grade F7.')
    height = borders[0] - start
    if not 16 <= height <= 36 or borders != list(range(start + height, borders[-1] + 1, height)):
        raise ConsultaIncompleta('Os limites das linhas do F7 não ficaram legíveis.')
    return edges, start, height, len(borders)


def confirm_separation_header(image, edges, start):
    header = words(image.crop((0, 0, image.width, start)))
    for index, expected in enumerate(F7_COLUMNS):
        left, right = edges[index:index + 2]
        cell = [word for word in header if left <= word['x'] / 2 < right]
        label = clean(' '.join(word['text'] for word in sorted(cell, key=lambda word: word['x'])))
        if label != expected:
            raise ConsultaIncompleta('A ordem das colunas da grade F7 não foi confirmada.')


def separation_footer_total(data):
    rows = positioned_lines(data)
    labels = []
    for row in rows:
        for i in range(len(row) - 4):
            label = row[i:i + 5]
            if clean(' '.join(word['text'] for word in label)) == 'QTDE DE PRODUTOS DO PEDIDO':
                labels.append(label)
    if len(labels) != 1:
        raise ConsultaIncompleta('O total de produtos do pedido não ficou legível no F7.')
    first, *_, last = labels[0]
    height = max(word['h'] for word in labels[0])
    left = first['x']
    right = last['x'] + last['width'] + 5 * height
    top = max(word['y'] + word['h'] for word in labels[0])
    values = []
    for row in rows:
        value = ''.join(word['text'] for word in row if left <= word['x'] < right
                        and top <= word['y'] < top + 4 * height)
        if re.fullmatch(r'(?:\d{1,3}(?:\.\d{3})+|\d+),\d+', value):
            values.append(decimal_br(value))
    if len(values) != 1:
        raise ConsultaIncompleta('Não foi possível confirmar a quantidade total do pedido no F7.')
    return values[0]


def order_quantity_total(dialog, grid):
    bounds = rect(dialog)
    top = rect(grid).bottom - bounds.top
    panel = capture(dialog).crop((0, top, bounds.right - bounds.left, bounds.bottom - bounds.top))
    return separation_footer_total(words(panel))


SKU_F7 = r'[0-9]{3,10}'


def confirm_sku_cell(image, bounds, initial, order_number='', line_number=0):
    from diagnostico import registrar_evento, salvar_recorte_diagnostico

    initial_clean = re.sub(r'\s+', '', initial or '')
    cell = image.crop(bounds).convert('L')
    low, high = cell.getextrema()
    if high - low < 24 and re.fullmatch(SKU_F7, initial_clean):
        return initial_clean

    s2 = read_cell_grayscale(image, bounds, scale=2, resample=Image.Resampling.LANCZOS).replace(' ', '')
    if re.fullmatch(SKU_F7, initial_clean) and initial_clean == s2:
        return initial_clean

    s3 = read_cell_grayscale(image, bounds, scale=3, resample=Image.Resampling.LANCZOS).replace(' ', '')
    s3_trim = read_cell_grayscale(image, bounds, scale=3, trim=1, resample=Image.Resampling.BICUBIC).replace(' ', '')
    candidates = [r for r in (s2, s3, s3_trim) if re.fullmatch(SKU_F7, r)]
    if len(candidates) >= 2 and len(set(candidates)) == 1:
        if not re.fullmatch(SKU_F7, initial_clean) or initial_clean == candidates[0]:
            return candidates[0]
        # Quando o lote inicial divergiu (ex.: dígito extra/perdido), exige uma 4ª leitura independente.
        s4 = read_cell_grayscale(image, bounds, scale=3, resample=Image.Resampling.LANCZOS, channel='min').replace(' ', '')
        if s4 == candidates[0]:
            return candidates[0]

    if len(candidates) >= 2:
        counts = Counter(candidates).most_common(2)
        if len(counts) == 1 or counts[0][1] > counts[1][1]:
            winner, votes = counts[0]
            if votes >= 2:
                s4 = read_cell_grayscale(
                    image, bounds, scale=3, resample=Image.Resampling.LANCZOS, channel='min'
                ).replace(' ', '')
                if s4 == winner:
                    return winner

    registrar_evento(
        'f7_sku',
        pedido=order_number,
        linha=line_number,
        coluna='CODIGO',
        ocr_inicial=initial_clean or 'vazio',
        tentativas=[s2 or 'vazio', s3 or 'vazio', s3_trim or 'vazio'],
        motivo='leitura_nao_confirmada',
        escala='2,3',
    )
    salvar_recorte_diagnostico(image.crop(bounds), order_number, line_number, 'SKU')
    return ''


def _normalize_row_index(text):
    # Apenas o contador sequencial pode usar esta normalização de OCR.
    return re.sub(r'\s+', '', text or '').upper().translate(str.maketrans('OIL', '011'))


def confirm_row_index(image, bounds, initial, expected, order_number=''):
    from diagnostico import registrar_evento, salvar_recorte_diagnostico

    normalized = _normalize_row_index(initial)
    if normalized.isdecimal() and int(normalized) == expected:
        return True

    attempts = []
    for reader_fn in (
        lambda: read_cell_grayscale(image, bounds, scale=2),
        lambda: isolated_cell(image, bounds, scale=2),
        lambda: read_cell_grayscale(image, bounds, scale=3),
    ):
        reading = reader_fn()
        attempts.append(reading or 'vazio')
        candidate = _normalize_row_index(reading)
        if candidate.isdecimal() and int(candidate) == expected:
            return True

    registrar_evento(
        'f7_sequencia',
        pedido=order_number,
        linha=expected,
        coluna='ITEM',
        ocr_inicial=initial or 'vazio',
        tentativas=attempts,
        motivo='sequencia_nao_confirmada',
        escala='2,3',
    )
    salvar_recorte_diagnostico(image.crop(bounds), order_number, expected, 'ITEM')
    return False


def recover_unit_cell(image, bounds, initial, unit_codes):
    from PIL import ImageDraw, ImageFont, ImageOps

    code = (initial or '').strip().upper()
    if code in unit_codes:
        return code
    crop = image.crop(bounds).convert('L')
    low, high = crop.getextrema()
    if high - low < 24:
        return ''
    for candidate in (
        isolated_cell(image, bounds, scale=2).strip().upper(),
        read_cell_grayscale(image, bounds, scale=2).strip().upper(),
    ):
        if candidate in unit_codes:
            return candidate

    if crop.getpixel((max(0, crop.width - 2), 1)) < 128:
        crop = ImageOps.invert(crop)
    crop = ImageOps.autocontrast(crop)
    scale = 3
    enlarged = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
    tile = Image.new('RGB', (160 + enlarged.width + 24, enlarged.height + 32), 'white')
    draw = ImageDraw.Draw(tile)
    try:
        font = ImageFont.truetype('segoeui.ttf', max(14, 10 * scale))
    except OSError:
        font = ImageFont.load_default()
    draw.text((16, 16 + 3 * scale), 'MEDIDA:', fill=(0, 0, 0), font=font)
    tile.paste(enlarged.convert('RGB'), (150, 16))
    tokens = [token.upper() for row in lines(words(tile)) for token in row]
    for index, token in enumerate(tokens):
        if token.startswith('MEDIDA') and index + 1 < len(tokens):
            candidate = tokens[index + 1].strip('.:,;')
            if candidate in unit_codes:
                return candidate
    return ''


def recover_text_cell(image, bounds, initial, is_reference=False):
    text = (initial or '').strip()
    cell = image.crop(bounds).convert('L')
    low, high = cell.getextrema()
    if high - low < 24:
        return text
    noisy = bool(re.search(r"['!|;]|Ã", text))
    if is_reference:
        if not text or noisy or any(ord(ch) > 127 for ch in text):
            reread = read_cell_grayscale(image, bounds, scale=2).strip()
            if reread and not re.search(r"['!|;]|Ã", reread):
                return reread
        return text
    if not text or len(text) < 4 or noisy:
        reread = read_cell_grayscale(image, bounds, scale=2).strip()
        if not reread:
            reread = read_cell_grayscale(image, bounds, scale=3).strip()
        if reread:
            return reread
    elif re.search(r'\b[A-Z0-9]{2,}-[A-Z0-9-]*[O1][A-Z0-9-]*\b', text.upper()):
        reread = read_cell_grayscale(image, bounds, scale=3).strip()
        if reread and not re.search(r"['!|;]|Ã", reread):
            return reread
    return text


def capture_stable_grid(grid):
    image = capture(grid)
    previous = image.tobytes()
    for _ in range(2):
        current_img = capture(grid)
        current = current_img.tobytes()
        if current == previous:
            return current_img
        image = current_img
        previous = current
        time.sleep(.12)
    return image


def order_items(dialog, order_number=''):
    from diagnostico import registrar_evento

    started = time.monotonic()
    grid_size = ''
    try:
        grid = one(children(dialog, 'TAdvStringGrid'), 'A grade de produtos do F7 não foi identificada.')
        image = capture_stable_grid(grid)
        grid_size = f'{image.width}x{image.height}'
        edges, start, height, count = separation_grid_geometry(image)
        confirm_separation_header(image, edges, start)

        items = []
        unit_codes = {'UN', 'UND', 'UNID', 'MT', 'MTS', 'M', 'CM', 'MM', 'CX', 'PCT', 'PC', 'PÇ',
                      'PCA', 'KG', 'G', 'L', 'ML', 'PAR', 'RL', 'KIT', 'PR', 'CJ', 'DZ'}
        for offset, cells in enumerate(read_cells(image, edges, count, height, start, list(range(7)))):
            index, sku, barcode, reference, name, unit, qty = cells
            y = start + offset * height

            def bounds(column):
                return edges[column] + 1, y + 1, edges[column + 1], y + height

            if not confirm_row_index(image, bounds(0), index, offset + 1, order_number=order_number):
                raise ConsultaIncompleta(f'A sequência da linha {offset + 1} do F7 não foi confirmada.')
            unit = recover_unit_cell(image, bounds(5), unit, unit_codes)
            sku = confirm_sku_cell(image, bounds(1), sku, order_number=order_number, line_number=offset + 1)
            qty = recover_numeric_cell(image, bounds(6), qty.replace(' ', ''), QUANTIDADE_F7)
            name = recover_text_cell(image, bounds(4), name, is_reference=False)
            reference = recover_text_cell(image, bounds(3), reference, is_reference=True)
            if not sku or not name or not qty or decimal_br(qty) <= 0:
                missing = ', '.join(field for field, valid in (
                    ('SKU', sku), ('descrição', name), ('quantidade', qty and decimal_br(qty) > 0)) if not valid)
                raise ConsultaIncompleta(f'Campo ilegível na linha {offset + 1} do F7: {missing}.')
            if not confirm_order_quantity(image, bounds(6), qty):
                raise ConsultaIncompleta(f'Quantidade da linha {offset + 1} (SKU {sku}) não confirmada em duas leituras do F7.')
            barcode = recover_barcode(image, bounds(2), barcode, sku)
            gtin = barcode if re.fullmatch(r'(?:[0-9]{8}|[0-9]{12,14})', barcode) else ''
            items.append(dict(sku=sku, barcode=barcode, gtin=gtin, reference=reference,
                              name=name, unit=unit, qty=qty.replace('.', '').replace(',', '.')))

        if sum(Decimal(row['qty']) for row in items) != order_quantity_total(dialog, grid):
            raise ConsultaIncompleta('A soma das linhas visíveis do F7 difere do total do pedido.')
        return items
    except ConsultaIncompleta as error:
        registrar_evento(
            'f7_leitura',
            pedido=order_number,
            motivo=str(error),
            duracao_ms=int((time.monotonic() - started) * 1000),
            grade=grid_size,
        )
        raise


def check_catalog(main, invoice, orders):
    import re
    from collections import defaultdict
    from collections import Counter
    counts=Counter(str(r['gtin']).lstrip('0') for o in orders for r in o['items'])
    matched={g for g,n in counts.items() if g and n==1}
    pending=[d for d in invoice.findall('{*}det') if (d.findtext('{*}prod/{*}cEAN') or '').lstrip('0') not in matched]
    if not pending:return [],[],[]
    existing=forms('TForm_Produtos')
    if existing:form=existing[0]
    else:
        # Produtos is an owner-drawn submenu in this version. Its associated
        # Grupos/Marcas options distinguish it from the Padronizados menu.
        menu=u.GetMenu(main)
        cad=None
        for i in range(u.GetMenuItemCount(menu)):
            b=c.create_unicode_buffer(120);u.GetMenuStringW(menu,i,b,120,1024)
            if b.value.replace('&','')=='Cadastro':cad=u.GetSubMenu(menu,i)
        if not cad:raise ConsultaIncompleta('Menu Cadastro indisponível.')
        for i in range(u.GetMenuItemCount(cad)):
            sub=u.GetSubMenu(cad,i)
            if not sub:continue
            labels=[]
            for j in range(u.GetMenuItemCount(sub)):
                b=c.create_unicode_buffer(120);u.GetMenuStringW(sub,j,b,120,1024)
                labels.append(b.value.replace('&',''))
            if {'Cadastro...','Marcas...','Subgrupos...'}.issubset(labels):
                u.PostMessageW(main,273,menu_id(sub,['Cadastro...']),0)
                break
        form=wait_form('TForm_Produtos')
    u.SendMessageW(u.GetParent(form),0x222,form,0)
    time.sleep(.3)
    combos=children(form,'TComboBox')
    field=next(h for h in combos if 'NÚMERO GTIN' in combo_options(h))
    mode=next(h for h in combos if 'CONTENDO...' in combo_options(h))
    for h in combos:
        if '(TODOS)' in combo_options(h):select_combo(h,'(TODOS)')
    for h in children(form,'TCheckBox'):
        if 'inativos' in info(h)[1].lower() and not u.SendMessageW(h,240,0,0):
            u.SendMessageW(h,245,0,0)
    edit=max(children(form,'TEdit'),key=lambda h:rect(h).right-rect(h).left)
    grid=min(children(form,'TDBGrid'),key=lambda h:rect(h).top)
    products={};checked=[];notes=[]
    from collections import Counter
    codes=Counter(str(r['gtin']).lstrip('0') for o in orders for r in o['items'])
    match_codes={p.findtext('{*}prod/{*}cProd') for p in pending}
    for order in orders:
        for row in order['items']:
            if codes[str(row['gtin']).lstrip('0')]<2:
                continue
            select_combo(field,'CÓDIGO');select_combo(mode,'IGUAL A...')
            u.SendMessageW(edit,12,0,row['sku'])
            u.PostMessageW(edit,256,13,0);u.PostMessageW(edit,258,13,0);u.PostMessageW(edit,257,13,0)
            time.sleep(.5)
            for memo in children(form,'TDBMemo'):
                buf=c.create_unicode_buffer(16000);u.SendMessageW(memo,13,len(buf),buf)
                first=next(iter(buf.value.strip().splitlines()),'')
                ref=re.search(r' - ([0-9]{4,14})\s*$',first)
                if not ref or ref[1] not in match_codes:
                    continue
                shown=lines(words(capture(grid).crop((0,0,110,60))))
                sku_visible=any(t.isdigit() and int(t)==int(row['sku']) for line in shown for t in line)
                printed=row.get('reference','')
                # The grid font renders 1/I and 0/O alike. Require the supplier's
                # full numeric code in the product memo and the matching model.
                norm=lambda text: clean(text).translate(str.maketrans({'I':'1','O':'0'}))
                if sku_visible or (len(printed)>=6 and norm(first).startswith(norm(printed))):
                    row.setdefault('supplier_codes',[]).append(ref[1])

    for detail in pending:
        p=detail.find('{*}prod')
        barcode=p.findtext('{*}cEAN') or ''
        code=p.findtext('{*}cProd') or ''
        desc=clean(p.findtext('{*}xProd') or '')
        terms=re.sub(r'\bCTRL\b','CONTROLE',desc).split()
        terms=[t for t in terms if t not in ('C','S','COM','SEM','FIO','UN','CX') and not t.isdigit()]
        requests=[('NÚMERO GTIN',barcode),('CÓDIGO DO FORNECEDOR',code),
                  ('DESCRIÇÃO',' '.join(terms[:4])),('DESCRIÇÃO',' '.join(terms[:2]))]
        for fieldname,term in dict.fromkeys(requests):
            if not term:continue
            select_combo(field,fieldname);select_combo(mode,'CONTENDO...' if fieldname=='DESCRIÇÃO' else 'IGUAL A...')
            u.SendMessageW(edit,12,0,term)
            u.PostMessageW(edit,256,13,0);u.PostMessageW(edit,258,13,0);u.PostMessageW(edit,257,13,0)
            time.sleep(.5)
            for row in lines(words(capture(grid))):
                if not row:continue
                sku=row[0].strip('|>').strip()
                if not re.fullmatch(r'\d{3,8}',sku):continue
                normal=sku.zfill(6)
                exact=barcode.isdigit() and any(v.isdigit() and v.lstrip('0')==barcode.lstrip('0') for v in row[1:])
                name=' '.join(row[1:]).split(',')[0]
                if sku and name:
                    products.setdefault(normal,{'sku':normal,'name':name,'gtin':''})
                    if exact:products[normal]['gtin']=barcode
        checked.append(detail.get('nItem'))
    return list(products.values()),checked,notes

def _is_valid_catalog_model_token(tok):
    from identidade_produto import NON_MODEL_TRAILING_REFS

    if len(tok) < 6 or tok in NON_MODEL_TRAILING_REFS:
        return False
    if re.search(r'[A-Z]', tok) and re.search(r'[0-9]', tok):
        return True
    if re.fullmatch(r'\d+(?:-\d+){1,4}', tok) and len(tok) >= 8:
        return True
    if re.fullmatch(r'[A-Z]{2,}(?:[-/][A-Z0-9]+)+', tok) and len(tok) >= 8:
        return True
    return False


def _extract_catalog_model_tokens(texts):
    tokens = []
    seen = set()
    for text in texts:
        upper = str(text or '').upper()
        for tok in re.findall(r'[A-Z0-9]+(?:[._/-]+[A-Z0-9]+)*', upper):
            tok = tok.strip('._/-')
            if _is_valid_catalog_model_token(tok) and tok not in seen:
                seen.add(tok)
                tokens.append(tok)
            if '-' in tok:
                prefix, suffix = tok.split('-', 1)
                if prefix.isalpha() and len(prefix) >= 4 and not re.search(r'[0-9]', prefix):
                    suffix = suffix.strip('._/-')
                    if _is_valid_catalog_model_token(suffix) and suffix not in seen:
                        seen.add(suffix)
                        tokens.append(suffix)
    return tokens


def _trailing_title_references(texts):
    from identidade_produto import NON_MODEL_TRAILING_REFS, PACK_TOKEN, SPECIFICATION_TOKEN

    refs = []
    seen = set()
    for text in texts:
        first_line = next((ln.strip() for ln in str(text or '').splitlines() if ln.strip()), '')
        match = re.search(r'\s+-\s*([A-Z0-9][A-Z0-9._/-]{5,})\s*$', first_line.upper())
        if not match:
            continue
        tok = match[1].strip('._/-')
        if (not tok or tok in seen or tok in NON_MODEL_TRAILING_REFS
                or PACK_TOKEN.fullmatch(tok) or SPECIFICATION_TOKEN.fullmatch(tok)):
            continue
        seen.add(tok)
        refs.append(tok)
    return refs


def _apply_catalog_text_to_row(row, catalog_texts):
    cleaned = [str(t or '').strip() for t in catalog_texts if str(t or '').strip()]
    if not cleaned:
        return False
    changed = False
    old_name = str(row.get('name') or '').strip()
    best_name = old_name
    first_lines = []
    for text in cleaned:
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), '')
        if first_line:
            first_lines.append(first_line)
        if len(first_line) > len(best_name) and re.search(r'[A-Za-z]', first_line):
            best_name = first_line
    if best_name != old_name:
        row['name'] = best_name
        changed = True
    old_ref = str(row.get('reference') or '').strip().upper()
    title_refs = _trailing_title_references(cleaned)
    if old_ref:
        if old_ref in title_refs:
            return changed
        t_candidates = sorted({t for t in title_refs if len(t) > len(old_ref) and t.startswith(old_ref)})
        if not t_candidates and len(old_ref) >= 8:
            t_candidates = sorted({t for t in title_refs if len(t) > len(old_ref) and t.startswith(old_ref[:-1])})
        if len(t_candidates) == 1:
            row['reference'] = t_candidates[0]
            return True
        tokens = _extract_catalog_model_tokens(cleaned)
        candidates = sorted({tok for tok in tokens if len(tok) > len(old_ref) and tok.startswith(old_ref)})
        if not candidates and len(old_ref) >= 8:
            candidates = sorted({tok for tok in tokens if len(tok) > len(old_ref) and tok.startswith(old_ref[:-1])})
        if len(candidates) == 1:
            candidate = candidates[0]
            if (old_ref in _extract_catalog_model_tokens(first_lines)
                    and re.fullmatch(rf'{re.escape(old_ref)}\.(?:BWZ|AWZ|BR|BZ)', candidate)):
                return changed
            row['reference'] = candidate
            changed = True
    elif len(title_refs) == 1:
        row['reference'] = title_refs[0]
        changed = True
    else:
        tokens = _extract_catalog_model_tokens(cleaned)
        if len(tokens) == 1:
            row['reference'] = tokens[0]
            changed = True
    return changed


def _catalog_text_matches_row(row, texts):
    joined = clean(' '.join(texts))
    if not joined:
        return False
    compact = joined.replace(' ', '')
    joined_words = set(joined.split())
    raw_ref = clean(row.get('reference') or '').replace(' ', '')
    if len(raw_ref) >= 8:
        return raw_ref[:-1] in compact
    if len(raw_ref) >= 5:
        if raw_ref in compact:
            return True
        raw_upper = str(row.get('reference') or '').strip().upper()
        reg_match = re.fullmatch(r'([A-Z0-9]{4,})[-.](?:BR|BZ)', raw_upper)
        if reg_match:
            base_ref = clean(reg_match[1]).replace(' ', '')
            if len(base_ref) >= 4 and base_ref in joined_words:
                return True
        return False
    name_words = [w for w in clean(row.get('name') or '').split() if len(w) >= 4]
    if not name_words:
        return False
    matched = sum(1 for w in name_words[:5] if w in joined_words or any(jw.startswith(w) for jw in joined_words))
    return matched >= min(2, len(name_words))


def _invoice_product_tokens(product):
    name = str(product.get('name') or '').upper()
    tokens = set(re.findall(r'(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*[0-9])[A-Z0-9-]{5,}', name))
    code = str(product.get('code') or '').strip().upper()
    if len(code) >= 5 and re.search(r'[A-Z]', code) and re.search(r'[0-9]', code):
        tokens.add(code)
    return tokens


def _row_order_refs(row):
    refs = set()
    ref = str(row.get('reference') or '').strip().upper()
    if ref:
        refs.add(ref)
    match = re.search(r'\s+-\s*([0-9]{6,12})\s*$', str(row.get('name') or '').upper())
    if match:
        refs.add(match[1])
    return refs


def _unmatched_order_rows(invoice, orders):
    from identidade_produto import extract_exact_order_ref_matches
    from importar_pedidos import cnpj, gtin, numeric_supplier_reference

    products = invoice.get('products') or invoice.get('items') or []
    if not products or not orders:
        return []
    inv_cnpj = cnpj(invoice.get('cnpj'))
    exact_orders = [o for o in orders if o.get('supplier_cnpj') == inv_cnpj and o.get('items')]
    if not exact_orders:
        return []
    all_rows = [row for o in exact_orders for row in o['items'] if row.get('sku')]
    if not all_rows:
        return []
    row_gtins = {gtin(r.get('gtin')) for r in all_rows if gtin(r.get('gtin'))}
    row_refs = set()
    for r in all_rows:
        row_refs.update(_row_order_refs(r))
    inv_gtins = set()
    inv_tokens = set()
    unmatched_products = []
    for product in products:
        p_gtin = gtin(product.get('gtin'))
        p_tokens = _invoice_product_tokens(product)
        if not p_gtin:
            if num_ref := numeric_supplier_reference(product):
                p_tokens.add(num_ref)
            p_tokens.update(extract_exact_order_ref_matches(product.get('name') or '', row_refs))
        if p_gtin:
            inv_gtins.add(p_gtin)
        inv_tokens.update(p_tokens)
        if (p_gtin and p_gtin in row_gtins) or (p_tokens & row_refs):
            continue
        unmatched_products.append(product)
    if not unmatched_products:
        return []
    pending = []
    for row in all_rows:
        r_gtin = gtin(row.get('gtin'))
        r_ref = str(row.get('reference') or '').strip().upper()
        r_refs = _row_order_refs(row)
        if (r_gtin and r_gtin in inv_gtins) or (r_refs & inv_tokens):
            continue
        if not r_ref or len(r_ref) >= 9 or len(str(row.get('name') or '').strip()) >= 45:
            pending.append(row)
    return pending


def enrich_unmatched_items_from_catalog(main, invoice, orders):
    from diagnostico import registrar_evento

    rows = _unmatched_order_rows(invoice, orders)
    if not rows:
        return
    opened_by_us = False
    form = None
    try:
        existing = forms('TForm_Produtos')
        if existing:
            form = existing[0]
        else:
            menu = u.GetMenu(main)
            cad = None
            for i in range(u.GetMenuItemCount(menu)):
                b = c.create_unicode_buffer(120)
                u.GetMenuStringW(menu, i, b, 120, 1024)
                if b.value.replace('&', '') == 'Cadastro':
                    cad = u.GetSubMenu(menu, i)
            if not cad:
                raise ConsultaIncompleta('Menu Cadastro indisponível.')
            for i in range(u.GetMenuItemCount(cad)):
                sub = u.GetSubMenu(cad, i)
                if not sub:
                    continue
                labels = []
                for j in range(u.GetMenuItemCount(sub)):
                    b = c.create_unicode_buffer(120)
                    u.GetMenuStringW(sub, j, b, 120, 1024)
                    labels.append(b.value.replace('&', ''))
                if {'Cadastro...', 'Marcas...', 'Subgrupos...'}.issubset(labels):
                    u.PostMessageW(main, 273, menu_id(sub, ['Cadastro...']), 0)
                    break
            form = wait_form('TForm_Produtos', seconds=18)
            opened_by_us = True
        u.SendMessageW(u.GetParent(form), 0x222, form, 0)
        time.sleep(.3)
        combos = children(form, 'TComboBox')
        field = next(h for h in combos if 'NÚMERO GTIN' in combo_options(h))
        mode = next(h for h in combos if 'CONTENDO...' in combo_options(h))
        for h in combos:
            if '(TODOS)' in combo_options(h):
                select_combo(h, '(TODOS)')
        for h in children(form, 'TCheckBox'):
            if 'inativos' in info(h)[1].lower() and not u.SendMessageW(h, 240, 0, 0):
                u.SendMessageW(h, 245, 0, 0)
        edit = max(children(form, 'TEdit'), key=lambda h: rect(h).right - rect(h).left)
        grid = min(children(form, 'TDBGrid'), key=lambda h: rect(h).top)
        select_combo(field, 'CÓDIGO')
        select_combo(mode, 'IGUAL A...')
        by_sku = {}
        for row in rows:
            by_sku.setdefault(str(row['sku']).strip(), []).append(row)
        for sku, sku_rows in by_sku.items():
            previous_texts = [
                control_text(h).strip()
                for klass in ('TDBMemo', 'TDBEdit')
                for h in children(form, klass)
                if control_text(h).strip()
            ]
            u.SendMessageW(edit, 12, 0, sku)
            u.PostMessageW(edit, 256, 13, 0)
            u.PostMessageW(edit, 258, 13, 0)
            u.PostMessageW(edit, 257, 13, 0)
            confirmed = False
            catalog_texts = []
            sku_int = int(sku)
            sku_prefix = str(sku_int)
            for attempt in range(5):
                time.sleep(.5 if attempt == 0 else .25)
                catalog_texts = [
                    control_text(h).strip()
                    for klass in ('TDBMemo', 'TDBEdit')
                    for h in children(form, klass)
                    if control_text(h).strip()
                ]
                if ((catalog_texts != previous_texts or (attempt >= 1 and control_text(edit).strip() == sku))
                        and _catalog_text_matches_row(sku_rows[0], catalog_texts)):
                    confirmed = True
                    break
                grid_img = capture(grid)
                crop = grid_img.crop((0, 0, min(220, grid_img.width), min(60, grid_img.height)))
                scaled = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
                for candidate_img in (scaled, ImageOps.invert(scaled.convert('L'))):
                    shown = lines(words(candidate_img))
                    for line in shown:
                        for token in line:
                            norm = token.strip('|>.,;:()[]').translate(str.maketrans('OoIil', '00111'))
                            if norm.isdigit() and int(norm) == sku_int:
                                confirmed = True
                                break
                        if confirmed:
                            break
                    if confirmed:
                        break
                if not confirmed:
                    for handle in children(form, 'TDBMemo'):
                        memo_txt = control_text(handle).strip()
                        if re.match(rf'^0*{re.escape(sku_prefix)}\s*[-–]', memo_txt):
                            confirmed = True
                            break
                if confirmed:
                    break
            if not confirmed:
                registrar_evento('catalogo_sku', 'WARNING', sku=sku, motivo='sku_nao_confirmado',
                                 textos=' | '.join(catalog_texts)[:180])
                continue
            for row in sku_rows:
                old_ref = row.get('reference', '')
                _apply_catalog_text_to_row(row, catalog_texts)
                if row.get('reference', '') == old_ref:
                    registrar_evento('catalogo_sku', 'INFO', sku=sku, ref=old_ref,
                                     textos=' | '.join(catalog_texts)[:180])
    except Exception as error:
        registrar_evento('catalogo_sku', 'WARNING', motivo=str(error) or type(error).__name__)
    finally:
        if opened_by_us and form:
            post(form, 0x0010)
            for _ in range(25):
                if form not in forms('TForm_Produtos'):
                    break
                time.sleep(.08)
        for ped in forms('TForm_ORCA_PED_COMPRA')[:1]:
            u.SendMessageW(u.GetParent(ped), 0x222, ped, 0)


def visible_roots():
    return {h for h in enum(0) if pid(h) == PROCESS and u.IsWindowVisible(h)}


def ready_menu():
    from sessao_intersig import (
        EstadoSessao, classificar_janelas, integridade_da_sessao, janela_de_login, visualizacao_retomavel,
    )

    windows = {handle: info(handle) for handle in visible_roots()}
    menus = [handle for handle, (kind, _) in windows.items() if kind == 'TForm_Menu']
    has_login = any(janela_de_login(handle, enum, info, u) for handle, (kind, _) in windows.items()
                    if kind not in ('TForm_Menu', 'TApplication') and not u.IsIconic(handle))
    state = classificar_janelas([(kind, bool(u.IsIconic(handle)), bool(u.IsWindowEnabled(handle)))
                                 for handle, (kind, _) in windows.items()], has_login)
    preview = None
    if state == EstadoSessao.BLOQUEADO:
        if any(kind == 'TForm_SeparPedido' for kind, _ in windows.values()):
            raise ConsultaIncompleta(EstadoSessao.SEPARACAO.value)
        if children(menus[0], 'TForm_ORCA_PED_COMPRA'):
            preview = visualizacao_retomavel(windows)
    if state != EstadoSessao.PRONTO and preview is None:
        raise ConsultaIncompleta(state.value)

    intersig, leitor = integridade_da_sessao(PROCESS)
    if intersig is not None and leitor is not None and intersig > leitor:
        raise PermissaoLeitor(EstadoSessao.PRIVILEGIOS.value)
    if preview:
        report, number = preview
        resume_from_preview(menus[0], report, number, windows)
    return menus[0]


def resume_from_preview(menu, report, number, windows):
    from sessao_intersig import EstadoSessao

    before = set(windows)
    if visible_roots() != before or info(report) != windows[report]:
        raise ConsultaIncompleta(EstadoSessao.BLOQUEADO.value)

    post(report, 0x0100, 27)  # Esc direcionado à visualização.
    for _ in range(4):
        time.sleep(.10)
        if report not in visible_roots():
            break
    else:
        if visible_roots() != before or info(report) != windows[report]:
            raise ConsultaIncompleta(EstadoSessao.BLOQUEADO.value)
        close_order_preview(report, before - {report}, number)

    remaining = visible_roots()
    if (not u.IsWindowEnabled(menu) or menu not in remaining or not remaining <= before - {report}
            or not children(menu, 'TForm_ORCA_PED_COMPRA')):
        raise ConsultaIncompleta(EstadoSessao.BLOQUEADO.value)


def one(handles, message):
    if len(handles) != 1:
        raise ConsultaIncompleta(message)
    return next(iter(handles))


def post(window, message, wparam=0, lparam=0):
    from sessao_intersig import EstadoSessao

    post_message = c.WinDLL('user32', use_last_error=True).PostMessageW
    post_message.argtypes = (t.HWND, t.UINT, t.WPARAM, t.LPARAM)
    c.set_last_error(0)
    if not post_message(window, message, wparam, lparam):
        if c.get_last_error() == 5:
            raise PermissaoLeitor(EstadoSessao.PRIVILEGIOS.value)
        raise ConsultaIncompleta('O Intersig deixou de responder à consulta.')


def control_text(handle):
    buffer = c.create_unicode_buffer(300)
    u.SendMessageW(handle, 0x000D, len(buffer), buffer)
    return buffer.value


def choose_radio(form, label):
    radio = one([h for h in children(form, 'TRadioButton')
                 if info(h)[1].replace('&', '') == label],
                f'O filtro {label} não foi identificado no Intersig.')
    if u.SendMessageW(radio, 0x00F0, 0, 0) != 1:
        post(radio, 0x00F5)
        for _ in range(20):
            time.sleep(.05)
            if u.SendMessageW(radio, 0x00F0, 0, 0) == 1:
                break
        else:
            raise ConsultaIncompleta(f'O Intersig não confirmou o filtro {label}.')


def combo_options(handle):
    values = []
    for index in range(min(2000, u.SendMessageW(handle, 0x0146, 0, 0))):
        length = u.SendMessageW(handle, 0x0149, index, 0)
        if not 0 <= length <= 2048:
            return []
        buffer = c.create_unicode_buffer(length + 1)
        if u.SendMessageW(handle, 0x0148, index, buffer) < 0:
            return []
        values.append(buffer.value)
    return values


def select_combo(handle, value):
    options = combo_options(handle)
    if value not in options:
        return False
    index = options.index(value)
    if u.SendMessageW(handle, 0x014E, index, 0) != index:
        return False
    control_id = u.GetDlgCtrlID(handle) & 0xffff
    u.SendMessageW(u.GetParent(handle), 0x0111, (1 << 16) | control_id, handle)
    return True


ALL_BRANCHES_ERROR = ('Não foi possível selecionar todas as empresas na consulta de pedidos. '
                      'Selecione TODAS no INTERSIG e clique em Continuar.')


def pedidos_todas(snapshot):
    return any(re.search(r'\bPEDIDOS TODAS\b', clean(' '.join(row))) for row in snapshot)


def branch_option(label):
    return re.sub(r'^\d+\s+', '', clean(label))


def branch_codes_from_form(form):
    codes = {}
    for handle in children(form, 'TComboBox'):
        if not u.IsWindowEnabled(handle):
            continue
        options = combo_options(handle)
        labels = [branch_option(value) for value in options]
        if labels.count('TODAS') == 1 and set(labels) & set(DESTINATION_BRANCHES.values()):
            for raw, label in zip(options, labels):
                if label in KNOWN_BRANCHES and label != 'TODAS':
                    match = re.match(r'^\s*(\d+)\b', raw)
                    if match:
                        codes[match[1].lstrip('0') or '0'] = label
            break
    return codes


def is_radio_checked(form, label):
    for handle in children(form, 'TRadioButton'):
        if info(handle)[1].replace('&', '') == label:
            return u.SendMessageW(handle, 0x00F0, 0, 0) == 1
    return False


def is_all_branches_selected(form):
    for handle in children(form, 'TComboBox'):
        if not u.IsWindowEnabled(handle):
            continue
        options = combo_options(handle)
        labels = [branch_option(value) for value in options]
        if labels.count('TODAS') == 1 and set(labels) & set(DESTINATION_BRANCHES.values()):
            index = u.SendMessageW(handle, 0x0147, 0, 0)
            return 0 <= index < len(options) and branch_option(options[index]) == 'TODAS'
    return False


def pedidos_todas_win32(form):
    return is_radio_checked(form, 'Pedidos') and is_all_branches_selected(form)


def ensure_all_branches(form, grid):
    if pedidos_todas_win32(form) or pedidos_todas(lines(words(capture(form)))):
        return
    candidates = []
    for handle in children(form, 'TComboBox'):
        if not u.IsWindowEnabled(handle):
            continue
        options = combo_options(handle)
        labels = [branch_option(value) for value in options]
        if labels.count('TODAS') == 1 and set(labels) & set(DESTINATION_BRANCHES.values()):
            candidates.append((handle, options[labels.index('TODAS')]))
    handle, target = one(candidates, ALL_BRANCHES_ERROR)
    if not select_combo(handle, target):
        raise ConsultaIncompleta(ALL_BRANCHES_ERROR)
    # Confirma a troca sem exigir que a lista sem filtro caiba em uma página.
    previous = None
    for _ in range(10):
        time.sleep(.30)
        options = combo_options(handle)
        index = u.SendMessageW(handle, 0x0147, 0, 0)
        selected = 0 <= index < len(options) and options[index] == target
        if not selected or not (pedidos_todas_win32(form) or pedidos_todas(lines(words(capture(form))))):
            previous = None
            continue
        grid_state = capture(grid).tobytes()
        if grid_state == previous:
            return
        previous = grid_state
    raise ConsultaIncompleta(ALL_BRANCHES_ERROR)


def total_da_lista(snapshot, confirmed_win32=False):
    if not confirmed_win32 and not pedidos_todas(snapshot):
        return None
    for row in snapshot:
        footer = ' '.join(row)
        match = re.search(r'\bQtde\s*[:.]\s*([0-9]+|O)\s*[-–]?\s*Total\b', footer, re.I)
        if match:
            count = 0 if match[1].upper() == 'O' else int(match[1])
            limit = re.search(r'Limite de Registros\s*:\s*(\d+)', footer, re.I)
            if limit and 0 < int(limit[1]) <= count:
                raise ConsultaIncompleta('A lista alcançou o limite de registros do Intersig.')
            return count
    return None


KNOWN_BRANCHES = set(DESTINATION_BRANCHES.values()) | {'TODAS'}
ORDER_TOTAL_HEADERS = {'TOTAL GERAL', 'VALOR TOTAL', 'VLR TOTAL', 'TOTAL DO PEDIDO'}


def order_total_column(headers):
    candidates = [index for index, label in enumerate(headers) if clean(label) in ORDER_TOTAL_HEADERS]
    return candidates[0] if len(candidates) == 1 else None


def order_total(value):
    value = value.removeprefix('R$').strip().replace(' ', '')
    if re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{2}', value):
        return decimal_br(value)
    return None


def prioritize_orders(entries, invoice):
    destination = destination_branch(invoice.get('recipient'))
    raw_total = invoice.get('total', '')
    target = Decimal(raw_total) if isinstance(raw_total, str) and re.fullmatch(
        r'[0-9]{1,15}(?:\.[0-9]{1,2})?', raw_total) else None

    def priority(entry):
        _, _, branch, total = entry
        group = branch_priority(branch, destination)
        difference = abs(total - target) if total is not None and target is not None else Decimal('Infinity')
        return group, difference

    return sorted(entries, key=priority)


def branch_priority(branch, destination):
    branch = clean(branch)
    if not destination or branch in (destination, 'TODAS'):
        return 0
    return 2 if branch in KNOWN_BRANCHES else 1


def priority_orders_cover_invoice(products, orders, destination):
    from identidade_produto import (
        declared_product_models, extract_exact_order_ref_matches, linkable_model_tokens,
        model_tokens, models_equivalent, own_model_tokens, product_conflicts,
    )
    from importar_pedidos import confirmed_description_reference, gtin, numeric_supplier_reference

    if not isinstance(products, list) or not products:
        return False
    rows = [row for order in orders for row in order['items']]
    row_ref_sets = [_row_order_refs(row) for row in rows]
    all_order_refs = set().union(*row_ref_sets) if row_ref_sets else set()
    preferred_skus = {row['sku'] for order in orders if branch_priority(order['branch'], destination) == 0
                      for row in order['items']}
    sku_counts = Counter(row['sku'] for row in rows)
    barcodes = [gtin(row.get('gtin')) for row in rows]
    for product in products:
        if not isinstance(product, dict) or not all(isinstance(product.get(key), str)
                                                    for key in ('gtin', 'code', 'name')):
            return False
        barcode = gtin(product['gtin'])
        row = None
        same_barcode = False
        if barcode and barcodes.count(barcode) == 1:
            row = rows[barcodes.index(barcode)]
            same_barcode = True
        else:
            item_models = linkable_model_tokens(product['name'])
            if item_models:
                def _candidate_matches(candidate):
                    candidate_models = linkable_model_tokens(
                        candidate.get('name', ''),
                        own_model_tokens(candidate.get('name', '')) | declared_product_models(candidate),
                    )
                    return all(
                        any(models_equivalent(fm, cm) for cm in candidate_models)
                        for fm in item_models
                    )

                model_matches = [candidate for candidate in rows if _candidate_matches(candidate)]
                if len(model_matches) == 1:
                    row = model_matches[0]
            if row is None:
                ref_code = ''
                if not barcode:
                    inv_code = product['code'].strip().upper()
                    if inv_code in model_tokens(inv_code):
                        ref_code = inv_code
                    else:
                        ref_code = numeric_supplier_reference(product)
                if not ref_code:
                    ref_code = confirmed_description_reference(product)
                if ref_code:
                    ref_matches = [
                        candidate for candidate, refs in zip(rows, row_ref_sets)
                        if ref_code in refs
                    ]
                    if len(ref_matches) == 1:
                        row = ref_matches[0]
            if row is None and not barcode:
                matched_refs = extract_exact_order_ref_matches(product['name'], all_order_refs)
                if matched_refs:
                    ref_matches = [
                        candidate for candidate, refs in zip(rows, row_ref_sets)
                        if refs & set(matched_refs)
                    ]
                    if len(ref_matches) == 1:
                        row = ref_matches[0]
        if row is None:
            return False
        if (row['sku'] not in preferred_skus or sku_counts[row['sku']] != 1 or
                product_conflicts(product, row, same_barcode=same_barcode)):
            return False
        reference = confirmed_description_reference(product)
        for other in rows:
            if other is row:
                continue
            if (product['code'] in other.get('supplier_codes', []) or
                    (reference and reference == str(other.get('reference') or '').strip().upper())):
                return False
    return True


def search_covers_invoice(invoice, found_orders):
    from importar_pedidos import cnpj

    expected_cnpj = cnpj(invoice.get('cnpj'))
    exact_orders = [
        order for order in found_orders.values()
        if cnpj(order.get('supplier_cnpj')) == expected_cnpj and order['items'] and not order.get('items_error')
    ]
    if not exact_orders or not invoice.get('products'):
        return False
    return priority_orders_cover_invoice(
        invoice['products'], exact_orders, destination_branch(invoice.get('recipient'))
    )


def _normalize_branch_code(raw_code):
    digits = raw_code.translate(str.maketrans('OoIil|', '001111'))
    match = re.search(r'\d+', digits)
    return (match[0].lstrip('0') or '0') if match else ''


def _branch_text_matches(after, expected):
    if not after or not expected:
        return False
    if expected == 'FILIAL SC':
        return bool(re.match(r'^F[I1](?:L|U)', after))
    if expected == 'CORPORATIVO':
        return after.startswith('CORP')
    if expected == 'MATRIZ':
        return after.startswith('MATR')
    return after == expected


def parse_order_branch(branch_text, code_map=None):
    if '/' in branch_text:
        before, after_raw = branch_text.split('/', 1)
        after = clean(after_raw)
        if after:
            after = after.replace('FILIALSC', 'FILIAL SC')
            if after.startswith('FILIAL SC') or re.fullmatch(r'F[I1](?:LI|U|L1)AL\s*SC', after):
                return 'FILIAL SC'
            if after.startswith('CORPO'):
                return 'CORPORATIVO'
            if after in KNOWN_BRANCHES:
                return after
            if code_map:
                expected = code_map.get(_normalize_branch_code(before))
                if expected and _branch_text_matches(after, expected):
                    return expected
            return after
    text = clean(branch_text)
    match = re.match(r'^[0-9OIL]+\s+(?:[I1|]\s+)?(MATRIZ|CORPO[A-Z]*|F[I1](?:LI|U|L1)AL\s*SC|FILIAL\s*SC|TODAS)\b', text)
    if match:
        branch = match[1].replace('FILIALSC', 'FILIAL SC')
        if branch.startswith('F'):
            return 'FILIAL SC'
        if branch.startswith('CORPO'):
            return 'CORPORATIVO'
        return branch
    if code_map:
        code_match = re.match(r'^([0-9OIL]+)\s+(?:[I1|]\s+)?(.+)$', text)
        if code_match:
            expected = code_map.get(_normalize_branch_code(code_match[1]))
            if expected and _branch_text_matches(code_match[2], expected):
                return expected
    return None


def read_order_list(form, grid):
    """Exige a mesma lista em duas leituras antes de abrir qualquer pedido."""
    previous = None
    for _ in range(4):
        time.sleep(.65)
        confirmed_win32 = pedidos_todas_win32(form)
        snapshot = lines(words(capture(form)))
        count = total_da_lista(snapshot, confirmed_win32=confirmed_win32)
        if count is None:
            previous = None
            continue
        entries = []
        if count:
            img = capture(grid)
            borders = [x for x in range(1, img.width - 1) if img.getpixel((x, 2)) == (192, 192, 192)]
            if len(borders) < 5 or count * 21 + 21 > img.height:
                raise ConsultaIncompleta('A lista de pedidos excede a página que o app consegue ler.')
            columns = list(range(len(borders) - 1))
            headers, = read_cells(img, borders, 1, 21, 0, columns)
            total_column = order_total_column(headers)
            fields = [0, 1] + ([total_column] if total_column is not None else [])
            code_map = branch_codes_from_form(form)
            for index, (branch, number, *amount) in enumerate(read_cells(img, borders, count, 21, 21, fields)):
                y = 21 + index * 21
                retry_branch = ''
                parsed_branch = parse_order_branch(branch, code_map=code_map)
                if parsed_branch not in KNOWN_BRANCHES:
                    branch_bounds = (borders[0] + 1, y + 1, borders[1], y + 21)
                    for reader_fn in (isolated_cell, read_cell_grayscale):
                        retry_branch = reader_fn(img, branch_bounds, scale=3)
                        candidate = parse_order_branch(retry_branch, code_map=code_map)
                        if candidate in KNOWN_BRANCHES:
                            parsed_branch = candidate
                            break
                        if parsed_branch is None and candidate is not None:
                            parsed_branch = candidate
                if not number.isascii() or not number.isdecimal():
                    number_bounds = (borders[1] + 1, y + 1, borders[2], y + 21)
                    number = recover_numeric_cell(img, number_bounds, number.replace(' ', ''), r'[0-9]+')
                if not number.isascii() or not number.isdecimal() or parsed_branch is None:
                    from diagnostico import registrar_evento
                    registrar_evento('lista_pedidos', 'WARNING', linha=index + 1,
                                     filial=branch, filial_retry=retry_branch, pedido=number, motivo='linha_ilegivel')
                    raise ConsultaIncompleta('Alguma linha da lista de pedidos ficou ilegível.')
                # A razão social da grade pode estar truncada ou mal reconhecida.
                # O F3 confirma o CNPJ no relatório de cada pedido.
                entries.append((index, number, parsed_branch,
                                order_total(amount[0]) if amount else None))
            if len({entry[1].lstrip('0') for entry in entries}) != count:
                raise ConsultaIncompleta('A lista contém códigos de pedido repetidos ou ilegíveis.')
        identity = [entry[:3] for entry in entries]
        if previous is not None and identity == [entry[:3] for entry in previous]:
            return [entry[:3] + (entry[3] if entry[3] == prior[3] else None,)
                    for entry, prior in zip(entries, previous)]
        previous = entries
    raise ConsultaIncompleta('Não foi possível confirmar a lista. Verifique se a empresa está em TODAS '
                             'na tela de Pedidos e tente novamente.')


def _extract_matricial_heading(text):
    return re.search(r'ORDEM DE COMPRA\s+N[º°Oo.]?\.?\s*(\d+)', text or '', re.I)


def wait_matricial(before, number):
    """Só devolve uma visualização cujo cabeçalho confirme o número do pedido."""
    deadline = time.monotonic() + 8
    window_seen = False
    while time.monotonic() < deadline:
        added = visible_roots() - before
        if added:
            window_seen = True
        previews = [handle for handle in added if info(handle)[0] == 'TForm_Rel']
        if previews:
            report = one(previews, 'O F3 abriu mais de um relatório. Confira o Intersig.')
            content = ''
            heading = None
            for handle in enum(report):
                win_text = control_text(handle)
                if 'ORDEM DE COMPRA' in win_text.upper():
                    maybe = _extract_matricial_heading(win_text)
                    if maybe:
                        content = win_text
                        heading = maybe
                        break
            if heading is None:
                img = capture(report)
                content = '\n'.join(' '.join(row) for row in lines(words(img)))
                heading = _extract_matricial_heading(content)
                if heading and int(heading[1]) != int(number):
                    upscaled = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
                    up_content = '\n'.join(' '.join(row) for row in lines(words(upscaled)))
                    up_heading = _extract_matricial_heading(up_content)
                    if up_heading:
                        content = up_content
                        heading = up_heading
            if heading:
                if int(heading[1]) != int(number):
                    from diagnostico import registrar_evento
                    title = info(report)[1]
                    header_line = next(
                        (ln.strip() for ln in content.splitlines() if 'ORDEM DE COMPRA' in ln.upper()),
                        '',
                    )[:120]
                    registrar_evento('f3_numero', 'WARNING', esperado=number, lido=heading[1],
                                     titulo=title, linha=header_line, motivo='ordem_divergente')
                    try:
                        close_order_preview(report, before, number)
                    except ConsultaIncompleta:
                        pass
                    raise ConsultaIncompleta(f'O F3 mostrou outra ordem no lugar do pedido {number}.')
                return report, content
        time.sleep(.20)
    if window_seen:
        raise ConsultaIncompleta(f'O F3 abriu uma janela, mas a ordem {number} não foi confirmada. '
                                 'Confira se o Intersig está pedindo confirmação para visualizar.')
    raise ConsultaIncompleta(f'O relatório do pedido {number} não apareceu após o F3.')


def view_order_row(grid, index, shortcut):
    y = 21 + index * 21 + 10
    position = y << 16 | 30
    post(grid, 0x0201, 1, position)
    post(grid, 0x0202, 0, position)
    post(grid, 0x0100, shortcut)
    post(grid, 0x0101, shortcut)


def close_order_preview(report, before, number):
    if report not in visible_roots() - before:
        return
    post(report, 0x0010)
    for _ in range(25):
        if report not in visible_roots():
            return
        time.sleep(.08)
    raise ConsultaIncompleta(f'Feche a visualização do pedido {number} no Intersig.')


def supplier_in_matricial(grid, index, number):
    from importar_pedidos import supplier_cnpj_from_report

    before = visible_roots()
    view_order_row(grid, index, 114)
    report, content = wait_matricial(before, number)
    try:
        identity = supplier_cnpj_from_report(content)
        if not identity:
            for handle in enum(report):
                win_text = control_text(handle)
                if 'ORDEM DE COMPRA' in win_text.upper():
                    identity = supplier_cnpj_from_report(win_text)
                    if identity:
                        break
        upscaled_content = ''
        if not identity:
            time.sleep(.30)
            report, content = wait_matricial(before, number)
            identity = supplier_cnpj_from_report(content)
        if not identity:
            img = capture(report)
            upscaled = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
            upscaled_content = '\n'.join(' '.join(row) for row in lines(words(upscaled)))
            identity = supplier_cnpj_from_report(upscaled_content)
        if not identity:
            header_crop = img.crop((0, 0, img.width, max(120, int(img.height * 0.42))))
            header_words = words(header_crop)
            # words() amplia a imagem em 2x; dividir coordenadas por 2 para voltar ao espaço 1x.
            supplier_y = [w['y'] / 2 for w in header_words if re.search(r'^(?:CLIENTE|FORNECEDOR)', w['text'], re.I)]
            min_y = min(supplier_y) if supplier_y else None
            end_y = [w['y'] / 2 for w in header_words
                     if min_y is not None and w['y'] / 2 > min_y + 4
                     and re.search(r'^(?:TELEFONES?|VENDEDOR|PRODUTO)', w['text'], re.I)]
            max_y = min(end_y) if end_y else header_crop.height
            cpf_words = [
                w for w in header_words
                if re.search(r'CPF|CNPJ', w['text'], re.I)
                and (min_y is None or min_y <= w['y'] / 2 <= max_y)
            ]
            for w in cpf_words[:2]:
                wx, wy, ww, wh = w['x'] / 2, w['y'] / 2, w['width'] / 2, w['h'] / 2
                left = max(0, int(wx) - 8)
                upper = max(0, int(wy) - 4)
                right = min(header_crop.width, int(wx + ww) + 320)
                lower = min(header_crop.height, int(wy + wh) + 6)
                if right <= left + 4 or lower <= upper + 4:
                    continue
                bounds = (left, upper, right, lower)
                for scale in (2, 3, 4):
                    line_text = isolated_cell(header_crop, bounds, scale=scale)
                    identity = supplier_cnpj_from_report('Cliente : X\n' + line_text)
                    if identity:
                        upscaled_content = line_text
                        break
                if identity:
                    break
                crop_line = header_crop.crop(bounds)
                nearest_tile = ImageOps.expand(
                    crop_line.resize((crop_line.width * 3, crop_line.height * 3), Image.Resampling.NEAREST),
                    border=16,
                    fill=(255, 255, 255),
                )
                line_text = '\n'.join(' '.join(row) for row in lines(words(nearest_tile)))
                identity = supplier_cnpj_from_report('Cliente : X\n' + line_text)
                if identity:
                    upscaled_content = line_text
                    break
        if not identity:
            from diagnostico import registrar_evento
            full = upscaled_content or content
            match_block = re.search(r'(?:Cliente|Fornecedor)[ \t]*:', full, re.I)
            supplier_tail = full[match_block.start():] if match_block else full
            match_doc = re.search(r'\b(?:CPF|CNPJ)\b', supplier_tail, re.I)
            target_tail = supplier_tail[match_doc.start():] if match_doc else supplier_tail
            bloco = ' | '.join(line.strip() for line in target_tail.splitlines() if line.strip())[:180]
            linhas = ' | '.join(line.strip() for line in full.splitlines()[5:14] if line.strip())[:180]
            registrar_evento('f3_cnpj', 'WARNING', pedido=number, bloco=bloco, linhas=linhas,
                             motivo='cnpj_nao_confirmado')
            raise ConsultaIncompleta(f'O F3 abriu o pedido {number}, mas o campo CPF/CNPJ do '
                                     'fornecedor no relatório não pôde ser confirmado.')
        return identity
    finally:
        close_order_preview(report, before, number)


def close_separation(dialog, before):
    if not u.IsWindowVisible(dialog):
        return
    post(dialog, 0x0010)
    confirmed = False
    for _ in range(30):
        if not u.IsWindowVisible(dialog):
            return
        for prompt in visible_roots() - before - {dialog}:
            if (not confirmed and info(prompt) == ('#32770', 'Cancelar') and
                    any(info(h)[1] == 'Tem certeza que deseja Sair?' for h in enum(prompt))):
                button = one([h for h in children(prompt, 'Button') if info(h)[1].replace('&', '') == 'Sim'],
                             'Confirme a saída da consulta F7 no Intersig.')
                post(button, 0x00F5)
                confirmed = True
        time.sleep(.10)
    raise ConsultaIncompleta('Feche a consulta F7 com Cancelar para continuar.')


def view_order_items(grid, index, number):
    before = visible_roots()
    view_order_row(grid, index, 118)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        dialogs = [h for h in visible_roots() - before if info(h)[0] == 'TForm_SeparPedido']
        if dialogs:
            dialog = one(dialogs, 'O F7 abriu mais de uma tela de separação.')
            identity = re.search(r'(\d+)\s*$', info(dialog)[1])
            if not identity or int(identity[1]) != int(number):
                raise ConsultaIncompleta(f'O F7 não confirmou o pedido {number}.')
            try:
                return order_items(dialog, order_number=number)
            finally:
                close_separation(dialog, before)
        time.sleep(.15)
    raise ConsultaIncompleta(f'A consulta F7 do pedido {number} não abriu. Confira os avisos do Intersig.')


GENERIC_SUPPLIER_WORDS = frozenset({
    'COMERCIO', 'COMERCIAL', 'DISTRIBUIDORA', 'DISTRIBUIDOR', 'DISTRIBUICAO',
    'INDUSTRIA', 'INDUSTRIAL', 'IND', 'COM', 'IMPORTADORA', 'IMPORTACAO',
    'EXPORTADORA', 'EXPORTACAO', 'IMP', 'EXP', 'SERVICOS', 'SERVICO',
    'PRODUTOS', 'EQUIPAMENTOS', 'TECNOLOGIA', 'SOLUCOES', 'SISTEMAS', 'BRASIL',
    'LTDA', 'EIRELI', 'ME', 'EPP', 'SA', 'S', 'A', 'CIA', 'SS', 'SLU',
    'DE', 'DO', 'DA', 'DOS', 'DAS', 'E', 'EM', 'NO', 'NA', 'NOS', 'NAS', 'PARA', 'POR',
})


def search_terms(name):
    words = [word for word in clean(name or '').split()
             if len(word) > 1 and word not in GENERIC_SUPPLIER_WORDS]
    unique = list(dict.fromkeys(words))
    longer = [word for word in unique if len(word) >= 3]
    shorter = [word for word in unique if len(word) < 3]
    return longer + shorter


def search_plan(invoice):
    razao_terms = search_terms(invoice.get('supplier', ''))
    fantasia_raw = (invoice.get('fantasy') or '').strip()
    fantasia_terms = search_terms(fantasia_raw) if fantasia_raw else razao_terms
    if fantasia_raw and not fantasia_terms:
        fantasia_terms = razao_terms
    plan = []
    if razao_terms:
        plan.append(('Razão Social', razao_terms[0]))
    if fantasia_terms:
        plan.append(('Fantasia', fantasia_terms[0]))
    if len(razao_terms) >= 2:
        plan.append(('Razão Social', razao_terms[1]))
    if len(fantasia_terms) >= 2:
        plan.append(('Fantasia', fantasia_terms[1]))
    return list(dict.fromkeys(plan))


def _parse_comprado_supplier_name(raw):
    text = re.sub(r'^\s*\d+\s*[/|]\s*', '', str(raw or '')).strip()
    return text


def _comprado_fallback_terms(supplier_names, already_tried):
    ignored = GENERIC_SUPPLIER_WORDS | {'DISTR', 'DIST'}
    tried = set(already_tried or ())
    extra = []
    seen = set()
    for raw_name in supplier_names:
        name = _parse_comprado_supplier_name(raw_name)
        terms = [w for w in search_terms(name) if w not in ignored]
        for term in terms[:2]:
            for mode in ('Razão Social', 'Fantasia'):
                pair = (mode, term)
                if pair not in tried and pair not in seen:
                    seen.add(pair)
                    extra.append(pair)
    return extra


def _find_comprado_button_point(panel_rect, edit_rects):
    if not panel_rect or not edit_rects:
        return None
    rows = []
    for er in sorted(edit_rects, key=lambda r: (r[1], r[0])):
        if not rows or abs(er[1] - rows[-1][0][1]) > 8:
            rows.append([er])
        else:
            rows[-1].append(er)
    if len(rows) < 2:
        return None
    second_row = sorted(rows[1], key=lambda r: r[0])
    if len(second_row) < 2:
        return None
    comprado = second_row[1]
    x = (comprado[2] + 12) - panel_rect[0]
    y = ((comprado[1] + comprado[3]) // 2) - panel_rect[1]
    return (x, y)


def _product_lookup_queries_from_invoice(invoice, limit=3):
    from importar_pedidos import gtin

    items = invoice.get('products') or invoice.get('items') or []
    queries = []
    seen = set()
    for item in items:
        raw_gtin = str(item.get('gtin') or '').strip()
        if gtin(raw_gtin):
            pair = ('NÚMERO GTIN', raw_gtin)
            if pair not in seen:
                seen.add(pair)
                queries.append(pair)
        if len(queries) >= limit:
            return queries
    if queries:
        return queries
    for item in items:
        code = str(item.get('code') or '').strip().upper()
        if len(code) >= 5 and re.search(r'[A-Z]', code) and re.search(r'[0-9]', code):
            pair = ('REFERÊNCIA', code)
            if pair not in seen:
                seen.add(pair)
                queries.append(pair)
        if len(queries) >= limit:
            break
    return queries


def _read_comprado_suppliers(dialog):
    grid = one(children(dialog, 'TDBGrid'), 'Grade de pedidos em aberto não encontrada.')
    img = capture(grid)
    borders = [x for x in range(1, img.width - 1) if img.getpixel((x, 2)) == (192, 192, 192)]
    if len(borders) < 6:
        borders = []
        for x in range(1, img.width - 1):
            px = img.getpixel((x, 2))
            r, g, b = px[:3]
            if abs(r - g) <= 4 and abs(g - b) <= 4 and 175 <= r <= 210:
                if not borders or x - borders[-1] > 10:
                    borders.append(x)
    if len(borders) < 6:
        return []
    columns = list(range(len(borders) - 1))
    headers, = read_cells(img, borders, 1, 21, 0, columns)
    supplier_col = next((i for i, h in enumerate(headers) if 'FORNECEDOR' in clean(h)), None)
    if supplier_col is None and len(headers) >= 7 and clean(headers[1]) == 'PEDIDO':
        supplier_col = 4
    if supplier_col is None:
        return []
    max_rows = min(15, max(0, (img.height - 21) // 21))
    if max_rows <= 0:
        return []
    suppliers = []
    seen = set()
    for (cell_text,) in read_cells(img, borders, max_rows, 21, 21, [supplier_col]):
        name = _parse_comprado_supplier_name(cell_text)
        if not name or not re.search(r'[A-Za-z]{2,}', name):
            continue
        key_name = clean(name)
        if key_name and key_name not in seen:
            seen.add(key_name)
            suppliers.append(name)
    return suppliers


def discover_suppliers_via_product_f7(main, invoice):
    from diagnostico import registrar_evento

    queries = _product_lookup_queries_from_invoice(invoice, limit=3)
    if not queries:
        return []
    opened_by_us = False
    form = None
    discovered = []
    try:
        existing = forms('TForm_Produtos')
        if existing:
            form = existing[0]
        else:
            menu = u.GetMenu(main)
            cad = None
            for i in range(u.GetMenuItemCount(menu)):
                b = c.create_unicode_buffer(120)
                u.GetMenuStringW(menu, i, b, 120, 1024)
                if b.value.replace('&', '') == 'Cadastro':
                    cad = u.GetSubMenu(menu, i)
            if not cad:
                raise ConsultaIncompleta('Menu Cadastro indisponível.')
            for i in range(u.GetMenuItemCount(cad)):
                sub = u.GetSubMenu(cad, i)
                if not sub:
                    continue
                labels = []
                for j in range(u.GetMenuItemCount(sub)):
                    b = c.create_unicode_buffer(120)
                    u.GetMenuStringW(sub, j, b, 120, 1024)
                    labels.append(b.value.replace('&', ''))
                if {'Cadastro...', 'Marcas...', 'Subgrupos...'}.issubset(labels):
                    u.PostMessageW(main, 273, menu_id(sub, ['Cadastro...']), 0)
                    break
            form = wait_form('TForm_Produtos', seconds=18)
            opened_by_us = True
        u.SendMessageW(u.GetParent(form), 0x222, form, 0)
        time.sleep(.3)
        combos = children(form, 'TComboBox')
        field = next(h for h in combos if 'NÚMERO GTIN' in combo_options(h))
        mode = next(h for h in combos if 'CONTENDO...' in combo_options(h))
        for h in combos:
            if '(TODOS)' in combo_options(h):
                select_combo(h, '(TODOS)')
        for h in children(form, 'TCheckBox'):
            if 'inativos' in info(h)[1].lower() and not u.SendMessageW(h, 240, 0, 0):
                u.SendMessageW(h, 245, 0, 0)
        edit = max(children(form, 'TEdit'), key=lambda h: rect(h).right - rect(h).left)
        grid = min(children(form, 'TDBGrid'), key=lambda h: rect(h).top)
        for field_name, term in queries:
            if not select_combo(field, field_name):
                continue
            select_combo(mode, 'IGUAL A...')
            u.SendMessageW(edit, 12, 0, term)
            u.PostMessageW(edit, 256, 13, 0)
            u.PostMessageW(edit, 258, 13, 0)
            u.PostMessageW(edit, 257, 13, 0)
            time.sleep(.6)
            memo_texts = [
                control_text(h).strip()
                for klass in ('TDBMemo', 'TDBEdit')
                for h in children(form, klass)
                if control_text(h).strip()
            ]
            status_text = ' '.join(control_text(h) for h in children(form, 'TStatusBar'))
            if 'TOTAL DE REGISTROS: 0' in status_text.upper() or not memo_texts:
                continue
            before_f7 = visible_roots()
            pos_row = (31 << 16) | 40
            post(grid, 0x0201, 1, pos_row)
            post(grid, 0x0202, 0, pos_row)
            post(grid, 0x0100, 118)
            post(grid, 0x0101, 118)
            distrib = None
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                found_d = [h for h in visible_roots() - before_f7 if info(h)[0] == 'TForm_DistribProd']
                if found_d:
                    distrib = found_d[0]
                    break
                time.sleep(.15)
            if not distrib:
                continue
            try:
                panels = children(distrib, 'TPanel')
                best_panel = None
                best_edits = []
                for pnl in panels:
                    edits = [
                        (er.left, er.top, er.right, er.bottom)
                        for eh in children(pnl, 'TJvValidateEdit')
                        for er in [rect(eh)]
                    ]
                    if len(edits) > len(best_edits):
                        best_panel = pnl
                        best_edits = edits
                if not best_panel:
                    continue
                pr = rect(best_panel)
                pt = _find_comprado_button_point((pr.left, pr.top, pr.right, pr.bottom), best_edits)
                if not pt:
                    continue
                before_ped = visible_roots()
                pos_btn = (pt[1] << 16) | pt[0]
                post(best_panel, 0x0201, 1, pos_btn)
                post(best_panel, 0x0202, 0, pos_btn)
                ped_dialog = None
                deadline_ped = time.monotonic() + 4
                while time.monotonic() < deadline_ped:
                    found_p = [h for h in visible_roots() - before_ped if info(h)[0] == 'TForm_PedCompraProd']
                    if found_p:
                        ped_dialog = found_p[0]
                        break
                    time.sleep(.15)
                if ped_dialog:
                    try:
                        discovered.extend(_read_comprado_suppliers(ped_dialog))
                    finally:
                        post(ped_dialog, 0x0010)
                        for _ in range(25):
                            if ped_dialog not in visible_roots():
                                break
                            time.sleep(.08)
            finally:
                post(distrib, 0x0010)
                for _ in range(25):
                    if distrib not in visible_roots():
                        break
                    time.sleep(.08)
            if discovered:
                break
        return list(dict.fromkeys(discovered))
    except Exception as error:
        registrar_evento('fallback_produtos_f7', 'WARNING', motivo=str(error) or type(error).__name__)
        return []
    finally:
        if opened_by_us and form:
            post(form, 0x0010)
            for _ in range(25):
                if form not in forms('TForm_Produtos'):
                    break
                time.sleep(.08)
        for ped in forms('TForm_ORCA_PED_COMPRA')[:1]:
            u.SendMessageW(u.GetParent(ped), 0x222, ped, 0)


def query_invoice(invoice):
    plan = search_plan(invoice)
    if not plan or not invoice['cnpj'] or not invoice['key']:
        raise ConsultaIncompleta('O XML precisa informar a chave da NF-e, o CNPJ e um nome identificável do fornecedor.')
    main = ready_menu()

    found = forms('TForm_ORCA_PED_COMPRA')
    if not found:
        cmd = menu_id(u.GetMenu(main), ['Compra', 'Orçamentos/Pedidos...'])
        post(main, 0x0111, cmd)
        wait_form('TForm_ORCA_PED_COMPRA')
    form = one(forms('TForm_ORCA_PED_COMPRA'), 'Deixe apenas uma tela de pedidos aberta no Intersig.')
    u.SendMessageW(u.GetParent(form), 0x222, form, 0)
    time.sleep(.2)
    choose_radio(form, 'Pedidos')
    edits = children(form, 'TEdit')
    widths = [(rect(h).right - rect(h).left, h) for h in edits if u.IsWindowEnabled(h)]
    largest = max((width for width, _ in widths), default=0)
    edit = one([h for width, h in widths if width == largest],
               'O campo de busca do fornecedor não foi identificado.')
    grid = one(children(form, 'TDBGrid'), 'A grade de pedidos não foi identificada.')
    ensure_all_branches(form, grid)
    found_orders = {}
    order_cache = {}
    search_error = ''
    tried = []
    tried_pairs = set()

    def _run_search_plan(search_entries, suffix=''):
        nonlocal search_error
        for mode, search in search_entries:
            tried_pairs.add((mode, search))
            tried.append(f'{mode} “{search}”{suffix}')
            try:
                choose_radio(form, mode)
                entries = search_order_list(form, grid, edit, search)
                captured = read_invoice_orders(invoice, entries, main, edit, grid, search, cache=order_cache)
            except ConsultaIncompleta as error:
                if not found_orders:
                    raise
                search_error = f'Busca por {mode} (“{search}”) incompleta. {error}'
                break
            for order in captured:
                number = order['id'].lstrip('0')
                previous = found_orders.get(number)
                if previous:
                    if previous['supplier_cnpj'] != order['supplier_cnpj']:
                        raise ConsultaIncompleta(f'O CNPJ lido para o pedido {number} mudou entre as consultas.')
                    if previous.get('items') and not previous.get('items_error'):
                        if order.get('items_error'):
                            continue
                        if order.get('items') and previous['items'] != order['items']:
                            raise ConsultaIncompleta(f'Os itens lidos para o pedido {number} mudaram entre as consultas.')
                found_orders[number] = order
            if search_covers_invoice(invoice, found_orders):
                break

    _run_search_plan(plan)
    if not found_orders:
        discovered_suppliers = discover_suppliers_via_product_f7(main, invoice)
        extra_plan = _comprado_fallback_terms(discovered_suppliers, tried_pairs)
        if extra_plan:
            u.SendMessageW(u.GetParent(form), 0x222, form, 0)
            time.sleep(.2)
            choose_radio(form, 'Pedidos')
            ensure_all_branches(form, grid)
            _run_search_plan(extra_plan, suffix=' (via F7 produtos)')
    filters_used = (
        f'aba Pedidos · empresa TODAS · tentativas: {", ".join(tried)} · '
        'período e status padrão da tela'
    )
    if found_orders:
        enrich_unmatched_items_from_catalog(main, invoice, list(found_orders.values()))
        return order_source(invoice, found_orders.values(), search_error, search_filters=filters_used)
    raise ConsultaIncompleta(
        f'Nenhum pedido apareceu com os filtros usados ({filters_used}). '
        'Isso não prova que o pedido não existe. No cadastro de produtos, use F7 '
        'e consulte Comprado (Pedidos de Compra).'
    )


def search_order_list(form, grid, edit, search):
    if not u.SendMessageW(edit, 0x000C, 0, search) or control_text(edit) != search:
        raise ConsultaIncompleta('O Intersig não confirmou o preenchimento do campo de busca.')
    post(edit, 0x0100, 13)
    post(edit, 0x0101, 13)
    entries = read_order_list(form, grid)
    if control_text(edit) != search:
        raise ConsultaIncompleta('O filtro do fornecedor mudou durante a consulta.')
    return entries


def read_invoice_orders(invoice, entries, main, edit, grid, search, cache=None):
    from importar_pedidos import supplier_relationship

    captured = []
    destination = destination_branch(invoice.get('recipient'))
    can_stop_after_priority = bool(destination)
    for index, number, branch, _ in prioritize_orders(entries, invoice):
        if control_text(edit) != search or not u.IsWindowEnabled(main):
            raise ConsultaIncompleta('A tela do Intersig mudou durante a consulta.')
        if can_stop_after_priority and branch_priority(branch, destination) == 2:
            can_stop_after_priority = False  # Só avalie na passagem para os demais pedidos.
            if priority_orders_cover_invoice(invoice.get('products'), captured, destination):
                for order in captured:
                    if order.get('items_error'):
                        order['priority_unreadable'] = True
                break
        cache_key = number.lstrip('0')
        cached = cache.get(cache_key) if cache is not None else None
        if cached is not None:
            if cached['status'] == 'unrelated':
                continue
            if cached['status'] == 'ok':
                captured.append(cached['order'])
                continue
        identity = supplier_in_matricial(grid, index, number)
        relationship = supplier_relationship(invoice['cnpj'], identity)
        if relationship == 'unrelated':
            if cache is not None:
                cache[cache_key] = {'status': 'unrelated'}
            continue
        order = dict(id=number, branch=branch, supplier_cnpj=identity, items=[])
        try:
            order['items'] = view_order_items(grid, index, number)
        except ConsultaIncompleta as error:
            order['items_error'] = str(error)
        else:
            if cache is not None:
                cache[cache_key] = {'status': 'ok', 'order': order}
        captured.append(order)
    return captured


def order_source(invoice, captured, search_error, search_filters=''):
    from importar_pedidos import cnpj

    orders, related_orders, notes = [], [], []
    for order in captured:
        exact = order['supplier_cnpj'] == cnpj(invoice['cnpj'])
        if exact:
            orders.append(order)
        else:
            related_orders.append(order)
        if order.get('priority_unreadable'):
            notes.append(f'Pedido {order["id"]} · itens sem conferência no F7.')
        elif exact and order.get('items_error'):
            notes.append(f'Pedido {order["id"]} · {order["items_error"]}')
    if notes and orders:
        notes.insert(0, 'Pedidos com CNPJ confirmado: ' + ', '.join(order['id'] for order in orders) + '.')
    if search_error:
        notes.append(search_error)
    result = dict(invoice_key=invoice['key'], supplier_cnpj=orders[0]['supplier_cnpj'] if orders else '',
                  orders=orders, related_orders=related_orders, branches=DESTINATION_BRANCHES,
                  complete=not notes, catalog_notes=notes)
    if search_filters:
        result['search_filters'] = search_filters
    return result


if __name__=='__main__':
    PROCESS=int(sys.argv[1])
    raw_invoice = Path(sys.argv[2]).read_text(encoding='utf-8') if Path(sys.argv[2]).is_file() else sys.argv[2]
    try:result={'source':query_invoice(json.loads(raw_invoice))}
    except PermissaoLeitor:result={'admin_required':True}
    except Exception as error:result={'error':str(error) or type(error).__name__}
    Path(sys.argv[3]).write_text(json.dumps(result, ensure_ascii=False, default=str),encoding='utf-8')

