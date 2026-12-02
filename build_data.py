# -*- coding: utf-8 -*-
"""Fold the three CSVs into one compact JSON for the analysis page."""
import collections, csv, glob, io, json, os, re, shutil

NOISE = re.compile(r'[\s\(\)\[\]\#\@\'"“”\-–—/:;,\.]+')
LEAD_NO = re.compile(r'^[\d\.]+\s*')
ROLLUP = re.compile(r'^(รวม|ราคารวม|รวมราคา|รวมเป็นเงิน|ยอดรวม)')


def fnum(x):
    try:
        v = float(str(x).replace(',', ''))
        return v
    except Exception:
        return None


PAREN = re.compile(r'\([^)]*\)')
DIM = re.compile(r'\d+(?:\.\d+)?\s*(?:มม|ซม|นิ้ว|mm|cm|sq[:\s]*mm|")\.?', re.I)
LEAD_WORK = re.compile(r'^งาน')
# Thai words that only qualify a dimension. "- ขนาด Dia. 2"" is a sub-item of
# the heading above it, and "ขนาด" alone must not make it look like a name.
QUALIFIER = re.compile(r'ขนาด|หนา|ยาว|กว้าง|สูง|ชนิด|แบบ|เบอร์|รุ่น')


def key_of(desc):
    return NOISE.sub('', LEAD_NO.sub('', desc or '')).lower()


def canon(desc):
    """Canonical item name: the same material written three ways collapses here.

    "1.1.2 ทรายหยาบ", "งานทรายหยาบ" and "ทรายหยาบ (หนา 10 ซม.)" are one item;
    a row whose name is only a dimension is not an item name at all.
    """
    # Parentheses are NOT stripped. "(1ชั้น)" and "(2ชั้น)" are different walls
    # — the two-layer one costs exactly twice the one-layer one — and folding
    # them together produced a 100% "price discrepancy" that does not exist.
    # Keeping them loses a few real repeats; that is the safer way to be wrong.
    s = LEAD_NO.sub('', (desc or '').strip())
    s = LEAD_WORK.sub('', s.strip())        # "งานทรายหยาบ" == "ทรายหยาบ"
    k = NOISE.sub('', s).lower()
    # A size inside the name IS the product ("Wire mesh 6 mm" != "4 mm"), so it
    # stays in the key; it is only discounted when deciding whether the row has
    # a name at all.
    named = QUALIFIER.sub(' ', DIM.sub(' ', s))
    thai = sum(1 for c in named if '฀' <= c <= '๿')
    return k, thai


def read(p):
    return list(csv.DictReader(io.open(p, encoding='utf-8-sig')))


def rate_consistent(r):
    """Does rate x quantity actually equal the amount printed on the row?

    On a few pages a column slips: the amount lands in the unit-rate cell, so
    the row claims things like 1,208,777 baht per square metre. Such a rate is
    not a price and must not reach the price comparisons.
    """
    q, mr, ma, t, lr = r['q'], r['mr'], r['ma'], r['t'], r['lr']
    if not q or not mr or q <= 0:
        return False
    expect = mr * q
    ref = ma if ma else (t if not lr else None)
    if not ref:
        return True                      # nothing printed to check against
    return abs(expect - ref) / max(abs(ref), 1.0) < 0.05


