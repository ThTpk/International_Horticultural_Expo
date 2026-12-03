# -*- coding: utf-8 -*-
"""Turn the OCR'd BOQ pages into flat CSV rows.

Two table families appear in these books:
  detail  (por-ror 4)  item | description | qty | unit | material rate/amount |
                       labour rate/amount | total | note
  summary (por-ror 5/6) item | description | base cost | Factor F | VAT |
                       construction cost | instalments | note
Tables carry rowspan/colspan, so each is expanded into a rectangular grid
before its stacked header is matched against the two schemas.
"""
import collections, csv, glob, json, os, re, sys
from bs4 import BeautifulSoup

TABLE_RE = re.compile(r'<table\b.*?</table>', re.S | re.I)
FORM_RE = re.compile(r'แบบ\s*ปร\.?\s*([456])\s*(\([ก-ฮ]\))?')
GROUP_RE = re.compile(r'กลุ่มงาน\s*/?\s*งาน\s+(.+)')
# OCR misreads the word "กลุ่ม" on some header lines ("ดตมงาน /งานอาคาร"), so fall
# back to the shape of the line: <something>งาน / งาน<name>
GROUP_FALLBACK = re.compile(r'^#*\s*\S{0,6}งาน\s*/\s*(งาน\S.*)$', re.M)

# field -> alternative keyword sets, tried in order; every keyword must appear
# 'ายการ' matches both รายการ and the OCR slip ร่ายการ; some pages head the
# material columns ราคาวัสดุ rather than ค่าวัสดุ
SCHEMA_DETAIL = [
    ('item_no', [['ลำดับ']]),
    ('description', [['ายการ']]),
    ('qty', [['จำนวน']]),
    ('unit', [['หน่วย']]),
    ('mat_rate', [['ค่าวัสดุ', 'ราคาต่อหน่วย'], ['ราคาวัสดุ', 'ราคาต่อหน่วย']]),
    ('mat_amount', [['ค่าวัสดุ', 'จำนวนเงิน'], ['ราคาวัสดุ', 'จำนวนเงิน']]),
    ('lab_rate', [['ค่าแรง', 'ราคาต่อหน่วย']]),
    ('lab_amount', [['ค่าแรง', 'จำนวนเงิน']]),
    ('total', [['รวมค่าวัสดุ'], ['รวม']]),
    ('note', [['หมายเหตุ']]),
]
SCHEMA_SUMMARY = [
    ('item_no', [['ลำดับ']]),
    ('description', [['รายการ']]),
    ('cost_base', [['ค่างานต้นทุน']]),
    ('factor_f', [['Factor']]),
    ('vat', [['ภาษีมูลค่าเพิ่ม']]),
    ('construction_cost', [['ค่าก่อสร้าง']]),
    ('instalments', [['จำนวนงวด']]),
    ('note', [['หมายเหตุ']]),
]
META = ['book', 'page', 'form', 'group', 'section', 'table_idx', 'row_idx']
F_DETAIL = META + [f for f, _ in SCHEMA_DETAIL] + ['extra']
F_SUMMARY = META + [f for f, _ in SCHEMA_SUMMARY] + ['extra']

BOILERPLATE = ('ประมาณราคา', 'สถานที่ก่อสร้าง', 'หน่วยงานเจ้าของโครงการ',
               'ชื่อโครงการ', 'แบบเลขที่', 'กลุ่มงาน', 'ลงนาม',
               'แบบแสดงรายการ', 'แบบ ปร', 'ผู้ว่าจ้าง', 'ผู้รับจ้าง',
               'NONG NOOCH', 'NONE NOOCH', 'LANDSCAPE', 'GARDEN', 'โครงการจัดงาน')
TEXT_FIELDS = {'item_no', 'description', 'unit', 'note'}


# the capture runs to end of line and picks up whatever the signature block or
# the next field left there, so cut at the first word that starts a new field
GROUP_STOP = ('(ลงนาม', 'ลงนาม', 'ผู้ว่าจ้าง', 'ผู้รับจ้าง', 'ชื่อโครงการ',
              'สถานที่ก่อสร้าง', 'หน่วยงานเจ้าของ', 'ประมาณราคา', 'แบบเลขที่',
              'แบบแสดงรายการ', 'NONG', 'LANDSCAPE')


def clean_group(s):
    s = (s or '').strip().split('\n')[0]
    cuts = [s.find(w) for w in GROUP_STOP if s.find(w) > 0]
    if cuts:
        s = s[:min(cuts)]
    return s.strip(' .-·:;,')


