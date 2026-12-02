# -*- coding: utf-8 -*-
"""Fold the three CSVs into one compact JSON for the analysis page."""
import csv, io, json, re, collections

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


def key_of(desc):
    return NOISE.sub('', LEAD_NO.sub('', desc or '')).lower()


def canon(desc):
    """Canonical item name: the same material written three ways collapses here.

    "1.1.2 ทรายหยาบ", "งานทรายหยาบ" and "ทรายหยาบ (หนา 10 ซม.)" are one item;
    a row whose name is only a dimension is not an item name at all.
    """
    s = PAREN.sub(' ', desc or '')          # "(หนา 10 ซม.)" qualifies, it does not name
    s = LEAD_NO.sub('', s.strip())          # drop the outline number
    s = LEAD_WORK.sub('', s.strip())        # "งานทรายหยาบ" == "ทรายหยาบ"
    k = NOISE.sub('', s).lower()
    # A size inside the name IS the product ("Wire mesh 6 mm" != "4 mm"), so it
    # stays in the key; it is only discounted when deciding whether the row has
    # a name at all.
    thai = sum(1 for c in DIM.sub(' ', s) if '฀' <= c <= '๿')
    return k, thai


def read(p):
    return list(csv.DictReader(io.open(p, encoding='utf-8-sig')))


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
        if len(rates) > 1:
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
    cats = []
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
        cats.append({'b': r['book'], 'p': int(r['page']), 'f': r['form'],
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

    data = {
        'meta': {
            'project': 'โครงการจัดงานมหกรรมพืชสวนโลก อุดรธานี พ.ศ. 2569',
            'owner': 'กรมวิชาการเกษตร',
            'site': 'พื้นที่หนองแด ตำบลกุดสระ อำเภอเมืองอุดรธานี จังหวัดอุดรธานี',
            'priced_on': '17 เมษายน 2568',
            'books': ['ผนวก 3.1 เล่ม 1', 'ผนวก 3.1 เล่ม 2', 'ผนวก 3.2 ภูมิสถาปัตยกรรม'],
            'n_pages': 610,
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
    import os
    os.makedirs('docs', exist_ok=True)
    with open('docs/data.json', 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(',', ':'))
    print('items=%d  cats=%d  dupes=%d  cmp=%d  sections=%d'
          % (len(rows), len(cats), len(dupes), len(cmp_rows), len(totals_by_section)))


if __name__ == '__main__':
    main()
