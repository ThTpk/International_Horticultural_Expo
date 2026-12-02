# -*- coding: utf-8 -*-
"""Check the summary figures against each other and against the detail sheets.

Three independent checks:
  A. hierarchy  — do a category's children add up to the category?
  B. Factor F   — is construction cost = base cost x the same factor throughout?
  C. detail     — for a category whose outline number also heads a block of
                  por-ror 4 pages, do that block's printed subtotals add up to
                  the category's base cost?

A mismatch is reported, never silently corrected: it marks either a figure in
the document or a place this parser still reads wrongly.
"""
import collections, csv, io, re, sys

NOISE = re.compile(r'[\s\(\)\[\]\#\@\'"“”\-–—/:;,\.]+')
OUTLINE = re.compile(r'^(\d+(?:\.\d+)+)')
# OCR drops a dot inside an outline number on some headings
FIXES = ((r'^1\.28\.', '1.2.8.'), (r'^12\.8\.', '1.2.8.'))


def fnum(x):
    try:
        return float(str(x).replace(',', ''))
    except Exception:
        return None


def fix_outline(num):
    for pat, rep in FIXES:
        num = re.sub(pat, rep, num)
    return num


def num_of(*texts):
    for t in texts:
        m = OUTLINE.match((t or '').strip())
        if m:
            return fix_outline(m.group(1))
    return None


def doc_of(r):
    """Which summary document a row belongs to.

    Two of them list a construction cost per category: the cost summary at the
    front of book 1, and the instalment summary at the back of book 3. They do
    not agree, so they must never be mixed.
    """
    p = int(r['page'])
    if r['book'] == 'v1' and p in (3, 4, 5):
        return 'ปร.5 สรุปราคา (เล่ม 1 น.3-5)'
    if r['book'] == 'v3' and 118 <= p <= 132:
        return 'ปร.5(ก) สรุปงวดงาน (เล่ม 3 น.118-132)'
    return None


def load_summary():
    """One row per distinct category per document.

    A category printed as a heading with no amount of its own (1.1.23
    หมู่บ้านอีสาน) carries its value on the dash rows below it, so those are
    folded back into it.
    """
    out, seen, cur = [], set(), None
    for r in csv.DictReader(io.open('csv/boq_summary.csv', encoding='utf-8-sig')):
        doc = doc_of(r)
        if not doc:
            continue
        d = (r['description'] or '').strip()
        num = num_of((r['item_no'] or '').strip() + ' ' + d, d)
        cb, cc = fnum(r['cost_base']), fnum(r['construction_cost'])
        if num:
            key = (doc, num)
            if cb is None and cc is None:
                cur = {'num': num, 'name': re.sub(r'^[\d.]+\s*', '', d).strip(),
                       'base': 0.0, 'cost': 0.0, 'doc': doc, 'page': r['page'],
                       'rolled': True}
                if key not in seen:
                    seen.add(key)
                    out.append(cur)
                continue
            cur = None
            if key in seen:
                continue
            seen.add(key)
            out.append({'num': num, 'name': re.sub(r'^[\d.]+\s*', '', d).strip(),
                        'base': cb, 'cost': cc, 'doc': doc, 'page': r['page'],
                        'rolled': False})
        elif cur is not None and d.startswith('-') and (cb or cc):
            cur['base'] += cb or 0
            cur['cost'] += cc or 0
    return [r for r in out if r['base'] or r['cost']]


def check_hierarchy(rows):
    print('A. ลูกบวกกันเท่าแม่หรือไม่ (แยกตามเอกสาร)')
    print('-' * 90)
    bad = 0
    for doc in sorted({r['doc'] for r in rows}):
        by_num = {r['num']: r for r in rows if r['doc'] == doc}
        kids = collections.defaultdict(list)
        for num in by_num:
            parent = num.rsplit('.', 1)[0]
            if parent in by_num:
                kids[parent].append(num)
        print('  [%s]' % doc)
        for parent in sorted(kids, key=lambda s: [int(x) for x in s.split('.')]):
            p = by_num[parent]
            tot = sum(by_num[k]['cost'] or 0 for k in kids[parent])
            if not (p['cost'] and tot):
                continue
            diff = tot - p['cost']
            ok = abs(diff) < max(1.0, abs(p['cost']) * 0.0005)
            if not ok:
                bad += 1
            print('   %-8s %-26s %16s %16s %14s %s'
                  % (parent, p['name'][:26], format(p['cost'], ',.2f'),
                     format(tot, ',.2f'), format(diff, ',.2f'),
                     'ตรง' if ok else '<<< ไม่ตรง'))
    print('   หมวดที่ลูกไม่บวกเท่าแม่: %d' % bad)
    return {r['num']: r for r in rows if r['doc'].startswith('ปร.5 สรุปราคา')}


def check_factor(rows):
    print()
    print('B. Factor F คงที่หรือไม่')
    print('-' * 84)
    fs = collections.Counter()
    odd = []
    for r in rows:
        if r['base'] and r['cost'] and r['base'] > 0:
            f = round(r['cost'] / r['base'], 4)
            fs[f] += 1
            if abs(f - 1.1608) > 0.0002:
                odd.append((r['num'], r['name'][:34], r['base'], r['cost'], f))
    for f, n in fs.most_common(6):
        print('   F = %-8s พบ %d หมวด' % (f, n))
    if odd:
        print('   หมวดที่ Factor F ต่างจาก 1.1608:')
        for num, name, b, c, f in odd[:12]:
            print('     %-9s %-34s %14s -> %14s  F=%s'
                  % (num, name, format(b, ',.2f'), format(c, ',.2f'), f))
    else:
        print('   ทุกหมวดใช้ F เดียวกัน')