def untag(html):
    """Markdown-with-tables down to plain lines, one per cell or paragraph.

    Book 3 prints the page header inside a table instead of as text lines, so
    the group and section have to be looked for in cell text too.
    """
    if '<' not in html:
        return html
    return '\n'.join(BeautifulSoup(html, 'html.parser').stripped_strings)


def section_of(text):
    """Last meaningful line above a table: the work-group heading."""
    for line in reversed([l.strip() for l in untag(text).strip().split('\n') if l.strip()]):
        bare = line.lstrip('#').strip()
        if bare and not any(b in bare for b in BOILERPLATE):
            return bare
    return ''


def grid(table_html):
    """Expand a table into rows of (text, is_header) tuples, honouring spans."""
    soup = BeautifulSoup(table_html, 'html.parser')
    trs = soup.find_all('tr')
    out = [[] for _ in trs]
    busy = {}
    for r, tr in enumerate(trs):
        c = 0
        for cell in tr.find_all(['td', 'th']):
            while (r, c) in busy:
                out[r].append(busy.pop((r, c)))
                c += 1
            txt = ' '.join(cell.get_text(' ', strip=True).split())
            hdr = cell.name == 'th'
            cs = int(cell.get('colspan', 1) or 1)
            rs = int(cell.get('rowspan', 1) or 1)
            for dc in range(cs):
                out[r].append((txt, hdr))
                for dr in range(1, rs):
                    if r + dr < len(out):
                        busy[(r + dr, c + dc)] = (txt, hdr)
                c += 1
        while (r, c) in busy:
            out[r].append(busy.pop((r, c)))
            c += 1
    return out


def header_depth(g):
    n = 0
    for row in g:
        if row and all(h for _, h in row):
            n += 1
        else:
            break
    if n:
        return n
    if g and any(('ลำดับ' in t or 'ลำดับที' in t) for t, _ in g[0]):
        return 1
    return 0


def stacked(g, depth):
    """One flattened label per column, built from the stacked header rows."""
    if depth == 0:
        return []
    width = max(len(r) for r in g[:depth])
    labels = []
    for c in range(width):
        parts = []
        for r in range(depth):
            if c < len(g[r]):
                t = g[r][c][0]
                if t and (not parts or parts[-1] != t):
                    parts.append(t)
        labels.append(' '.join(parts))
    return labels


def column_map(labels, schema):
    cmap = {}
    for field, alts in schema:
        for keys in alts:
            hit = None
            for c, label in enumerate(labels):
                if c in cmap.values():
                    continue
                if all(k in label for k in keys):
                    if field == 'qty' and 'จำนวนเงิน' in label:
                        continue
                    hit = c
                    break
            if hit is not None:
                cmap[field] = hit
                break
    if schema is SCHEMA_DETAIL:
        fill_material_by_position(labels, cmap)
    return cmap


def fill_material_by_position(labels, cmap):
    """Recover the material columns when the logo watermark ate their heading.

    On some pages the company's watermark prints over the header band and OCR
    returns it in place of "ค่าวัสดุ". The por-ror 4 form has a fixed column
    order, so two unnamed columns sitting between หน่วย and the labour pair can
    only be the material rate and amount.
    """
    if 'mat_rate' in cmap and 'mat_amount' in cmap:
        return
    left = cmap.get('unit', cmap.get('qty'))
    right = cmap.get('lab_rate')
    if left is None or right is None or right - left != 3:
        return
    taken = set(cmap.values())
    gap = [c for c in range(left + 1, right) if c not in taken]
    if len(gap) == 2:
        cmap.setdefault('mat_rate', gap[0])
        cmap.setdefault('mat_amount', gap[1])


CANON_DETAIL = ['item_no', 'description', 'qty', 'unit', 'mat_rate',
                'mat_amount', 'lab_rate', 'lab_amount', 'total', 'note']


