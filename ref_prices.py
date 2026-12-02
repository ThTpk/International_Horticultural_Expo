# -*- coding: utf-8 -*-
"""Extract the official 2568 standard price book into a flat CSV.

The PDF has a real text layer, but its Thai font puts tone marks on alternate
glyph slots (Latin-1 high bytes and the F700 private-use block) whenever the
base character already carries a tall vowel. Those are mapped back first.

Layout is positional, not tagged: words are clustered into visual rows by y,
then assigned to columns using the header row's own x positions.
"""
import csv, re, sys
import pymupdf

# derived from real words in this PDF, e.g. นิÊว -> นิ้ว, เครืÉอง -> เครื่อง, ปลัËก -> ปลั๊ก
GLYPH_FIX = {
    'É': '่',   # mai ek
    'Ê': '้',   # mai tho
    'Ë': '๊',   # mai tri
    '': '่',
    '': '้',
    '': 'ี',   # sara ii
    '': '์',   # thanthakhat
    '': 'ู',   # sara uu
}
FIX_RE = re.compile('[' + ''.join(GLYPH_FIX) + ']')
CODE_RE = re.compile(r'^[A-Z]\d{3,5}$')
NUM_RE = re.compile(r'^-?[\d,]+(\.\d+)?$')
COLS = ['CODE', 'รายการ', 'หน่วย', 'ค่าวัสดุ', 'ค่าแรง', 'หมายเหตุ']


def fix(s):
    return FIX_RE.sub(lambda m: GLYPH_FIX[m.group()], s)


def rows_of(page):
    """Cluster words into visual rows by gaps in y, each sorted left to right.

    Fixed-width buckets merged a heading with the line above it when the two
    straddled a bucket edge, so rows are cut where the vertical gap jumps.
    """
    ws = [((y0 + y1) / 2, x0, x1, fix(w))
          for x0, y0, x1, y1, w, *_ in page.get_text('words')]
    if not ws:
        return []
    ws.sort()
    rows, cur, prev = [], [], None
    for yc, x0, x1, w in ws:
        if prev is not None and yc - prev > 6:
            rows.append(sorted(cur))
            cur = []
        cur.append((x0, x1, w))
        prev = yc
    rows.append(sorted(cur))
    return rows


def header_bounds(rows):
    """Column split points, taken from the header row's word centres."""
    for r in rows:
        words = [w for _, _, w in r]
        if 'CODE' in words and any('รายการ' in w for w in words):
            centres = []
            for label in COLS:
                hit = next((c for c in r if label in c[2]), None)
                centres.append((hit[0] + hit[1]) / 2 if hit else None)
            if None in centres[:5]:
                continue
            if centres[5] is None:
                centres[5] = centres[4] + 60
            return [(centres[i] + centres[i + 1]) / 2 for i in range(len(centres) - 1)]
    return None


def column_of(x, bounds):
    for i, b in enumerate(bounds):
        if x < b:
            return i
    return len(bounds)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 'reference/std_price_2568.pdf'
    doc = pymupdf.open(src)
    out, section, npages = [], '', 0
    for pno in range(len(doc)):
        rows = rows_of(doc[pno])
        bounds = header_bounds(rows)
        if not bounds:
            continue                      # cover / Factor-F / index pages
        npages += 1
        for r in rows:
            cells = [[] for _ in COLS]
            for x0, x1, w in r:
                cells[column_of((x0 + x1) / 2, bounds)].append(w)
            # the CODE/description split cannot come from x: description text
            # starts left of the midpoint between the two header labels, so the
            # code is peeled off by pattern instead
            left = ' '.join(cells[0] + cells[1]).split()
            if left and CODE_RE.match(left[0]):
                code, desc = left[0], ' '.join(left[1:]).strip()
            else:
                code, desc = '', ' '.join(left).strip()
            # a long description spills past the unit boundary; the unit is the
            # last token there, anything before it belongs to the description
            utok = ' '.join(cells[2]).split()
            unit = utok[-1] if utok else ''
            if len(utok) > 1:
                desc = (desc + ' ' + ' '.join(utok[:-1])).strip()
            mat = ' '.join(cells[3]).strip()
            lab = ' '.join(cells[4]).strip()
            note = ' '.join(cells[5]).strip(' .')
            # footnote markers ("1.", "2.") ride along in the money columns
            mat = re.sub(r'\s*\d+\.$', '', mat).strip()
            lab = re.sub(r'\s*\d+\.$', '', lab).strip()
            # the book starts the next category on the same printed line as the
            # last item of the previous one, marked by a lone a/b/c/d letter
            pending = ''
            cut = re.search(r'\s+([a-d])\s+(\S.*)$', desc)
            if cut and CODE_RE.match(code or 'X000'):
                desc, pending = desc[:cut.start()].strip(), cut.group(2).strip()
            if 'CODE' in code or desc in ('รายการ', ''):
                if desc and desc != 'รายการ' and not CODE_RE.match(code):
                    section = desc       # a bare heading line carries the category
                continue
            if not CODE_RE.match(code):
                if out and not unit and not mat and not lab:
                    out[-1]['description'] += ' ' + desc   # wrapped description
                    continue
                section = desc or section
                continue
            out.append({'code': code, 'section': section, 'description': desc,
                        'unit': unit,
                        'material': mat.replace(',', '') if NUM_RE.match(mat.replace(' ', '')) else mat,
                        'labour': lab.replace(',', '') if NUM_RE.match(lab.replace(' ', '')) else lab,
                        'note': note, 'page': pno + 1})
            if pending:
                section = pending
    with open('csv/std_price_2568.csv', 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['code', 'section', 'description', 'unit',
                                           'material', 'labour', 'note', 'page'])
        w.writeheader()
        w.writerows(out)
    print('price-table pages: %d   rows: %d  -> csv/std_price_2568.csv' % (npages, len(out)))
    for r in out[:6]:
        print('  %-7s %-52s %-6s mat=%-9s lab=%s' %
              (r['code'], r['description'][:52], r['unit'], r['material'], r['labour']))


if __name__ == '__main__':
    main()