def detail_blocks():
    """Sum the printed subtotal rows inside each outline block of por-ror 4."""
    rows = list(csv.DictReader(io.open('csv/boq_items.csv', encoding='utf-8-sig')))
    blocks = collections.defaultdict(float)
    cur = None
    for r in rows:
        d = (r['description'] or '').strip()
        n = (r['item_no'] or '').strip()
        num = num_of(n, d)
        if num and num.count('.') >= 2:
            cur = num
        t = fnum(r['total'])
        if cur and t and d.startswith('รวมราคา'):
            blocks[cur] += t
    return blocks


def check_detail(by_num, blocks):
    print()
    print('C. ยอดย่อยในแบบ ปร.4 เทียบกับค่างานต้นทุนใน ปร.5')
    print('-' * 84)
    hits = 0
    for num in sorted(blocks, key=lambda s: [int(x) for x in s.split('.')]):
        node = by_num.get(num)
        if not node or not node['base'] or blocks[num] < 1:
            continue
        diff = blocks[num] - node['base']
        ok = abs(diff) < max(1.0, node['base'] * 0.005)
        hits += 1
        print('%-9s %-28s %16s %16s %14s %s'
              % (num, node['name'][:28], format(node['base'], ',.2f'),
                 format(blocks[num], ',.2f'), format(diff, ',.2f'),
                 'ตรง' if ok else '<<<'))
    if not hits:
        print('   (ไม่มีหมวดที่จับคู่กับบล็อกใน ปร.4 ได้)')


def check_por6():
    """The final summary sheet (แบบสรุปราคากลางงานก่อสร้างอาคาร, book 1 page 3).

    It carries only the three top-level groups and the project total, and the
    total is also written out in words, so the figure can be checked twice.
    """
    print()
    print('C. แบบสรุปราคากลาง (ทำหน้าที่เดียวกับ ปร.6) — เล่ม 1 หน้า 3')
    print('-' * 90)
    groups, stated = [], None
    for r in csv.DictReader(io.open('csv/boq_summary.csv', encoding='utf-8-sig')):
        if r['book'] != 'v1' or int(r['page']) != 3:
            continue
        d = (r['description'] or '').strip()
        c = fnum(r['construction_cost'])
        if c is None:
            continue
        num = num_of(d)
        if num and num.count('.') == 1:
            groups.append((num, re.sub(r'^[\d.]+\s*', '', d).strip(), c))
        elif 'รวมค่าก่อสร้าง' in d:
            stated = c
    for num, name, c in groups:
        print('   %-6s %-44s %18s' % (num, name[:44], format(c, ',.2f')))
    s = sum(c for _, _, c in groups)
    print('   %-51s %18s' % ('ผลรวมสามกลุ่ม', format(s, ',.2f')))
    if stated is not None:
        print('   %-51s %18s' % ('ยอดรวมที่พิมพ์ไว้', format(stated, ',.2f')))
        print('   %-51s %18s  %s' % ('ต่าง', format(s - stated, ',.2f'),
                                     'ตรง' if abs(s - stated) < 1 else '<<< ไม่ตรง'))
    # the sheet also spells the total out; check the words against the figure
    import json as _json, glob as _glob
    for fp in _glob.glob('ocr/v1/v1_p0003.json'):
        md = _json.load(io.open(fp, encoding='utf-8'))['markdown']
        m = re.search(r'\(([^)]*บาท[^)]*)\)', md)
        if m:
            print('   %-51s %s' % ('ยอดเป็นตัวหนังสือ', m.group(1).strip()))


def check_two_summaries(rows):
    """The two summary documents list the same categories. Do they agree?"""
    docs = sorted({r['doc'] for r in rows})
    if len(docs) < 2:
        return
    a = {r['num']: r for r in rows if r['doc'] == docs[0]}
    b = {r['num']: r for r in rows if r['doc'] == docs[1]}
    both = sorted(set(a) & set(b), key=lambda s: [int(x) for x in s.split('.')])
    print()
    print('D. เอกสารสรุปสองฉบับตรงกันหรือไม่')
    print('   %s  vs  %s' % (docs[0], docs[1]))
    print('-' * 90)
    diff_n = 0
    for n in both:
        d = (b[n]['cost'] or 0) - (a[n]['cost'] or 0)
        if abs(d) < 1:
            continue
        diff_n += 1
        print('   %-8s %-26s %16s %16s %14s'
              % (n, a[n]['name'][:26], format(a[n]['cost'] or 0, ',.2f'),
                 format(b[n]['cost'] or 0, ',.2f'), format(d, ',.2f')))
    print('   เทียบได้ %d หมวด · ต่างกัน %d หมวด' % (len(both), diff_n))


def main():
    rows = load_summary()
    print('แถวหมวดที่อ่านได้: %d' % len(rows))
    for doc in sorted({r['doc'] for r in rows}):
        print('   %-44s %d หมวด' % (doc, sum(1 for r in rows if r['doc'] == doc)))
    print()
    by_num = check_hierarchy(rows)
    check_factor(rows)
    check_por6()
    check_two_summaries(rows)


if __name__ == '__main__':
    main()