def canonical_detail_map(g, depth, cmap):
    """Trust the form's fixed column order over a header the OCR mangled.

    The por-ror 4 detail table always runs ลำดับ, รายการ, จำนวน, หน่วย, then the
    material rate and amount, the labour rate and amount, the combined total and
    a note - ten columns, nine where the note column is absent. On 485 of the 554
    detail tables the header-derived map already lands exactly there. On the rest
    the header is unusable: the contractor's watermark prints across the heading
    band and OCR returns it as an extra column, or it pairs the stacked
    sub-labels the wrong way round. Both shift the map, and a shifted map reads
    the labour rate as the material rate and the note column as the amount, which
    is how page 104 of book 1 came to show concrete at 518.77 with no total.

    Where the data rows are nine or ten wide the order is known, so use it.
    """
    widths = collections.Counter(len(r) for r in g[depth:])
    if not widths:
        return cmap
    width = widths.most_common(1)[0][0]
    if width not in (9, 10):
        return cmap
    return {f: i for i, f in enumerate(CANON_DETAIL) if i < width}


def num(s):
    if not s:
        return ''
    s = s.strip()
    if s in ('', '-', '--', '—'):
        return ''
    t = s.replace(',', '').replace(' ', '')
    return t if re.fullmatch(r'-?\d+(\.\d+)?', t) else s


def main():
    diag = '--diag' in sys.argv
    sigs = collections.Counter()
    skipped = collections.Counter()
    detail, summary = [], []
    stats = {'pages': 0, 'incomplete': [], 'no_table': []}

    for p in sorted(glob.glob('ocr/*/*.json')):
        j = json.load(open(p, encoding='utf-8'))
        md, stem = j['markdown'], j['stem']
        book, page = stem.split('_p')[0], int(stem.split('_p')[1])
        stats['pages'] += 1
        if not j.get('complete', True):
            stats['incomplete'].append(stem)
        spans = [mt.span() for mt in TABLE_RE.finditer(md)]
        m = FORM_RE.search(md)
        form = ('ปร.%s%s' % (m.group(1), m.group(2) or '')) if m else ''
        # the group label is a text line in books 1-2 and a table cell in book 3
        flat = untag(md)
        m = GROUP_RE.search(flat) or GROUP_FALLBACK.search(flat)
        group = clean_group(m.group(1)) if m else ''
        found = False
        for ti, (s0, s1) in enumerate(spans):
            th = md[s0:s1]
            g = grid(th)
            depth = header_depth(g)
            labels = stacked(g, depth)
            if not labels:
                continue
            sig = tuple(labels)
            sigs[sig] += 1
            joined = ' '.join(labels)
            if 'ค่าวัสดุ' in joined:
                schema, sink = SCHEMA_DETAIL, detail
            elif 'ค่าก่อสร้าง' in joined or 'ค่างานต้นทุน' in joined:
                schema, sink = SCHEMA_SUMMARY, summary
            else:
                skipped[sig] += 1
                continue
            cmap = column_map(labels, schema)
            if schema is SCHEMA_DETAIL:
                cmap = canonical_detail_map(g, depth, cmap)
            if 'description' not in cmap:
                skipped[sig] += 1
                continue
            found = True
            section = section_of(md[:s0])
            used = set(cmap.values())
            for ri, row in enumerate(g[depth:]):
                vals = [t for t, _ in row]
                if not any(vals):
                    continue
                rec = {'book': book, 'page': page, 'form': form, 'group': group,
                       'section': section, 'table_idx': ti, 'row_idx': ri}
                for f, _ in schema:
                    c = cmap.get(f)
                    v = vals[c] if (c is not None and c < len(vals)) else ''
                    rec[f] = v if f in TEXT_FIELDS else num(v)
                rec['extra'] = ' | '.join(vals[c] for c in range(len(vals))
                                          if c not in used and vals[c])
                sink.append(rec)
        if not found:
            stats['no_table'].append(stem)

    os.makedirs('csv', exist_ok=True)
    for name, rows, fields in [('boq_items', detail, F_DETAIL),
                               ('boq_summary', summary, F_SUMMARY)]:
        with open('csv/%s.csv' % name, 'w', encoding='utf-8-sig', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        print('csv/%s.csv  %d rows' % (name, len(rows)))
    print('pages=%d  tables=%d  no-table pages=%d'
          % (stats['pages'], sum(sigs.values()), len(stats['no_table'])))
    if stats['incomplete']:
        print('INCOMPLETE OCR: %d -> %s' % (len(stats['incomplete']),
                                            ', '.join(stats['incomplete'][:20])))
    if diag:
        print('\n=== distinct header layouts (%d) ===' % len(sigs))
        for sig, n in sigs.most_common():
            print('[%s x%-4d] %s' % ('SKIP  ' if skipped[sig] else 'parsed', n,
                                     ' | '.join(sig)))


if __name__ == '__main__':
    main()