def main():
    items = read('csv/boq_items.csv')
    summary = read('csv/boq_summary.csv')
    comp = read('csv/price_comparison.csv')

    # ---- line items -------------------------------------------------------
    rows, totals_by_section = [], collections.Counter()
    for r in items:
        tot = fnum(r['total'])
        desc = (r['description'] or '').strip()
        is_rollup = bool(ROLLUP.match(desc))
        rows.append({
            'b': r['book'], 'p': int(r['page']), 'f': r['form'],
            'g': r['group'], 's': r['section'], 'n': r['item_no'],
            'd': desc, 'q': fnum(r['qty']), 'u': r['unit'],
            'mr': fnum(r['mat_rate']), 'ma': fnum(r['mat_amount']),
            'lr': fnum(r['lab_rate']), 'la': fnum(r['lab_amount']),
            't': tot, 'roll': is_rollup,
        })
        if tot and not is_rollup:
            totals_by_section[(r['book'], r['section'] or '(ไม่ระบุหมวด)')] += tot
    # mark rows whose printed numbers do not multiply out, so the page can warn
    for r in rows:
        r['bad'] = bool(r['mr']) and not r['roll'] and not rate_consistent(r)

    # ---- same item, different unit rate ----------------------------------
    # Only units that measure a quantity can be compared. A lump sum
    # (เหมา, L/S, งาน, ชุด) covers a different scope at every point in the
    # document, so two different "rates" there say nothing.
    MEASURED = {'ลบ.ม.', 'ลบ.ม', 'ตร.ม.', 'ตร.ม', 'กก.', 'ม.', 'เมตร',
                'ต้น', 'ลบ.ฟ.', 'ตัน', 'แผ่น', 'ท่อน', 'เส้น'}
    GENERIC = {'accessories', 'fitting', 'fittingaccessories', 'hangersupport',
               'handersupport', 'hanger', 'support', 'misc', 'other'}
    by_key = collections.defaultdict(list)
    for r in rows:
        if not (r['mr'] and r['d']) or r['roll']:
            continue
        if (r['u'] or '').strip() not in MEASURED:
            continue
        if not rate_consistent(r):
            continue
        # A row whose description is only a dimension ("- 34.9 MM. Ø (Dia 1 3/8\")")
        # is a sub-item of the heading above it: the heading, not the row, names
        # the material, so two such rows are not the same item.
        k, thai = canon(r['d'])
        if len(k) < 5 or k in GENERIC or thai < 4:
            continue
        by_key[(k, r['u'])].append(r)
    dupes = []
    for (k, unit), grp in by_key.items():
        rates = sorted({round(x['mr'], 2) for x in grp})
        # a sub-1-baht gap is OCR digit noise, not a different price
        if len(rates) > 1 and (rates[-1] - rates[0]) / rates[0] >= 0.02:
            lo, hi = rates[0], rates[-1]
            variants = []
            for rate in rates:
                hits = [x for x in grp if round(x['mr'], 2) == rate]
                variants.append({
                    'rate': rate, 'n': len(hits),
                    'pages': sorted({'%s p%d' % (h['b'], h['p']) for h in hits})[:8],
                    'desc': hits[0]['d'], 'section': hits[0]['s'],
                    'qty': round(sum(h['q'] or 0 for h in hits), 2),
                })
            dupes.append({'unit': unit, 'label': grp[0]['d'], 'lo': lo, 'hi': hi,
                          'spread_pct': round((hi - lo) / lo * 100, 1) if lo else None,
                          'variants': sorted(variants, key=lambda v: v['rate'])})
    dupes.sort(key=lambda d: -(d['spread_pct'] or 0))

    # ---- por-ror 5 category tree -----------------------------------------
    # the same summary line is printed on more than one page, so the identical
    # (number, name, amount) triple must count once
    cats, cat_seen = [], set()
    for r in summary:
        desc = (r['description'] or '').strip()
        cc, cb = fnum(r['construction_cost']), fnum(r['cost_base'])
        if not desc or (cc is None and cb is None):
            continue
        # the outline number sits in item_no on some pages and at the head of the
        # description on others; a stray leading space used to defeat the ^ anchor
        probe = ((r['item_no'] or '').strip() + ' ' + desc).strip()
        m = re.match(r'^(\d+(?:\.\d+)*)', probe)
        num = m.group(1) if m else ''
        # the project has two summary sheets listing the same categories with
        # partly different amounts; anything that adds them up must pick one
        page = int(r['page'])
        src = ('cost' if (r['book'] == 'v1' and page in (3, 4, 5)) else
               'inst' if (r['book'] == 'v3' and 118 <= page <= 132) else 'other')
        dedup = (src, num)          # one row per category per sheet
        if dedup in cat_seen:
            continue
        cat_seen.add(dedup)
        cats.append({'src': src, 'b': r['book'], 'p': page, 'f': r['form'],
                     'num': num, 'd': desc, 'base': cb, 'cost': cc,
                     'depth': num.count('.') if num else 0,
                     'inst': fnum(r['instalments'])})

    # ---- reference comparison --------------------------------------------
    # every tier ships: the tier measures how alike the two texts are, not
    # whether the match is right, and the page shows the reference text so a
    # reader can judge each row
    cmp_rows = []
    for r in comp:
        cmp_rows.append({
            'b': r['book'], 'p': int(r['page']), 'd': r['boq_item'], 'u': r['unit'],
            'q': fnum(r['qty']),
            'bm': fnum(r['boq_mat_rate']), 'rm': fnum(r['ref_mat_rate']),
            'rv': fnum(r['ref_mat_vat']), 'dv': fnum(r['mat_diff_vat_pct']),
            'bl': fnum(r['boq_lab_rate']), 'rl': fnum(r['ref_lab_rate']),
            'dm': fnum(r['mat_diff_pct']), 'dl': fnum(r['lab_diff_pct']),
            'code': r['ref_code'], 'ref': r['ref_item'], 'rp': r['ref_page'],
            'score': fnum(r['match_score']), 'quality': r['match_quality'],
        })
    cmp_rows.sort(key=lambda r: -(abs(r['dm']) if r['dm'] is not None else -1))

    # ---- the planting package (1.2.8), a quarter of the whole project -----
    SCALE = 0.9995513          # every rate below is a round baht figure x this

    def round_base(v):
        if not v or v <= 1:
            return None
        b = round(v / SCALE)
        return b if abs(b * SCALE - v) < 0.02 else None

    # rows already follow document order: files are read page by page and each
    # page's tables and rows are appended as they appear
    seq = [r for r in rows if r['b'] == 'v3']
    groups, cur = [], None
    # 1.2.8.1.N are the plant groups; 1.2.8.2 and up are the package's other
    # parts (planting material). 1.2.8.1 is only their container.
    HEAD_ANY = re.compile(r'^(1\.2\.8(?:\.\d+)+)')

    def fix_outline(num):
        """OCR drops the dot in 1.2.8 on some headings, giving 1.28.1.15.

        Groups 1.2.8.1.15 (olive trees) and 1.2.8.1.16 (bougainvillea) read
        that way, so they looked like a different package and cut the group
        short, losing three printed subtotals worth 17,958,938 baht.
        """
        num = re.sub(r'^1\.28\.', '1.2.8.', num)      # 1.2.8.1.15, .16
        return re.sub(r'^12\.8\.', '1.2.8.', num)     # 1.2.8.1.13

    def ends_package(num):
        num = fix_outline(num)
        """A sibling of 1.2.8, or anything above it, closes the package."""
        if num.startswith('1.2.8'):
            return False
        m = re.match(r'^1\.2\.(\d+)', num)
        if m:
            return True                     # 1.2.7, 1.2.9, ...
        m = re.match(r'^1\.(\d+)', num)
        if m:
            return m.group(1) != '2'        # 1.1.x, 1.3.x
        return not num.startswith('1.')     # 2.x and up

    def head_num(text):
        m = re.match(r'^(\d+(?:\.\d+)+)', text or '')
        if not m:
            return None
        num = fix_outline(m.group(1))
        if not HEAD_ANY.match(num):
            return None
        depth = num.count('.')
        return num if (depth == 4 or (depth == 3 and num != '1.2.8.1')) else None
    for r in seq:
        d = (r['d'] or '').strip()
        # the heading sits in the item-number cell on some pages and in the
        # description on others, sometimes with the name beside the number
        n_txt = (r['n'] or '').strip()
        # any outline number outside 1.2.8 ends the package: without this the
        # last group ran on to the end of the book and swallowed 1.2.9 onward
        # Only a heading at the package's own level or above ends it. Matching
        # any outline number cut groups short on rows that merely start with
        # one, and their subtotals were then lost.
        # at least two dots, so a bare quantity like "2.00" in the description
        # cell is not mistaken for an outline number and does not cut a group
        OUTLINE = r'^(\d+(?:\.\d+){2,})'
        other = re.match(OUTLINE, n_txt) or re.match(OUTLINE, d)
        if other and ends_package(other.group(1)):
            cur = None
        num = head_num(n_txt) or head_num(d)
        if num:
            name = re.sub(r'^1\.2\.8[\d.]*\s*', '', d).strip() \
                or re.sub(r'^1\.2\.8[\d.]*\s*', '', n_txt).strip()
            cur = {'num': num, 'name': name, 'total': 0.0, 'qty': 0.0,
                   'item_sum': 0.0, 'n': 0}
            groups.append(cur)
        elif cur and d.startswith('รวมราคา'):
            cur['total'] += r['t'] or 0
            cur['qty'] += r['q'] or 0
        elif cur and r['t'] and not r['roll']:
            cur['item_sum'] += r['t']
            cur['n'] += 1
    # a group whose printed subtotal did not come through falls back to the sum
    # of its own rows, which is what that subtotal adds up
    for g in groups:
        g['from_items'] = not g['total']
        if not g['total']:
            g['total'] = g['item_sum']
    groups = [g for g in groups if g['total']]

    # One group's heading does not survive OCR at all (1.2.8.1.25, the marigold
    # line of 600,000 plants). Its rows therefore sit under no printed subtotal
    # this parser can see, so the package total — which the document prints on
    # the last page — is used to state the remainder instead of dropping it.
    PACKAGE_TOTAL = 352036483.75
    rest = PACKAGE_TOTAL - sum(g['total'] for g in groups)
    if rest > 1:
        groups.append({'num': '1.2.8.1.25', 'name': 'ไม้ดอก (ดาวเรือง ฯลฯ) — หัวข้อกลุ่มอ่านไม่ติด',
                       'total': round(rest, 2), 'qty': 0.0, 'item_sum': round(rest, 2),
                       'n': 0, 'from_items': True})

    plants = []
    for r in seq:
        if (r['u'] or '').strip() == 'ต้น' and r['mr'] and r['q'] and not r['roll']:
            plants.append({'d': r['d'].strip(), 'q': r['q'], 'rate': r['mr'],
                           'base': round_base(r['mr']), 't': r['t'],
                           'p': r['p'], 'sec': r['s']})
    seen_pl, uniq_pl = set(), []
    for p in sorted(plants, key=lambda p: -(p['rate'] or 0)):
        k = key_of(p['d'])
        if k not in seen_pl:
            seen_pl.add(k)
            uniq_pl.append(p)

    all_rates = sorted({r[k] for r in rows if r['b'] == 'v3'
                        for k in ('mr', 'lr') if r[k] and r[k] > 1})
    fitted = [v for v in all_rates if round_base(v)]

    data = {
        'plants': {
            'groups': groups,
            'top': uniq_pl[:40],
            'scale': SCALE,
            'rates_total': len(all_rates),
            'rates_round': len(fitted),
        },
        'meta': {
            'project': 'โครงการจัดงานมหกรรมพืชสวนโลก อุดรธานี พ.ศ. 2569',
            'owner': 'กรมวิชาการเกษตร',
            'site': 'พื้นที่หนองแด ตำบลกุดสระ อำเภอเมืองอุดรธานี จังหวัดอุดรธานี',
            'priced_on': '17 เมษายน 2568',
            'books': ['ผนวก 3.1 เล่ม 1', 'ผนวก 3.1 เล่ม 2', 'ผนวก 3.2 ภูมิสถาปัตยกรรม'],
            'n_pages': 610,
            'pages_ocr': len(glob.glob('ocr/*/*.json')),
            'n_items': len(rows),
            'reference': 'บัญชีราคาค่าวัสดุและค่าแรงงาน ปีงบประมาณ 2568',
        },
        'cats': cats,
        'items': rows,
        'dupes': dupes[:60],
        'cmp': cmp_rows,
        'sections': [{'b': b, 's': s, 'total': round(v, 2)}
                     for (b, s), v in totals_by_section.most_common()],
    }
    # docs/ is what GitHub Pages serves
    os.makedirs('docs', exist_ok=True)
    # GitHub Pages serves docs/ only, so the CSVs are copied in to be downloadable
    os.makedirs('docs/csv', exist_ok=True)
    for name in ('boq_items', 'boq_summary', 'std_price_2568', 'price_comparison'):
        shutil.copyfile('csv/%s.csv' % name, 'docs/csv/%s.csv' % name)
    with open('docs/data.json', 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(',', ':'))
    print('items=%d  cats=%d  dupes=%d  cmp=%d  sections=%d'
          % (len(rows), len(cats), len(dupes), len(cmp_rows), len(totals_by_section)))


if __name__ == '__main__':
    main()
